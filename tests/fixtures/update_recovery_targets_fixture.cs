using System;
using System.IO;
using System.Reflection;
using System.Text;
using System.Security.Cryptography;

internal static class RecoveryTargetFixture
{
    private static string Hash(byte[] bytes)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }

    private static string Quote(string value)
    {
        return "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    private static string Row(string rel, string hash, string outside)
    {
        return "{\"rel\":" + Quote(rel) + ",\"newHash\":" + Quote(hash) + ",\"attempted\":true" +
            (outside == null ? "" : ",\"desktopEntry\":" + Quote(outside) + ",\"existed\":true") + "}";
    }

    public static int Main(string[] args)
    {
        var verify = Assembly.LoadFrom(args[0]).GetType("OpenComputerUseDesktop.RuntimeController")
            .GetMethod("VerifyUpdateHandoff", BindingFlags.Static | BindingFlags.NonPublic);
        string root = Path.Combine(args[1], "install");
        string desktop = Path.Combine(args[1], "desktop");
        var marker = Path.Combine(root, ".state", "update-recovery", "journal-verified.json");
        Directory.CreateDirectory(Path.GetDirectoryName(marker));
        Directory.CreateDirectory(desktop);
        var binary = new byte[] { 1, 2, 3 };
        string canonical = "opencomputeruse.exe";
        string installed = Path.Combine(root, canonical);
        string hash = Hash(binary);
        string core = Row(canonical, hash, null);
        File.WriteAllBytes(installed, binary);
        Func<string> getDesktop = () => desktop;
        foreach (string leaf in new[] { canonical, "Open Computer Use.exe", "Gemini MCP.exe" })
        {
            string external = Path.Combine(desktop, leaf);
            string extra = Row(leaf, hash, external);
            File.WriteAllBytes(external, binary);
            Action<bool, string[]> check = (expected, rows) =>
            {
                File.WriteAllText(marker, "[" + String.Join(",", rows) + "]", new UTF8Encoding(false));
                if ((bool)verify.Invoke(null, new object[] { root, marker, getDesktop }) != expected)
                    throw new InvalidDataException("Unexpected recovery target result for " + leaf);
            };
            check(true, new[] { core, extra });
            check(false, new[] { core, extra, extra });
            check(false, new[] { core, Row(canonical.ToUpperInvariant(), hash, null), extra });
            check(false, new[] { core, Row(leaf, hash, Path.Combine(args[1], leaf)) });
            check(false, new[] { core, extra.Replace("attempted\":true", "attempted\":false") });
            File.WriteAllBytes(external, new byte[] { 1 });
            check(false, new[] { core, extra });
            File.WriteAllBytes(external, binary);
            File.Delete(installed);
            check(false, new[] { core, extra });
            File.WriteAllBytes(installed, binary);
            check(true, new[] { core, extra });
        }
        return 0;
    }
}

