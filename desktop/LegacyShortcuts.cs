using System;
using System.IO;
using System.Diagnostics;
using System.Runtime.InteropServices;

namespace OpenComputerUseDesktop
{
    internal static class LegacyShortcuts
    {
        [DllImport("shell32.dll")]
        private static extern void SHChangeNotify(uint wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);

        private static void RefreshShellIcons()
        {
            try { SHChangeNotify(0x08000000u, 0x0000u, IntPtr.Zero, IntPtr.Zero); }
            catch (Exception) { }
        }

        // Older updaters copied the new files over the old installation.
        // Only retire links and aliases belonging to this installation.
        internal static void Upgrade(string root)
        {
            var exe = Path.Combine(root, AppPaths.CanonicalExeName);
            if (!File.Exists(exe)) return;
            bool changed = false;
            try
            {
                foreach (var oldName in new[] { AppPaths.HyphenExeName, AppPaths.PreviousExeName, AppPaths.LegacyExeName })
                {
                    var old = Path.Combine(root, oldName);
                    foreach (var folder in new[] { Environment.SpecialFolder.DesktopDirectory, Environment.SpecialFolder.Programs })
                        if (UpgradeFolder(Environment.GetFolderPath(folder), old, exe)) changed = true;

                    if (!File.Exists(old) || (File.GetAttributes(old) & FileAttributes.ReparsePoint) != 0) continue;
                    var product = FileVersionInfo.GetVersionInfo(old).ProductName;
                    if (product == "opencomputeruse Console" || product == "Open Computer Use Console" || product == "Gemini MCP Console")
                    {
                        File.Move(old, old + ".retired");
                        changed = true;
                    }
                }
                if (changed) RefreshShellIcons();
            }
            catch (Exception error) { Debug.WriteLine(error.GetType().Name); }
        }

        internal static bool UpgradeFolder(string folder, string old, string exe)
        {
            if (String.IsNullOrEmpty(folder)) return false;
            var link = Path.Combine(folder, Path.ChangeExtension(Path.GetFileName(old), ".lnk"));
            if (!File.Exists(link) || (File.GetAttributes(link) & FileAttributes.ReparsePoint) != 0) return false;
            var destination = Path.Combine(folder, Path.ChangeExtension(AppPaths.CanonicalExeName, ".lnk"));
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
            dynamic shortcut = shell.CreateShortcut(link);
            if (!String.Equals(shortcut.TargetPath, old, StringComparison.OrdinalIgnoreCase) &&
                !String.Equals(shortcut.TargetPath, exe, StringComparison.OrdinalIgnoreCase)) return false;

            shortcut.TargetPath = exe;
            shortcut.IconLocation = exe + ",0";
            shortcut.Save();
            if (!File.Exists(destination)) File.Move(link, destination);
            else if (String.Equals(shell.CreateShortcut(destination).TargetPath, exe, StringComparison.OrdinalIgnoreCase)
                && String.Equals(shell.CreateShortcut(destination).Arguments, shortcut.Arguments, StringComparison.Ordinal))
                File.Delete(link);
            return true;
        }
    }
}
