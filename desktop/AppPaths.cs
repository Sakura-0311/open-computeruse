using System;
using System.IO;
using System.Text;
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
        internal const string CanonicalExeName = "Open Computer Use.exe";
        internal const string LegacyExeName = "Gemini MCP.exe";

        private static readonly object SyncRoot = new object();
        private static string cachedUserDataDir;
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
                cachedUserDataDir = ResolveAndMigrateStateDir(DefaultLocalAppData(), out warning);
                lastMigrationWarning = warning;
                return cachedUserDataDir;
            }
        }

        internal static string GetLegacyUserDataDir()
        {
            return Path.Combine(DefaultLocalAppData(), LegacyAppDirName);
        }

        internal static string ResolveAndMigrateStateDir(string baseDir, out string warning)
        {
            warning = null;
            if (string.IsNullOrEmpty(baseDir))
                baseDir = DefaultLocalAppData();

            string newDir = Path.Combine(baseDir, NewAppDirName);
            string legacyDir = Path.Combine(baseDir, LegacyAppDirName);
            string markerPath = Path.Combine(newDir, MigrationMarkerFile);

            if (File.Exists(markerPath) || DirectoryHasEntries(newDir))
                return newDir;

            if (!Directory.Exists(legacyDir))
            {
                try { Directory.CreateDirectory(newDir); } catch (Exception) { }
                return newDir;
            }

            string stamp = DateTime.UtcNow.ToString("yyyyMMddHHmmss");
            string backupDir = Path.Combine(baseDir, LegacyAppDirName + ".migration-backup-" + stamp);
            string stagingDir = Path.Combine(baseDir, NewAppDirName + ".migrating-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            bool promoted = false;

            try
            {
                // 1. Backup legacy state directory first.
                CopyDirectoryVerified(legacyDir, backupDir);

                // 2. Copy to staging and verify file sizes.
                int fileCount = CopyDirectoryVerified(legacyDir, stagingDir);

                // 3. Remove empty placeholder if present, then promote staging.
                if (Directory.Exists(newDir) && !DirectoryHasEntries(newDir))
                    Directory.Delete(newDir, false);
                if (Directory.Exists(newDir))
                {
                    TryDeleteDir(stagingDir);
                    return newDir;
                }

                Directory.Move(stagingDir, newDir);
                promoted = true;

                var marker = new System.Collections.Generic.Dictionary<string, object>
                {
                    { "schema_version", 1 },
                    { "source", legacyDir },
                    { "backup", backupDir },
                    { "migrated_at", DateTimeOffset.UtcNow.ToUnixTimeSeconds() },
                    { "file_count", fileCount }
                };
                string json = new JavaScriptSerializer().Serialize(marker);
                string tmpMarker = Path.Combine(newDir, "." + MigrationMarkerFile + ".tmp");
                File.WriteAllText(tmpMarker, json, new UTF8Encoding(false));
                if (File.Exists(markerPath))
                    File.Replace(tmpMarker, markerPath, null);
                else
                    File.Move(tmpMarker, markerPath);

                return newDir;
            }
            catch (Exception ex)
            {
                TryDeleteDir(stagingDir);
                if (promoted)
                    TryDeleteDir(newDir);
                warning = "状态目录从 " + LegacyAppDirName + " 迁移到 " + NewAppDirName + " 失败，已回滚并继续使用旧目录：" + ex.Message;
                return legacyDir;
            }
        }

        internal static string ResolveDesktopExe(string rootDir)
        {
            if (string.IsNullOrEmpty(rootDir))
                return null;
            string canonical = Path.Combine(rootDir, CanonicalExeName);
            if (File.Exists(canonical))
                return Path.GetFullPath(canonical);
            string legacy = Path.Combine(rootDir, LegacyExeName);
            if (File.Exists(legacy))
                return Path.GetFullPath(legacy);
            return null;
        }

        private static bool DirectoryHasEntries(string dir)
        {
            if (!Directory.Exists(dir))
                return false;
            try
            {
                string[] files = Directory.GetFiles(dir);
                if (files.Length > 0) return true;
                string[] dirs = Directory.GetDirectories(dir);
                return dirs.Length > 0;
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static int CopyDirectoryVerified(string srcDir, string dstDir)
        {
            Directory.CreateDirectory(dstDir);
            int count = 0;
            string[] files = Directory.GetFiles(srcDir);
            for (int i = 0; i < files.Length; i++)
            {
                string file = files[i];
                string leaf = Path.GetFileName(file);
                string lower = leaf.ToLowerInvariant();
                if (lower.EndsWith(".tmp") || lower.EndsWith(".lock") || lower == "hub-boot.lock")
                    continue;
                string dst = Path.Combine(dstDir, leaf);
                File.Copy(file, dst, true);
                var srcInfo = new FileInfo(file);
                var dstInfo = new FileInfo(dst);
                if (!dstInfo.Exists || dstInfo.Length != srcInfo.Length)
                    throw new IOException("迁移校验失败：" + leaf + " 大小不一致。");
                count++;
            }
            string[] dirs = Directory.GetDirectories(srcDir);
            for (int i = 0; i < dirs.Length; i++)
            {
                string sub = dirs[i];
                string leaf = Path.GetFileName(sub);
                count += CopyDirectoryVerified(sub, Path.Combine(dstDir, leaf));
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
