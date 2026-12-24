using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Security.Cryptography;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    /// <summary>
    /// Shared dual-name path resolution and one-shot idempotent state directory migration
    /// from legacy GeminiComputerUseMCP to OpenComputerUse.
    /// </summary>
    internal static class AppPaths
    {
        internal const string NewAppDirName = "OpenComputerUse";
        internal const string LegacyAppDirName = "GeminiComputerUseMCP";
        internal const string MigrationMarkerFile = ".migrated-from-legacy.json";
        internal const string CanonicalExeName = "opencomputeruse.exe";
        internal const string PreviousExeName = "Open Computer Use.exe";
        internal const string LegacyExeName = "Gemini MCP.exe";

        private static readonly object SyncRoot = new object();
        private static string cachedUserDataDir;
        private static string cachedFullAccessDir;
        private static string lastMigrationWarning;

        internal static string LastMigrationWarning
        {
            get { lock (SyncRoot) { return lastMigrationWarning; } }
        }

        internal static string DefaultLocalAppData()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(localAppData))
                return localAppData;
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(home))
                return Path.Combine(home, "AppData", "Local");
            return Path.GetTempPath();
        }

        internal static string GetUserDataDir()
        {
            string envOverride = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            if (!string.IsNullOrEmpty(envOverride) && !string.IsNullOrEmpty(envOverride.Trim()))
                return envOverride.Trim();

            lock (SyncRoot)
            {
                if (!string.IsNullOrEmpty(cachedUserDataDir))
                    return cachedUserDataDir;
                string warning;
                string result = ResolveAndMigrateStateDir(DefaultLocalAppData(), out warning);
                if (warning == null) cachedUserDataDir = result;
                lastMigrationWarning = warning;
                return result;
            }
        }

        internal static string GetLegacyUserDataDir()
        {
            return Path.Combine(DefaultLocalAppData(), LegacyAppDirName);
        }

        internal static string GetFullAccessDataDir()
        {
            lock (SyncRoot)
            {
                string warning;
                if (cachedFullAccessDir == null)
                {
                    string result = ResolveAndMigrateFullAccessStateDir(DefaultLocalAppData(), out warning);
                    if (warning == null) cachedFullAccessDir = result;
                    else lastMigrationWarning = warning;
                    return result;
                }
                return cachedFullAccessDir;
            }
        }

        internal static string ResolveAndMigrateStateDir(string baseDir, out string warning)
        {
            return ResolvePair(baseDir, NewAppDirName, LegacyAppDirName, false, out warning);
        }

        internal static string ResolveAndMigrateFullAccessStateDir(string baseDir, out string warning)
        {
            return ResolvePair(baseDir, "OpenComputerUse-FullAccess", "GeminiComputerUse-FullAccess", true, out warning);
        }

        private static string MigrationMutexName(string newDir)
        {
            var normalized = new StringBuilder();
            foreach (char c in newDir)
                normalized.Append(c >= 'a' && c <= 'z' ? (char)(c - 'a' + 'A') : c);
            using (var sha = SHA256.Create())
            {
                string key = BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(normalized.ToString())))
                    .Replace("-", "").ToLowerInvariant().Substring(0, 32);
                return @"Local\OCUStateMigration_" + key;
            }
        }

        private static string ResolvePair(string baseDir, string newName, string legacyName, bool fullAccess, out string warning)
        {
            warning = null;
            if (string.IsNullOrEmpty(baseDir)) baseDir = DefaultLocalAppData();
            baseDir = Path.GetFullPath(baseDir);
            string newDir = Path.Combine(baseDir, newName);
            string legacyDir = Path.Combine(baseDir, legacyName);
            string markerPath = Path.Combine(newDir, MigrationMarkerFile);
            Directory.CreateDirectory(baseDir);
            using (var mutex = new Mutex(false, MigrationMutexName(newDir)))
            {
                bool locked = false;
                try
                {
                    try { locked = mutex.WaitOne(TimeSpan.FromSeconds(60)); }
                    catch (AbandonedMutexException) { locked = true; }
                    if (!locked) throw new TimeoutException("State migration lock timed out");
                    if (IsRedirected(newDir) || IsRedirected(legacyDir))
                        throw new IOException("State migration refuses redirected directories");
                    if (File.Exists(markerPath)) return newDir;
                    if (!Directory.Exists(legacyDir))
                    {
                        Directory.CreateDirectory(newDir);
                        return newDir;
                    }
                    string stamp = DateTime.UtcNow.ToString("yyyyMMddHHmmss") + "-" + Guid.NewGuid().ToString("N");
                    string backupDir = Path.Combine(baseDir, legacyName + ".migration-backup-" + stamp);
                    string stagingDir = Path.Combine(baseDir, newName + ".migrating-" + Guid.NewGuid().ToString("N"));
                    try
                    {
                        CopyDirectoryVerified(legacyDir, backupDir, fullAccess);
                        int fileCount = CopyDirectoryVerified(legacyDir, stagingDir, fullAccess);
                        if (!Directory.Exists(newDir))
                            Directory.Move(stagingDir, newDir);
                        else
                            fileCount = MergeMissing(stagingDir, newDir);
                        var marker = new System.Collections.Generic.Dictionary<string, object>
                        {
                            { "schema_version", 1 }, { "source", legacyDir }, { "backup", backupDir },
                            { "migrated_at", DateTimeOffset.UtcNow.ToUnixTimeSeconds() }, { "file_count", fileCount }
                        };
                        string tmpMarker = Path.Combine(newDir, "." + MigrationMarkerFile + "." + Guid.NewGuid().ToString("N") + ".tmp");
                        File.WriteAllText(tmpMarker, new JavaScriptSerializer().Serialize(marker), new UTF8Encoding(false));
                        File.Move(tmpMarker, markerPath);
                        return newDir;
                    }
                    catch (Exception ex)
                    {
                        warning = "State migration failed; retained existing state directory: " + ex.GetType().Name;
                        return Directory.Exists(newDir) ? newDir : legacyDir;
                    }
                    finally { TryDeleteDir(stagingDir); }
                }
                finally { if (locked) mutex.ReleaseMutex(); }
            }
        }

        internal static string FindProjectRoot(string baseDirectory, string documents, string projectName)
        {
            var folder = new DirectoryInfo(baseDirectory);
            for (int depth = 0; folder != null && depth < 5; depth++, folder = folder.Parent)
                if (IsProject(folder.FullName)) return folder.FullName;
            if (!string.IsNullOrEmpty(documents))
            {
                var fallback = Path.Combine(documents, "ChatGPT", projectName);
                if (IsProject(fallback)) return fallback;
            }
            return null;
        }

        private static bool IsProject(string directory)
        {
            return Directory.Exists(directory) &&
                File.Exists(Path.Combine(directory, "start-public.py")) &&
                File.Exists(Path.Combine(directory, "src", "open_computeruse", "__main__.py"));
        }

        internal static string ResolveDesktopExe(string rootDir)
        {
            if (string.IsNullOrEmpty(rootDir))
                return null;
            string canonical = Path.Combine(rootDir, CanonicalExeName);
            if (File.Exists(canonical))
                return Path.GetFullPath(canonical);
            string previous = Path.Combine(rootDir, PreviousExeName);
            if (File.Exists(previous))
                return Path.GetFullPath(previous);
            string legacy = Path.Combine(rootDir, LegacyExeName);
            if (File.Exists(legacy))
                return Path.GetFullPath(legacy);
            return null;
        }

        private static bool IsRedirected(string path)
        {
            try { return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0; }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }

        private static bool Eligible(string path, bool fullRoot)
        {
            if (IsRedirected(path)) return false;
            string leaf = Path.GetFileName(path);
            string lower = leaf.ToLowerInvariant();
            if (lower.EndsWith(".tmp") || lower.EndsWith(".lock") || lower.StartsWith(".tmp") ||
                lower == MigrationMarkerFile) return false;
            return !fullRoot || leaf == "tabs.toml" || leaf == "ego-backend.json" || leaf == "tab-native";
        }

        private static int CopyDirectoryVerified(string srcDir, string dstDir, bool fullRoot, bool native = false)
        {
            Directory.CreateDirectory(dstDir);
            int count = 0;
            foreach (string file in Directory.GetFiles(srcDir))
            {
                if (!Eligible(file, fullRoot)) continue;
                string leaf = Path.GetFileName(file).ToLowerInvariant();
                if (native && (leaf == "host.json" || leaf == "instance.json" || leaf.EndsWith(".exe") || leaf.StartsWith("connected-"))) continue;
                string dst = Path.Combine(dstDir, Path.GetFileName(file));
                File.Copy(file, dst, false);
                if (new FileInfo(dst).Length != new FileInfo(file).Length)
                    throw new IOException("State migration file verification failed");
                count++;
            }
            foreach (string sub in Directory.GetDirectories(srcDir))
            {
                if (!Eligible(sub, fullRoot)) continue;
                count += CopyDirectoryVerified(sub, Path.Combine(dstDir, Path.GetFileName(sub)), false,
                    native || (fullRoot && Path.GetFileName(sub) == "tab-native"));
            }
            return count;
        }

        private static int MergeMissing(string srcDir, string dstDir)
        {
            if (IsRedirected(dstDir) || !Directory.Exists(dstDir))
                throw new IOException("State migration destination is not a plain directory");
            int count = 0;
            foreach (string file in Directory.GetFiles(srcDir))
            {
                string dst = Path.Combine(dstDir, Path.GetFileName(file));
                if (IsRedirected(dst) || File.Exists(dst) || Directory.Exists(dst)) continue;
                try { File.Move(file, dst); count++; }
                catch (IOException) { if (!File.Exists(dst) && !Directory.Exists(dst)) throw; }
            }
            foreach (string sub in Directory.GetDirectories(srcDir))
            {
                string dst = Path.Combine(dstDir, Path.GetFileName(sub));
                if (IsRedirected(dst) || File.Exists(dst)) continue;
                Directory.CreateDirectory(dst);
                count += MergeMissing(sub, dst);
            }
            return count;
        }

        private static void TryDeleteDir(string dir)
        {
            try
            {
                if (Directory.Exists(dir))
                    Directory.Delete(dir, true);
            }
            catch (Exception) { }
        }
    }
}
