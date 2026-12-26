using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    // Keep the selected identity separate from editable UI labels and config paths.
    internal sealed class AntigravityProfile
    {
        internal readonly string Home, UserDataDir, Store, Fingerprint, DefaultName;
        internal readonly bool Running, ProcessStateKnown;
        internal AntigravityProfile(string home, string data, string store, bool running, string defaultName, bool processStateKnown)
        {
            Home = home;
            UserDataDir = data;
            Store = store;
            Running = running;
            ProcessStateKnown = processStateKnown;
            DefaultName = defaultName;
            Fingerprint = home == null ? null : LocalAgentConnector.ProfileHash(home);
        }
    }

    internal static partial class LocalAgentConnector
    {
        private static readonly StringComparer ProfileComparer = StringComparer.OrdinalIgnoreCase;
        private static readonly object ProfileStoreLock = new object();
        private const string AntigravityConfig = @".gemini\config\mcp_config.json";

        private static string[] ProfilePaths(string variable)
        {
            return (Environment.GetEnvironmentVariable(variable) ?? "").Split(new[] {';'}, StringSplitOptions.RemoveEmptyEntries);
        }

        private static string NormalProfilePath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return null;
            path = path.Trim().Replace('/', '\\');
            // A process command line must never cause network access or be resolved against OCU's cwd.
            if (!Regex.IsMatch(path, @"^[A-Za-z]:\\") || path.IndexOf(':', 2) >= 0) return null;
            try
            {
                string absolute = Path.GetFullPath(path).TrimEnd('\\');
                return absolute.Length > 3 ? absolute : null;
            }
            catch (Exception) { return null; }
        }

        internal static string ProfileHash(string home)
        {
            string path = NormalProfilePath(home);
            if (path == null) throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            return Sha256Hex(path.ToUpperInvariant());
        }

        private static List<string> AntigravityCommandLines(out bool processStateKnown)
        {
            var commands = new List<string>();
            processStateKnown = true;
            try
            {
                int session;
                using (var current = Process.GetCurrentProcess()) session = current.SessionId;
                var processes = Process.GetProcessesByName("Antigravity");
                foreach (var process in processes) process.Dispose();
                if (processes.Length == 0) return commands;
                var query = "SELECT CommandLine FROM Win32_Process WHERE Name='Antigravity.exe' AND SessionId=" + session;
                using (var search = new ManagementObjectSearcher(query))
                {
                    search.Options.Timeout = TimeSpan.FromSeconds(2);
                    using (var rows = search.Get())
                        foreach (ManagementBaseObject row in rows)
                            using (row)
                            {
                                var line = row["CommandLine"] as string;
                                if (!string.IsNullOrEmpty(line)) commands.Add(line);
                                else processStateKnown = false;
                            }
                }
            }
            catch (Exception ex)
            {
                // Command lines may contain private options. Do not persist them or WMI error details.
                processStateKnown = false;
                Trace.WriteLine("Antigravity process discovery: " + ex.GetType().Name);
            }
            return commands;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr CommandLineToArgvW(string commandLine, out int count);
        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr ptr);

        // Return null for helpers, malformed arguments and ambiguous flags. Empty means default profile.
        private static string AntigravityDataArgument(string line)
        {
            if (string.IsNullOrWhiteSpace(line)) return null;
            int count;
            IntPtr args = CommandLineToArgvW(line, out count);
            if (args == IntPtr.Zero) return null;
            try
            {
                string data = null;
                const string flag = "--user-data-dir";
                for (int i = 1; i < count; i++)
                {
                    string arg = Marshal.PtrToStringUni(Marshal.ReadIntPtr(args, i * IntPtr.Size));
                    if (arg == "--type" || arg.StartsWith("--type=", StringComparison.Ordinal)) return null;
                    if (arg == "--") break;
                    if (arg != flag && !arg.StartsWith(flag + "=", StringComparison.Ordinal)) continue;
                    if (data != null) return null;
                    if (arg == flag)
                    {
                        if (++i == count) return null;
                        data = Marshal.PtrToStringUni(Marshal.ReadIntPtr(args, i * IntPtr.Size));
                    }
                    else data = arg.Substring(flag.Length + 1);
                    data = NormalProfilePath(data);
                    if (data == null) return null;
                }
                return data ?? "";
            }
            finally { LocalFree(args); }
        }

        private static bool ProfileMarker(string home)
        {
            return home != null && (Directory.Exists(Path.Combine(home, @".gemini\antigravity")) ||
                File.Exists(Path.Combine(home, AntigravityConfig)));
        }

        private static bool HomeFolder(string path)
        {
            return ProfileComparer.Equals(Path.GetFileName(path), "home");
        }

        private static bool SafeProfileFolder(string path)
        {
            if (path == null || !Directory.Exists(path)) return false;
            try
            {
                for (string current = path; current != null; current = Path.GetDirectoryName(current))
                    if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return false;
                return true;
            }
            catch (Exception) { return false; }
        }

        private static string ProfileDefaultName(string home, bool isDefault)
        {
            string prefix = I18n.T("agent.antigravity");
            if (isDefault) return prefix;
            string label = Path.GetFileName(HomeFolder(home) ? Path.GetDirectoryName(home) : home);
            return prefix + " " + label;
        }

        // Only inspect one level of siblings. Never walk an entire volume or generic home tree.
        private static void AddProfileGroup(HashSet<string> homes, string root)
        {
            if (!SafeProfileFolder(root)) return;
            try
            {
                foreach (string entry in Directory.EnumerateDirectories(root))
                {
                    if (Path.GetFileName(entry).StartsWith(".", StringComparison.Ordinal) || !SafeProfileFolder(entry)) continue;
                    string home = Path.Combine(entry, "home");
                    if (SafeProfileFolder(home) && Directory.Exists(Path.Combine(home, ".gemini"))) homes.Add(home);
                    else if (ProfileMarker(entry)) homes.Add(entry);
                }
            }
            catch (UnauthorizedAccessException) { }
            catch (IOException) { }
        }

        private static IEnumerable<string> HomesForData(string data)
        {
            // The Electron storage directory alone says nothing about HOME. Only accept evidence
            // within the account folder or the standard <home>\AppData\Roaming\Antigravity layout.
            var candidates = new HashSet<string>(ProfileComparer);
            foreach (string folder in new[] { data, Path.GetDirectoryName(data) })
            {
                if (NormalProfilePath(folder) == null || !SafeProfileFolder(folder)) continue;
                if (ProfileMarker(folder)) candidates.Add(folder);
                string sibling = Path.Combine(folder, "home");
                if (SafeProfileFolder(sibling) && Directory.Exists(Path.Combine(sibling, ".gemini"))) candidates.Add(sibling);
            }
            const string suffix = @"\AppData\Roaming\Antigravity";
            if (data.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
            {
                string parent = NormalProfilePath(data.Substring(0, data.Length - suffix.Length));
                if (SafeProfileFolder(parent) && Directory.Exists(Path.Combine(parent, ".gemini"))) candidates.Add(parent);
            }
            return candidates;
        }

        private static IEnumerable<string> ProfileRecordFiles(string store)
        {
            if (SafeProfileFolder(store))
            {
                try { return Directory.GetFiles(store, "*.json"); }
                catch (UnauthorizedAccessException) { }
                catch (IOException) { }
            }
            return new string[0];
        }

        private static string ReadProfileAlias(string path, out string home, out string data, out string display)
        {
            home = data = display = null;
            if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
                new FileInfo(path).Length > 16384) return "";
            var record = new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(File.ReadAllText(path, Encoding.UTF8));
            string saved, alias;
            if (record == null || !record.TryGetValue("home", out saved)) return "";
            saved = NormalProfilePath(saved);
            if (saved == null || Path.GetFileNameWithoutExtension(path) != ProfileHash(saved)) return "";
            home = saved;
            record.TryGetValue("display_name", out display);
            if (record.TryGetValue("user_data_dir", out saved)) data = NormalProfilePath(saved);
            return record.TryGetValue("alias", out alias) && ValidProfileAlias(alias) ? alias : "";
        }

        private static bool ValidProfileAlias(string name)
        {
            return name != null && name.Length <= 64 && !Regex.IsMatch(name, @"[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]");
        }

        private static void SaveProfile(AntigravityProfile profile, string alias)
        {
            if (profile.Store == null || profile.Home == null)
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            lock (ProfileStoreLock)
            {
                Directory.CreateDirectory(profile.Store);
                if (!SafeProfileFolder(profile.Store)) throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                string path = Path.Combine(profile.Store, profile.Fingerprint + ".json");
                string priorHome, priorData, priorDisplay;
                string old = ReadProfileAlias(path, out priorHome, out priorData, out priorDisplay);
                if (File.Exists(path) && !ProfileComparer.Equals(priorHome, profile.Home))
                    throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                if (alias == null) alias = old;
                string display = alias.Length == 0 ? profile.DefaultName : alias;
                if (priorHome != null && old == alias && priorDisplay == display &&
                    ProfileComparer.Equals(priorData, profile.UserDataDir)) return;
                string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    string json = new JavaScriptSerializer().Serialize(new Map {
                        {"home", profile.Home}, {"user_data_dir", profile.UserDataDir}, {"alias", alias},
                        {"display_name", display}
                    });
                    WritePrivateFile(tmp, Utf8NoBom.GetBytes(json));
                    if (File.Exists(path)) File.Replace(tmp, path, null);
                    else File.Move(tmp, path);
                }
                finally { if (File.Exists(tmp)) File.Delete(tmp); }
            }
        }

        internal static LocalAgentOpResult RenameAntigravityProfile(LocalAgentDescriptor desc, string name)
        {
            try
            {
                if (desc == null || !desc.IsProfileBound || !ValidProfileAlias(name))
                    throw new InvalidDataException(I18n.T("agent.err_invalid_entry"));
                VerifyProfilePath(desc, desc.ConfigPath);
                name = name.Trim();
                SaveProfile(desc.Profile, name);
                desc.DisplayName = name.Length == 0 ? desc.Profile.DefaultName : name;
                return new LocalAgentOpResult { Ok = true, Message = "" };
            }
            catch (Exception ex) { return new LocalAgentOpResult { Ok = false, Message = ex.Message }; }
        }

        internal static List<LocalAgentDescriptor> DetectAntigravityProfiles(string home, string local, string roaming,
            IEnumerable<string> commands, IEnumerable<string> explicitHomes, IEnumerable<string> roots, string store,
            bool processStateKnown = true)
        {
            var result = new List<LocalAgentDescriptor>();
            home = NormalProfilePath(home);
            if (home == null) return result;
            var homes = new HashSet<string>(ProfileComparer);
            var groups = new HashSet<string>(ProfileComparer);
            var aliases = new Dictionary<string, string>(ProfileComparer);
            var names = new Dictionary<string, string>(ProfileComparer);
            var knownData = new Dictionary<string, string>(ProfileComparer);
            var running = new Dictionary<string, List<string>>(ProfileComparer);
            var unresolved = new HashSet<string>(ProfileComparer);
            var ambiguous = new HashSet<string>(ProfileComparer);
            var observed = new HashSet<string>(ProfileComparer);
            string standardData = string.IsNullOrEmpty(roaming) ? null : NormalProfilePath(Path.Combine(roaming, "Antigravity"));
            if (ProfileMarker(home) || (!string.IsNullOrEmpty(local) && Directory.Exists(Path.Combine(local, @"Programs\Antigravity"))))
                homes.Add(home);
            foreach (string candidate in explicitHomes ?? new string[0])
            {
                string path = NormalProfilePath(candidate);
                if (SafeProfileFolder(path)) homes.Add(path);
            }
            foreach (string candidate in roots ?? new string[0])
            {
                string path = NormalProfilePath(candidate);
                if (path != null) groups.Add(path);
            }
            foreach (string file in ProfileRecordFiles(store))
            {
                if (!Regex.IsMatch(Path.GetFileName(file), @"\A[a-f0-9]{64}\.json\z")) continue;
                try
                {
                    string saved, data, display;
                    string alias = ReadProfileAlias(file, out saved, out data, out display);
                    if (!SafeProfileFolder(saved)) continue;
                    homes.Add(saved);
                    aliases[saved] = alias;
                    names[saved] = display;
                    if (data != null) knownData[saved] = data;
                }
                catch (Exception ex) { Trace.WriteLine("Antigravity profile read: " + ex.GetType().Name); }
            }
            foreach (string line in commands ?? new string[0])
            {
                string data = AntigravityDataArgument(line);
                if (data == null || !observed.Add(data)) continue;
                bool isDefault = data == "" || ProfileComparer.Equals(data, standardData);
                if (isDefault) data = standardData ?? "";
                var matches = new HashSet<string>(ProfileComparer);
                if (isDefault) matches.Add(home);
                else
                {
                    // An arbitrary custom user-data-dir under the current user is not evidence
                    // that the default home owns that instance. Remembered paths are hints only.
                    foreach (string match in HomesForData(data))
                        if (!ProfileComparer.Equals(match, home)) matches.Add(match);
                    foreach (var pair in knownData)
                        if (ProfileComparer.Equals(data, pair.Value) && !matches.Contains(pair.Key))
                            ambiguous.Add(pair.Key);
                }
                if (matches.Count != 1)
                {
                    ambiguous.UnionWith(matches);
                    unresolved.Add(data);
                    continue;
                }
                foreach (string match in matches)
                {
                    homes.Add(match);
                    List<string> users;
                    if (!running.TryGetValue(match, out users)) running[match] = users = new List<string>();
                    if (!users.Contains(data)) users.Add(data);
                }
            }
            foreach (string candidate in homes)
            {
                if (ProfileComparer.Equals(candidate, home) || !HomeFolder(candidate)) continue;
                string group = NormalProfilePath(Path.GetDirectoryName(Path.GetDirectoryName(candidate)));
                if (group != null && !ProfileComparer.Equals(group, home)) groups.Add(group);
            }
            foreach (string group in groups) AddProfileGroup(homes, group);
            var sorted = new List<string>(homes);
            sorted.Sort(ProfileComparer);
            foreach (string candidate in sorted)
            {
                if (!SafeProfileFolder(candidate)) continue;
                List<string> users;
                bool live = running.TryGetValue(candidate, out users);
                if (ambiguous.Contains(candidate) || (live && users.Count > 1))
                {
                    if (live) foreach (string userData in users) unresolved.Add(userData);
                    continue;
                }
                string alias, data, previousDisplay;
                aliases.TryGetValue(candidate, out alias);
                names.TryGetValue(candidate, out previousDisplay);
                knownData.TryGetValue(candidate, out data);
                string previousData = data;
                bool isDefault = ProfileComparer.Equals(home, candidate);
                if (live) data = users[0];
                else if (isDefault) data = standardData;
                var profile = new AntigravityProfile(candidate, data, store, live,
                    ProfileDefaultName(candidate, isDefault), processStateKnown);
                string config = Path.Combine(candidate, AntigravityConfig);
                var desc = new LocalAgentDescriptor(profile) {
                    Kind = LocalAgentKind.Antigravity, Id = "antigravity-" + profile.Fingerprint,
                    DisplayName = string.IsNullOrEmpty(alias) ? profile.DefaultName : alias,
                    ConfigPath = config, TargetDescription = config
                };
                RefreshAgentConfigState(desc);
                if (store != null && (previousDisplay != desc.DisplayName || !ProfileComparer.Equals(previousData, data)))
                {
                    try { SaveProfile(profile, null); }
                    catch (Exception ex) { Trace.WriteLine("Antigravity profile save: " + ex.GetType().Name); }
                }
                result.Add(desc);
            }
            foreach (string data in unresolved)
            {
                string name = ProfileDefaultName(data, false);
                result.Add(new LocalAgentDescriptor(new AntigravityProfile(null, data, store, true, name, true)) {
                    Kind = LocalAgentKind.Antigravity, Id = "antigravity-unbound-" + ProfileHash(data),
                    DisplayName = name, TargetDescription = data, Detail = I18n.T("agent.profile_mismatch"),
                    State = LocalAgentConfigState.ConfigError
                });
            }
            return result;
        }

        private static string AntigravityHttpToken(LocalAgentDescriptor desc, string token)
        {
            if (!desc.IsProfileBound || string.IsNullOrEmpty(token)) return token;
            string prefix = "ocu/antigravity/v1/" + desc.ProfileFingerprint;
            using (var mac = new HMACSHA256(Encoding.ASCII.GetBytes(token)))
                return "gcu-fal.ag1." + desc.ProfileFingerprint + "." +
                    BitConverter.ToString(mac.ComputeHash(Encoding.ASCII.GetBytes(prefix))).Replace("-", "").ToLowerInvariant();
        }

        private static string ProfileCoordinationDb()
        {
            return Path.GetFullPath(Path.Combine(AppPaths.GetUserDataDir(), "coordination.db"));
        }

        private static Map NewProfileEnvironment(LocalAgentDescriptor desc)
        {
            byte[] secret = new byte[32];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(secret);
            return new Map {
                {"OCU_AG_PROFILE", desc.ProfileFingerprint},
                {"OCU_AG_CREDENTIAL", BitConverter.ToString(secret).Replace("-", "").ToLowerInvariant()},
                {"GEMINI_MCP_COORDINATION_DB", ProfileCoordinationDb()}
            };
        }

        private static Map ReadProfileEnvironment(LocalAgentDescriptor desc, Map entry)
        {
            if (!desc.IsProfileBound) return null;
            Map env = Child(entry, "env");
            object fp, credential, db;
            if (env == null || !env.TryGetValue("OCU_AG_PROFILE", out fp) || !object.Equals(fp, desc.ProfileFingerprint) ||
                !env.TryGetValue("OCU_AG_CREDENTIAL", out credential) || !Regex.IsMatch(credential as string ?? "", @"\A[0-9a-f]{64}\z") ||
                !env.TryGetValue("GEMINI_MCP_COORDINATION_DB", out db) || !ProfileComparer.Equals(db as string, ProfileCoordinationDb()))
                return null;
            // Do not pass arbitrary host-supplied environment variables to the console's MCP probe.
            return new Map { {"OCU_AG_PROFILE", fp}, {"OCU_AG_CREDENTIAL", credential}, {"GEMINI_MCP_COORDINATION_DB", db} };
        }
    }
}
