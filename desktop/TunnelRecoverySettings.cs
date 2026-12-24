using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal static class TunnelRecoverySettings
    {
        private static string ConfigPath { get { return Path.Combine(AppPaths.GetUserDataDir(), "tunnel-recovery.json"); } }

        internal static bool AutoFallback
        {
            get
            {
                try
                {
                    if (!File.Exists(ConfigPath)) return true;
                    var value = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(ConfigPath, Encoding.UTF8)) as Dictionary<string, object>;
                    if (value == null) return false;
                    object enabled;
                    return !value.TryGetValue("auto_fallback", out enabled) || (enabled is bool && (bool)enabled);
                }
                catch { return false; }
            }
        }

        internal static void Save(bool enabled)
        {
            var path = ConfigPath;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(tmp, "{\"auto_fallback\":" + (enabled ? "true" : "false") + "}\n", new UTF8Encoding(false));
                if (File.Exists(path)) File.Replace(tmp, path, null);
                else File.Move(tmp, path);
            }
            finally { if (File.Exists(tmp)) File.Delete(tmp); }
        }

        internal static bool TryFallbackUrl(string value, out string normalized)
        {
            normalized = null;
            Uri uri;
            if (String.IsNullOrEmpty(value) || value.Length > 255 || !Uri.TryCreate(value, UriKind.Absolute, out uri) ||
                uri.Scheme != "https" || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
                uri.AbsolutePath != "/mcp" || uri.Query.Length != 0 || uri.Fragment.Length != 0 ||
                !uri.Host.EndsWith(".ts.net", StringComparison.OrdinalIgnoreCase) ||
                uri.Host.Split('.').Length < 3 || Uri.CheckHostName(uri.Host) != UriHostNameType.Dns)
                return false;
            normalized = uri.AbsoluteUri;
            return true;
        }

        internal static string Diagnostic(string reason)
        {
            switch (reason)
            {
                case "dns-failed": return I18n.T("tunnel.dns");
                case "connect-timeout": return I18n.T("tunnel.timeout");
                case "tls-failed": return I18n.T("tunnel.tls");
                case "node-refused": return I18n.T("tunnel.refused");
                case "proxy-blocked": return I18n.T("tunnel.proxy");
                case "identity-acl-failed": return I18n.T("tunnel.identity_acl_failed");
                case "ssh-security": return I18n.T("tunnel.security");
                case "remote-disabled": return I18n.T("tunnel.remote_disabled");
                case "fallback-trying": return I18n.T("tunnel.trying");
                case "fallback-disabled": return I18n.T("tunnel.fallback_disabled");
                case "fallback-not-installed": return I18n.T("ts.err_not_installed");
                case "fallback-not-logged-in": return I18n.T("ts.err_not_logged_in");
                case "fallback-busy": return I18n.T("tunnel.fallback_busy");
                case "fallback-failed": case "fallback-unavailable": return I18n.T("ts.err_generic");
                case "resume": return I18n.T("tunnel.resume");
                default: return null;
            }
        }

        internal static string ProxyHint(string reason, bool detected)
        {
            if (!detected || (reason != "dns-failed" && reason != "connect-timeout" && reason != "node-refused" && reason != "ssh-failed")) return "";
            return " " + I18n.T("tunnel.proxy");
        }

        internal static string BackupHint(string reason)
        {
            var detail = Diagnostic(reason);
            return String.IsNullOrEmpty(detail) ? "" : " Funnel: " + detail;
        }

        internal static bool OpenLog(string root)
        {
            if (String.IsNullOrEmpty(root)) return false;
            var path = Path.Combine(root, ".state", "ssh-v2", "tunnel.log");
            if (!File.Exists(path)) return false;
            try { Process.Start(new ProcessStartInfo(path) { UseShellExecute = true }); return true; }
            catch { return false; }
        }

        internal static string ManualAclFixCommand(string root)
        {
            var keyPath = String.IsNullOrEmpty(root)
                ? @".state\ssh-v2\id_ed25519"
                : Path.Combine(root, ".state", "ssh-v2", "id_ed25519");
            return "icacls \"" + keyPath + "\" /inheritance:r /grant:r \"%USERNAME%:(F)\" \"SYSTEM:(R)\"";
        }

        internal static bool TryRepairIdentityAcl(string root, out string command)
        {
            command = ManualAclFixCommand(root);
            if (String.IsNullOrEmpty(root)) return false;
            var keyPath = Path.Combine(root, ".state", "ssh-v2", "id_ed25519");
            if (!File.Exists(keyPath)) return false;
            try
            {
                if ((File.GetAttributes(keyPath) & FileAttributes.ReparsePoint) != 0) return false;
                var security = File.GetAccessControl(keyPath);
                security.SetAccessRuleProtection(true, false);
                var existing = security.GetAccessRules(true, true, typeof(SecurityIdentifier));
                foreach (FileSystemAccessRule rule in existing)
                    security.RemoveAccessRuleSpecific(rule);
                var currentUser = WindowsIdentity.GetCurrent().User;
                var systemSid = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
                security.SetAccessRule(new FileSystemAccessRule(currentUser, FileSystemRights.FullControl, AccessControlType.Allow));
                security.AddAccessRule(new FileSystemAccessRule(systemSid, FileSystemRights.Read, AccessControlType.Allow));
                File.SetAccessControl(keyPath, security);
                return true;
            }
            catch
            {
                return false;
            }
        }
    }
}
