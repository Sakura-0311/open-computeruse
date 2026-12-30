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

    internal sealed class AgentInstanceProfile
    {
        public LocalAgentKind Kind;
        public string KindSlug;
        public string IsolationRoot;
        public string UserDataDir;
        public string StoreDir;
        public string Fingerprint;
        public string DefaultName;
        public bool Running;
        public bool ProcessStateKnown;
        public bool IsDefaultInstance;
        public bool LegacyAntigravityV1;
    }

    internal sealed class InstanceEnvRecord
    {
        public string KindSlug;
        public string Profile;
        public string Credential;
        public string CoordinationDb;
        public string StateDir;
        public string SecretFilePath;

        public Dictionary<string, string> ToProbeEnvironment()
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (KindSlug == "antigravity")
            {
                map["OCU_AG_PROFILE"] = Profile;
                map["OCU_AG_CREDENTIAL"] = Credential;
            }
            else
            {
                map["OCU_AGENT_KIND"] = KindSlug;
                map["OCU_INSTANCE_PROFILE"] = Profile;
                map["OCU_INSTANCE_CREDENTIAL"] = Credential;
            }
            map["GEMINI_MCP_COORDINATION_DB"] = CoordinationDb;
            if (!string.IsNullOrEmpty(StateDir)) map["GEMINI_MCP_STATE_DIR"] = StateDir;
            return map;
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
                    if (File.Exists(path)) ReplaceFileAtomicWithRetry(tmp, path, null);
                    else File.Move(tmp, path);
                }
                finally { if (File.Exists(tmp)) { try { DeleteFileWithRetry(tmp); } catch { } } }
            }
        }

        internal static LocalAgentOpResult RenameAntigravityProfile(LocalAgentDescriptor desc, string name)
        {
            if (desc != null && desc.Kind != LocalAgentKind.Antigravity) return RenameAgentInstance(desc, name);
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

        // ReadProfileEnvironment(desc, string rawContent) lives in LocalAgentConnector.TestConnection.cs
        // and handles SecretFile, TOML .env and JSON env/environment uniformly.

        // ---------- Generic instance profile store, env and secret-file helpers ----------

        private static readonly Regex Hex64Regex = new Regex(@"\A[0-9a-f]{64}\z", RegexOptions.Compiled);
        private static readonly Regex SafeSlugRegex = new Regex(@"\A[a-z0-9-]+\z", RegexOptions.Compiled);

        private static bool IsHex64(string value)
        {
            return value != null && Hex64Regex.IsMatch(value);
        }

        private static string NewRandomHex(int byteCount)
        {
            byte[] secret = new byte[byteCount];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(secret);
            return BitConverter.ToString(secret).Replace("-", "").ToLowerInvariant();
        }

        internal static string GenericProfileStoreDir(string kindSlug)
        {
            if (string.IsNullOrEmpty(kindSlug) || !SafeSlugRegex.IsMatch(kindSlug) || GetAgentRegistrySpec(kindSlug) == null)
                throw new ArgumentException("Unsupported agent kind slug.");
            return Path.Combine(AppPaths.GetUserDataDir(), "agent-profiles", kindSlug);
        }

        internal static string InstanceFingerprint(string kindSlug, string isolationRoot)
        {
            string norm = NormalProfilePath(isolationRoot);
            if (norm == null || string.IsNullOrEmpty(kindSlug)) throw new ArgumentException("Invalid isolation root.");
            if (kindSlug == "antigravity") return ProfileHash(norm);
            return Sha256Hex("ocu/instance/v1/" + kindSlug + "/" + norm.ToUpperInvariant());
        }

        private static bool IsNonReparseExistingFile(string path, long maxBytes)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path) || Directory.Exists(path)) return false;
            try
            {
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return false;
                long length = new FileInfo(path).Length;
                return length > 0 && length <= maxBytes;
            }
            catch (Exception) { return false; }
        }

        internal static bool ReadInstanceProfileRecord(string path, string expectedKindSlug,
            out string isolationRoot, out string userDataDir, out string alias, out string displayName, out bool manual)
        {
            isolationRoot = userDataDir = alias = displayName = null;
            manual = false;
            if (string.IsNullOrEmpty(expectedKindSlug) || GetAgentRegistrySpec(expectedKindSlug) == null) return false;
            if (!IsNonReparseExistingFile(path, 16384)) return false;
            try
            {
                Map map = ParseJsonObject(File.ReadAllText(path, Encoding.UTF8));
                object kindObj, schemaObj, isoObj, aliasObj, userObj, dispObj, manualObj;
                if (map == null) return false;
                if (!map.TryGetValue("kind", out kindObj) || (kindObj as string) != expectedKindSlug) return false;
                if (!map.TryGetValue("schema_version", out schemaObj) || Convert.ToInt32(schemaObj) != 1) return false;
                if (!map.TryGetValue("isolation_root", out isoObj)) return false;
                string iso = NormalProfilePath(isoObj as string);
                if (iso == null) return false;
                string expectedFile = InstanceFingerprint(expectedKindSlug, iso) + ".json";
                if (!string.Equals(Path.GetFileName(path), expectedFile, StringComparison.Ordinal)) return false;
                map.TryGetValue("alias", out aliasObj);
                if (aliasObj != null && !(aliasObj is string)) return false;
                string aliasValue = aliasObj as string;
                if (!string.IsNullOrEmpty(aliasValue) && !ValidProfileAlias(aliasValue)) return false;
                map.TryGetValue("user_data_dir", out userObj);
                map.TryGetValue("display_name", out dispObj);
                map.TryGetValue("manual", out manualObj);

                string userData = userObj as string;
                string disp = dispObj as string;
                if (disp != null && (disp.IndexOf('\n') >= 0 || disp.IndexOf('\r') >= 0 || disp.Length > 160)) disp = null;
                isolationRoot = iso;
                userDataDir = string.IsNullOrEmpty(userData) ? null : NormalProfilePath(userData);
                alias = string.IsNullOrWhiteSpace(aliasValue) ? null : aliasValue.Trim();
                displayName = disp;
                manual = manualObj is bool && (bool)manualObj;
                return true;
            }
            catch (Exception) { return false; }
        }

        internal static void SaveInstanceProfile(AgentInstanceProfile profile, string alias, bool? manual = null)
        {
            if (profile == null || profile.KindSlug == "antigravity" || !AgentRegistry.IsSupportedInstanceSlug(profile.KindSlug))
                throw new ArgumentException("Generic instance profile requires a supported non-Antigravity kind.");
            string norm = NormalProfilePath(profile.IsolationRoot);
            if (norm == null || !SafeProfileFolder(norm))
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            string fp = InstanceFingerprint(profile.KindSlug, norm);
            if (!string.IsNullOrEmpty(profile.Fingerprint) && !profile.Fingerprint.Equals(fp, StringComparison.Ordinal))
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            if (alias != null && !ValidProfileAlias(alias)) throw new ArgumentException("Invalid alias.");
            string trimmedAlias = string.IsNullOrEmpty(alias) ? "" : alias.Trim();
            string store = GenericProfileStoreDir(profile.KindSlug);
            lock (ProfileStoreLock)
            {
                Directory.CreateDirectory(store);
                if (!SafeProfileFolder(store)) throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                string file = Path.Combine(store, fp + ".json");
                bool manualFlag = manual ?? false;
                if (File.Exists(file))
                {
                    string oldIso, oldUserData, oldAlias, oldDisplay;
                    bool oldManual;
                    if (!ReadInstanceProfileRecord(file, profile.KindSlug, out oldIso, out oldUserData, out oldAlias, out oldDisplay, out oldManual) ||
                        !ProfileComparer.Equals(oldIso, norm))
                        throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                    if (manual == null) manualFlag = oldManual;
                }
                string display = trimmedAlias.Length > 0 ? trimmedAlias : profile.DefaultName;
                var payload = new Map
                {
                    { "schema_version", 1 },
                    { "kind", profile.KindSlug },
                    { "isolation_root", norm },
                    { "user_data_dir", string.IsNullOrEmpty(profile.UserDataDir) ? "" : profile.UserDataDir },
                    { "alias", trimmedAlias },
                    { "display_name", display },
                    { "manual", manualFlag }
                };
                string tmp = file + "." + Guid.NewGuid().ToString("N") + ".tmp";
                byte[] bytes = Utf8NoBom.GetBytes(new JavaScriptSerializer().Serialize(payload));
                try
                {
                    WritePrivateFile(tmp, bytes);
                    if (File.Exists(file)) ReplaceFileAtomicWithRetry(tmp, file, null); else File.Move(tmp, file);
                }
                finally
                {
                    try { if (File.Exists(tmp)) DeleteFileWithRetry(tmp); } catch { }
                }
            }
        }

        internal static bool BindAntigravityInstanceDirectory(string homeFolder, string userDataDir, string alias)
        {
            string home = NormalProfilePath(homeFolder);
            if (home == null || !SafeProfileFolder(home)) return false;
            string data = NormalProfilePath(userDataDir);
            if (data == null || !SafeProfileFolder(data)) return false;
            string defaultName = "Antigravity";
            string display = string.IsNullOrEmpty(alias) ? defaultName : alias.Trim();
            if (!ValidProfileAlias(display)) throw new ArgumentException("Invalid alias.");
            string store = Path.Combine(AppPaths.GetUserDataDir(), "antigravity-profiles");
            var profile = new AntigravityProfile(home, data, store, false, defaultName, true);
            SaveProfile(profile, display);
            return true;
        }

        internal static LocalAgentOpResult RenameAgentInstance(LocalAgentDescriptor desc, string name)
        {
            if (desc != null && desc.Kind == LocalAgentKind.Antigravity) return RenameAntigravityProfile(desc, name);
            try
            {
                if (desc == null || desc.AgentProfile == null || !desc.IsProfileBound || !AgentRegistry.IsSupportedInstanceSlug(desc.AgentProfile.KindSlug))
                    throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
                if (spec == null || !spec.SupportsRename) throw new InvalidDataException(I18n.T("agent.err_invalid_entry"));
                if (name != null && !ValidProfileAlias(name)) throw new InvalidDataException(I18n.T("agent.err_invalid_entry"));
                string trimmed = name == null ? "" : name.Trim();
                VerifyProfilePath(desc, desc.ConfigPath);
                SaveInstanceProfile(desc.AgentProfile, trimmed, null);
                desc.DisplayName = trimmed.Length == 0 ? desc.AgentProfile.DefaultName : trimmed;
                return new LocalAgentOpResult { Ok = true, Message = "" };
            }
            catch (Exception ex) { return new LocalAgentOpResult { Ok = false, Message = ex.Message }; }
        }

        internal static LocalAgentDescriptor RegisterManualInstance(LocalAgentKind kind, string path, string alias = null,
            string home = null, string roaming = null, string local = null, string dshHome = null, string kimiHome = null)
        {
            AgentRegistrySpec spec = GetAgentRegistrySpec(kind);
            if (spec == null || !spec.SupportsManualAdd || kind == LocalAgentKind.Dsh || !AgentRegistry.IsSupportedInstanceSlug(spec.KindSlug))
                throw new ArgumentException("This agent kind does not support manual instance registration.");
            string homeDir = string.IsNullOrEmpty(home) ? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) : home;
            string roamingDir = string.IsNullOrEmpty(roaming) ? Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData) : roaming;
            string localDir = string.IsNullOrEmpty(local) ? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData) : local;
            string root = NormalProfilePath(path);
            if (root == null || !SafeProfileFolder(root))
                throw new InvalidDataException("Instance path must be an existing non-reparse local directory.");

            string isolationRoot = spec.InstanceMode == MultiInstanceMode.UserDataDirConfig ? root : ResolveExplicitHomeRoot(spec, root);
            isolationRoot = NormalProfilePath(isolationRoot);
            if (isolationRoot == null || !SafeProfileFolder(isolationRoot))
                throw new InvalidDataException("Could not resolve a safe isolation root for this instance.");
            if (!HasInstanceMarker(spec, isolationRoot))
                throw new InvalidDataException(I18n.T("mi.manual_no_marker"));

            string defaultRoot = DefaultInstanceIsolationRoot(spec, homeDir, localDir, roamingDir, dshHome, kimiHome);
            bool isDefault = defaultRoot != null && ProfileComparer.Equals(isolationRoot, defaultRoot);
            string fp = InstanceFingerprint(spec.KindSlug, isolationRoot);
            string defaultName = InstanceDefaultDisplayName(spec, isolationRoot, isDefault);
            string display = string.IsNullOrWhiteSpace(alias) ? defaultName : ValidatedAliasOrThrow(alias).Trim();

            var profile = new AgentInstanceProfile
            {
                Kind = spec.Kind, KindSlug = spec.KindSlug, IsolationRoot = isolationRoot,
                UserDataDir = spec.InstanceMode == MultiInstanceMode.UserDataDirConfig ? isolationRoot : null,
                StoreDir = GenericProfileStoreDir(spec.KindSlug), Fingerprint = fp, DefaultName = defaultName,
                Running = false, ProcessStateKnown = true, IsDefaultInstance = isDefault, LegacyAntigravityV1 = false
            };
            SaveInstanceProfile(profile, alias, true);

            string configPath = InstanceConfigPathForRoot(spec, isolationRoot);
            string cli = spec.Kind == LocalAgentKind.ClaudeCode
                ? FindClaudeCliPath(homeDir, roamingDir, Environment.GetEnvironmentVariable("PATH"))
                : SpecCliPath(spec, homeDir, localDir, roamingDir, Environment.GetEnvironmentVariable("PATH"));
            var desc = new LocalAgentDescriptor(profile)
            {
                Kind = spec.Kind,
                Id = isDefault ? spec.KindSlug : spec.KindSlug + "-" + fp,
                DisplayName = display,
                ConfigPath = configPath,
                TargetDescription = spec.Kind == LocalAgentKind.ClaudeCode ? "claude mcp (--scope user)" : configPath,
                CliPath = cli,
                IsToml = spec.Kind == LocalAgentKind.Codex,
                UsesClaudeCli = spec.Kind == LocalAgentKind.ClaudeCode,
                State = LocalAgentConfigState.NotConfigured,
                DetectedTransport = LocalAgentTransport.Stdio,
                Detail = ""
            };
            RefreshAgentConfigState(desc);
            return desc;
        }

        private static string ValidatedAliasOrThrow(string alias)
        {
            if (alias == null || !ValidProfileAlias(alias)) throw new ArgumentException("Invalid alias.");
            return alias;
        }

        internal static bool RemoveInstanceRecord(LocalAgentDescriptor desc)
        {
            if (desc == null || desc.AgentProfile == null) return false;
            return RemoveInstanceRecord(desc.AgentProfile.KindSlug, desc.ProfileFingerprint);
        }

        internal static bool RemoveInstanceRecord(string kindSlug, string fingerprint)
        {
            if (string.IsNullOrEmpty(kindSlug) || !IsHex64(fingerprint) || GetAgentRegistrySpec(kindSlug) == null) return false;
            // Optimization-7: removing a registration also cleans its OCU-owned private secret file
            // (claude-code only; DeleteInstanceSecretFile guards hardlinks/reparse/attributes).
            // User data directories and user files are never touched.
            try { DeleteInstanceSecretFile(kindSlug, fingerprint); } catch (Exception) { }
            string dir = GenericProfileStoreDir(kindSlug);
            string file = Path.Combine(dir, fingerprint + ".json");
            if (!File.Exists(file)) return false;
            try
            {
                if (!SafeProfileFolder(dir)) return false;
                if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0) return false;
                File.Delete(file);
                return true;
            }
            catch (Exception) { return false; }
        }

        private const string SafeModeIn1HttpError = "mi.safe_mode_http_body";

        internal static bool TryGetInstanceHttpToken(LocalAgentDescriptor desc, string token, out string derived, out string error)
        {
            derived = null;
            error = null;
            if (desc == null || !desc.IsProfileBound || string.IsNullOrEmpty(token))
            {
                derived = token;
                return true;
            }
            AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
            string kindSlug = spec != null ? spec.KindSlug : null;
            if (!AgentRegistry.IsSupportedInstanceSlug(kindSlug) || !IsHex64(desc.ProfileFingerprint))
            {
                error = "Instance identity is invalid or unsupported for derived HTTP credentials.";
                return false;
            }
            if (kindSlug == "antigravity")
            {
                derived = AntigravityHttpToken(desc, token);
                return !string.IsNullOrEmpty(derived) && derived.StartsWith("gcu-fal.ag1.", StringComparison.Ordinal);
            }
            if (!token.StartsWith("gcu-fal.", StringComparison.Ordinal))
            {
                string localized = I18n.F(SafeModeIn1HttpError, desc.DisplayName ?? desc.Id ?? "");
                error = (!string.IsNullOrEmpty(localized) && !localized.StartsWith(SafeModeIn1HttpError, StringComparison.Ordinal))
                    ? localized
                    : "Safe Mode does not support derived HTTP credentials (backend returns 401); use Stdio transport or enable Full Access Local HTTP.";
                return false;
            }
            string hmacHex;
            using (var mac = new HMACSHA256(Encoding.UTF8.GetBytes(token)))
                hmacHex = BitConverter.ToString(mac.ComputeHash(Encoding.UTF8.GetBytes("ocu/instance/v1/" + kindSlug + "/" + desc.ProfileFingerprint))).Replace("-", "").ToLowerInvariant();
            derived = "gcu-fal.in1." + kindSlug + "." + desc.ProfileFingerprint + "." + hmacHex;
            return true;
        }

        internal static string InstanceHttpToken(LocalAgentDescriptor desc, string token)
        {
            string derived, error;
            if (!TryGetInstanceHttpToken(desc, token, out derived, out error)) throw new InvalidOperationException(error);
            return derived;
        }

        private static bool TryExtractEnvMapFromConfig(LocalAgentDescriptor desc, string originalText, out Map envMap)
        {
            envMap = null;
            if (desc == null || string.IsNullOrEmpty(originalText)) return false;
            AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
            try
            {
                if (desc.IsToml)
                {
                    const string headerName = "[mcp_servers.open-computeruse.env]";
                    string[] lines = originalText.Replace("\r\n", "\n").Split('\n');
                    bool inEnv = false;
                    var map = new Map();
                    var kv = new Regex(@"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$");
                    foreach (string rawLine in lines)
                    {
                        string line = rawLine.Trim();
                        if (line.StartsWith("[", StringComparison.Ordinal))
                        {
                            if (inEnv) break;
                            if (line == headerName) inEnv = true;
                            continue;
                        }
                        if (!inEnv || line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
                        Match m = kv.Match(line);
                        if (!m.Success) continue;
                        string value = ParseEnvTomlValue(m.Groups[2].Value.Trim());
                        if (value != null) map[m.Groups[1].Value] = value;
                    }
                    if (!inEnv || map.Count == 0) return false;
                    envMap = map;
                    return true;
                }
                Map entry = ReadServer(desc, originalText);
                if (entry == null) return false;
                string key = spec != null && !string.IsNullOrEmpty(spec.StdioEnvKey) ? spec.StdioEnvKey : "env";
                object block;
                if (!entry.TryGetValue(key, out block) || !(block is Map)) return false;
                envMap = (Map)block;
                return envMap.Count > 0;
            }
            catch (Exception) { envMap = null; return false; }
        }

        private static string ParseEnvTomlValue(string rawVal)
        {
            if (string.IsNullOrEmpty(rawVal)) return null;
            if (rawVal[0] == '"')
            {
                var sb = new StringBuilder();
                bool closed = false;
                for (int i = 1; i < rawVal.Length; i++)
                {
                    char c = rawVal[i];
                    if (c == '"') { closed = true; break; }
                    if (c == '\\' && i + 1 < rawVal.Length)
                    {
                        i++;
                        char e = rawVal[i];
                        if (e == 'n') sb.Append('\n');
                        else if (e == 't') sb.Append('\t');
                        else if (e == 'r') sb.Append('\r');
                        else sb.Append(e);
                    }
                    else sb.Append(c);
                }
                return closed ? sb.ToString() : null;
            }
            if (rawVal[0] == '\'')
            {
                int end = rawVal.IndexOf('\'', 1);
                return end > 1 ? rawVal.Substring(1, end - 1) : null;
            }
            int hash = rawVal.IndexOf('#');
            string bare = (hash >= 0 ? rawVal.Substring(0, hash) : rawVal).Trim();
            return bare.Length > 0 ? bare : null;
        }

        internal static Map BuildOrReuseInstanceEnvironment(LocalAgentDescriptor desc, string originalText)
        {
            if (desc == null || !desc.IsProfileBound || !IsHex64(desc.ProfileFingerprint))
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
            string kindSlug = spec != null ? spec.KindSlug : null;
            string db = Path.GetFullPath(ProfileCoordinationDb());
            string stateDir = Path.GetFullPath(AppPaths.GetUserDataDir());

            // Antigravity keeps v4.4.0 behavior: re-enabling Stdio mints a fresh OCU_AG_CREDENTIAL.
            if (kindSlug == "antigravity" || desc.Kind == LocalAgentKind.Antigravity)
            {
                return new Map
                {
                    { "OCU_AG_PROFILE", desc.ProfileFingerprint },
                    { "OCU_AG_CREDENTIAL", NewRandomHex(32) },
                    { "GEMINI_MCP_COORDINATION_DB", db },
                    { "GEMINI_MCP_STATE_DIR", stateDir }
                };
            }

            if (!AgentRegistry.IsSupportedInstanceSlug(kindSlug))
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));

            string credential = null;
            Map existingMap;
            if (TryExtractEnvMapFromConfig(desc, originalText, out existingMap) && existingMap != null)
            {
                object kindObj, profileObj, credObj, dbObj;
                existingMap.TryGetValue("OCU_AGENT_KIND", out kindObj);
                existingMap.TryGetValue("OCU_INSTANCE_PROFILE", out profileObj);
                existingMap.TryGetValue("OCU_INSTANCE_CREDENTIAL", out credObj);
                existingMap.TryGetValue("GEMINI_MCP_COORDINATION_DB", out dbObj);
                string oldKind = kindObj as string;
                string oldProfile = profileObj as string;
                string oldCred = credObj as string;
                string oldDb = dbObj as string;
                bool sameDb = false;
                if (!string.IsNullOrEmpty(oldDb))
                {
                    try { sameDb = string.Equals(Path.GetFullPath(oldDb), db, StringComparison.OrdinalIgnoreCase); } catch { }
                }
                if (oldKind == kindSlug && oldProfile == desc.ProfileFingerprint && IsHex64(oldCred) && sameDb)
                    credential = oldCred;
            }
            if (credential == null) credential = NewRandomHex(32);

            return new Map
            {
                { "OCU_AGENT_KIND", kindSlug },
                { "OCU_INSTANCE_PROFILE", desc.ProfileFingerprint },
                { "OCU_INSTANCE_CREDENTIAL", credential },
                { "GEMINI_MCP_COORDINATION_DB", db },
                { "GEMINI_MCP_STATE_DIR", stateDir }
            };
        }

        internal static string InstanceSecretDirectory()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "agent-secrets");
        }

        internal static string InstanceSecretFilePath(string kindSlug, string fingerprint)
        {
            if (kindSlug != "claude-code" || !IsHex64(fingerprint)) throw new ArgumentException("Invalid secret-file kind or profile.");
            return Path.Combine(InstanceSecretDirectory(), kindSlug + "-" + fingerprint + ".secret");
        }

        internal static string WriteInstanceSecretFile(LocalAgentDescriptor desc, bool reuseExisting)
        {
            if (desc == null || desc.Kind != LocalAgentKind.ClaudeCode || !desc.IsProfileBound || !IsHex64(desc.ProfileFingerprint))
                throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
            string fp = desc.ProfileFingerprint;
            string path = InstanceSecretFilePath("claude-code", fp);
            string stateDir = Path.GetFullPath(AppPaths.GetUserDataDir());
            string db = Path.GetFullPath(ProfileCoordinationDb());

            if (reuseExisting && File.Exists(path))
            {
                InstanceEnvRecord existing;
                if (TryReadInstanceSecretFile(path, "claude-code", fp, out existing) &&
                    string.Equals(Path.GetFullPath(existing.CoordinationDb), db, StringComparison.OrdinalIgnoreCase))
                    return path;
            }

            string dir = InstanceSecretDirectory();
            lock (ProfileStoreLock)
            {
                Directory.CreateDirectory(dir);
                if (!SafeProfileFolder(dir)) throw new InvalidDataException(I18n.T("agent.profile_mismatch"));
                if (File.Exists(path) && !IsNonReparseExistingFile(path, 2048))
                    throw new InvalidDataException("Refusing to overwrite an unsafe instance secret file.");

                var payload = new Map
                {
                    { "schema_version", 1 },
                    { "kind", "claude-code" },
                    { "profile", fp },
                    { "credential", NewRandomHex(32) },
                    { "state_dir", stateDir },
                    { "coordination_db", db }
                };
                byte[] bytes = Utf8NoBom.GetBytes(new JavaScriptSerializer().Serialize(payload));
                string tmp = Path.Combine(dir, ".tmp-" + Guid.NewGuid().ToString("N") + ".secret");
                try
                {
                    WritePrivateFile(tmp, bytes);
                    TightenFileAclToCurrentUser(tmp);
                    if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
                    TightenFileAclToCurrentUser(path);
                }
                finally
                {
                    try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                }
            }

            InstanceEnvRecord written;
            if (!TryReadInstanceSecretFile(path, "claude-code", fp, out written))
                throw new InvalidDataException("Instance secret file failed verification after write: " + lastSecretFailure);
            return path;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct SecretByHandleFileInfo
        {
            public uint FileAttributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
            public System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
            public System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
            public uint VolumeSerialNumber;
            public uint FileSizeHigh;
            public uint FileSizeLow;
            public uint NumberOfLinks;
            public uint FileIndexHigh;
            public uint FileIndexLow;
        }

        [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern Microsoft.Win32.SafeHandles.SafeFileHandle SecCreateFile(
            string fileName, uint desiredAccess, uint shareMode, IntPtr securityAttributes, uint creationDisposition, uint flagsAndAttributes, IntPtr templateFile);

        [DllImport("kernel32.dll", EntryPoint = "GetFileInformationByHandle", SetLastError = true)]
        private static extern bool SecGetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle file, out SecretByHandleFileInfo info);

        private static bool HasSingleLinkNoReparse(string path)
        {
            const uint FILE_READ_ATTRIBUTES = 0x80;
            const uint FILE_SHARE_READ_WRITE = 3;
            const uint OPEN_EXISTING = 3;
            const uint OPEN_FLAGS = 0x02200000; // FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS
            try
            {
                using (var handle = SecCreateFile(path, FILE_READ_ATTRIBUTES, FILE_SHARE_READ_WRITE, IntPtr.Zero, OPEN_EXISTING, OPEN_FLAGS, IntPtr.Zero))
                {
                    if (handle == null || handle.IsInvalid) return false;
                    SecretByHandleFileInfo info;
                    if (!SecGetFileInformationByHandle(handle, out info)) return false;
                    const uint FILE_ATTRIBUTE_REPARSE_POINT = 0x0400;
                    if ((info.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0) return false;
                    return info.NumberOfLinks == 1;
                }
            }
            catch (Exception) { return false; }
        }

        // Optimization-8: per-thread so concurrent secret reads/writes cannot clobber each other's
        // failure reason (the producer TryReadInstanceSecretFile and its consumer run on one thread).
        [ThreadStatic]
        private static string lastSecretFailure;

        private static bool SecretReject(string why)
        {
            lastSecretFailure = why;
            return false;
        }

        internal static bool TryReadInstanceSecretFile(string path, string expectedKindSlug, string expectedProfile, out InstanceEnvRecord record)
        {
            record = null;
            lastSecretFailure = "";
            if (string.IsNullOrEmpty(path) || expectedKindSlug != "claude-code") return SecretReject("bad-args");
            try
            {
                string full = Path.GetFullPath(path);
                string dir = Path.GetFullPath(InstanceSecretDirectory());
                if (!string.Equals(Path.GetDirectoryName(full), dir, StringComparison.OrdinalIgnoreCase)) return SecretReject("dir-mismatch:" + Path.GetDirectoryName(full) + " vs " + dir);
                string fileName = Path.GetFileName(full);
                Match nameMatch = Regex.Match(fileName, @"\Aclaude-code-([0-9a-f]{64})\.secret\z");
                if (!nameMatch.Success) return SecretReject("name-regex:" + fileName);
                string fileProfile = nameMatch.Groups[1].Value;
                if (expectedProfile != null && !fileProfile.Equals(expectedProfile, StringComparison.Ordinal)) return SecretReject("profile-mismatch");
                if (!SafeProfileFolder(dir)) return SecretReject("dir-unsafe");
                if (!IsNonReparseExistingFile(full, 2048)) return SecretReject("file-attr-size");
                if (!HasSingleLinkNoReparse(full)) return SecretReject("nlink-or-handle");

                Map map = ParseJsonObject(File.ReadAllText(full, Encoding.UTF8));
                if (map == null) return SecretReject("json-null");
                object schemaObj, kindObj, profileObj, credObj, stateObj, dbObj;
                map.TryGetValue("schema_version", out schemaObj);
                if (schemaObj == null || Convert.ToInt32(schemaObj) != 1) return SecretReject("schema:" + (schemaObj == null ? "null" : schemaObj.GetType().Name));
                map.TryGetValue("kind", out kindObj);
                map.TryGetValue("profile", out profileObj);
                map.TryGetValue("credential", out credObj);
                map.TryGetValue("state_dir", out stateObj);
                map.TryGetValue("coordination_db", out dbObj);
                if ((kindObj as string) != "claude-code") return SecretReject("kind");
                string profile = profileObj as string;
                string credential = credObj as string;
                string stateDir = stateObj as string;
                string db = dbObj as string;
                if (profile != fileProfile || !IsHex64(profile) || !IsHex64(credential)) return SecretReject("profile-cred-hex");
                if (string.IsNullOrEmpty(stateDir) || !Path.IsPathRooted(stateDir)) return SecretReject("state-rooted");
                if (string.IsNullOrEmpty(db) || !Path.IsPathRooted(db)) return SecretReject("db-rooted");

                record = new InstanceEnvRecord
                {
                    KindSlug = "claude-code",
                    Profile = profile,
                    Credential = credential,
                    CoordinationDb = Path.GetFullPath(db),
                    StateDir = Path.GetFullPath(stateDir),
                    SecretFilePath = full
                };
                return true;
            }
            catch (Exception ex) { return SecretReject("exception:" + ex.GetType().Name + ":" + ex.Message); }
        }

        internal static bool DeleteInstanceSecretFile(string kindSlug, string fingerprint)
        {
            if (kindSlug != "claude-code" || !IsHex64(fingerprint)) return false;
            string path = InstanceSecretFilePath(kindSlug, fingerprint);
            if (!File.Exists(path)) return false;
            try
            {
                if (!HasSingleLinkNoReparse(path) || !IsNonReparseExistingFile(path, 2048)) return false;
                File.Delete(path);
                return true;
            }
            catch (Exception) { return false; }
        }

        // ---------- Persistent instance binding snapshot & auto-recovery ----------

        private const string InstanceBindingsFileName = "instance-bindings.json";
        private static readonly object InstanceBindingsLock = new object();

        private static string InstanceBindingsFilePath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), InstanceBindingsFileName);
        }

        internal static Dictionary<string, Dictionary<string, object>> LoadInstanceBindingSnapshot()
        {
            var result = new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);
            string path = InstanceBindingsFilePath();
            lock (InstanceBindingsLock)
            {
                try
                {
                    if (!File.Exists(path)) return result;
                    var root = ParseJsonObject(File.ReadAllText(path, Encoding.UTF8));
                    if (root == null) return result;
                    object instObj;
                    if (!root.TryGetValue("instances", out instObj) || !(instObj is Dictionary<string, object>))
                        return result;
                    var instMap = (Dictionary<string, object>)instObj;
                    foreach (var kv in instMap)
                    {
                        var rec = kv.Value as Dictionary<string, object>;
                        if (rec != null) result[kv.Key] = rec;
                    }
                }
                catch (Exception) { }
            }
            return result;
        }

        internal static void SaveInstanceBindingSnapshot(IEnumerable<LocalAgentDescriptor> agents)
        {
            if (agents == null) return;
            lock (InstanceBindingsLock)
            {
                try
                {
                    var instances = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                    string nowUtc = DateTime.UtcNow.ToString("o");
                    foreach (var a in agents)
                    {
                        if (a == null || string.IsNullOrEmpty(a.Id)) continue;
                        AgentRegistrySpec spec = GetAgentRegistrySpec(a.Kind);
                        string kindSlug = spec != null ? spec.KindSlug : (a.Kind == LocalAgentKind.Antigravity ? "antigravity" : a.Kind.ToString().ToLowerInvariant());
                        bool isConfigured = (a.State == LocalAgentConfigState.Connected || a.State == LocalAgentConfigState.ConfiguredUnverified);
                        instances[a.Id] = new Dictionary<string, object>
                        {
                            { "id", a.Id },
                            { "kind", kindSlug },
                            { "fingerprint", a.ProfileFingerprint ?? "" },
                            { "isolation_root", a.ProfileHome ?? "" },
                            { "config_path", a.ConfigPath ?? "" },
                            { "alias", a.DisplayName ?? "" },
                            { "state", a.State.ToString() },
                            { "transport", a.DetectedTransport.ToString() },
                            { "bound", a.IsProfileBound },
                            { "configured", isConfigured },
                            { "updated_at_utc", nowUtc }
                        };
                    }
                    var payload = new Dictionary<string, object>
                    {
                        { "schema_version", 1 },
                        { "updated_at_utc", nowUtc },
                        { "instances", instances }
                    };
                    string path = InstanceBindingsFilePath();
                    string dir = Path.GetDirectoryName(path);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                    try
                    {
                        WritePrivateFile(tmp, Utf8NoBom.GetBytes(new JavaScriptSerializer().Serialize(payload)));
                        if (File.Exists(path)) ReplaceFileAtomicWithRetry(tmp, path, null);
                        else File.Move(tmp, path);
                    }
                    finally
                    {
                        if (File.Exists(tmp)) { try { DeleteFileWithRetry(tmp); } catch { } }
                    }
                }
                catch (Exception ex)
                {
                    Trace.WriteLine("SaveInstanceBindingSnapshot failed: " + ex.GetType().Name);
                }
            }
        }

        internal static void ReconcileAndPersistInstanceBindings(List<LocalAgentDescriptor> agents)
        {
            if (agents == null || agents.Count == 0) return;
            try
            {
                var prior = LoadInstanceBindingSnapshot();
                for (int i = 0; i < agents.Count; i++)
                {
                    var a = agents[i];
                    if (a == null || string.IsNullOrEmpty(a.Id)) continue;

                    // Restore saved alias if current display name is still the default name.
                    Dictionary<string, object> prev;
                    string savedAlias = null;
                    if (prior.TryGetValue(a.Id, out prev) && prev != null)
                    {
                        object aliasObj;
                        if (prev.TryGetValue("alias", out aliasObj) && aliasObj is string)
                        {
                            string cand = ((string)aliasObj).Trim();
                            if (cand.Length > 0 && ValidProfileAlias(cand))
                                savedAlias = cand;
                        }
                    }

                    bool isConfigured = (a.State == LocalAgentConfigState.Connected || a.State == LocalAgentConfigState.ConfiguredUnverified);
                    if (a.Kind != LocalAgentKind.Antigravity && a.IsProfileBound && a.AgentProfile != null &&
                        AgentRegistry.IsSupportedInstanceSlug(a.AgentProfile.KindSlug) &&
                        !string.IsNullOrEmpty(a.ProfileFingerprint) && IsHex64(a.ProfileFingerprint))
                    {
                        try
                        {
                            string storeDir = GenericProfileStoreDir(a.AgentProfile.KindSlug);
                            string profileFile = Path.Combine(storeDir, a.ProfileFingerprint + ".json");
                            bool fileExists = File.Exists(profileFile);
                            if (!fileExists && (isConfigured || !string.IsNullOrEmpty(savedAlias)))
                            {
                                string aliasToPersist = !string.IsNullOrEmpty(savedAlias) &&
                                    !string.Equals(savedAlias, a.AgentProfile.DefaultName, StringComparison.Ordinal)
                                    ? savedAlias
                                    : "";
                                SaveInstanceProfile(a.AgentProfile, aliasToPersist, false);
                                if (!string.IsNullOrEmpty(aliasToPersist))
                                    a.DisplayName = aliasToPersist;
                            }
                            else if (fileExists && !string.IsNullOrEmpty(savedAlias) &&
                                string.Equals(a.DisplayName, a.AgentProfile.DefaultName, StringComparison.Ordinal) &&
                                !string.Equals(savedAlias, a.AgentProfile.DefaultName, StringComparison.Ordinal))
                            {
                                SaveInstanceProfile(a.AgentProfile, savedAlias, null);
                                a.DisplayName = savedAlias;
                            }
                        }
                        catch (Exception) { }
                    }
                }
                SaveInstanceBindingSnapshot(agents);
            }
            catch (Exception ex)
            {
                Trace.WriteLine("ReconcileAndPersistInstanceBindings failed: " + ex.GetType().Name);
            }
        }
    }
}
