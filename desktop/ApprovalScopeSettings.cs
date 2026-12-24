using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Security;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal sealed class ApprovalScopeSettingsStore
    {
        internal static KeyValuePair<string, string>[] Scopes
        {
            get
            {
                return new KeyValuePair<string, string>[]
                {
                    Pair("window_grants", I18n.T("scope.window_grants")),
                    Pair("app_launch", I18n.T("scope.app_launch")),
                    Pair("clipboard_read", I18n.T("scope.clipboard_read")),
                    Pair("clipboard_write", I18n.T("scope.clipboard_write")),
                    Pair("destructive_delete", I18n.T("scope.destructive_delete")),
                    Pair("sensitive_actions", I18n.T("scope.sensitive_actions")),
                    Pair("browser", I18n.T("scope.browser")),
                    Pair("shell", I18n.T("scope.shell")),
                    Pair("filesystem", I18n.T("scope.filesystem")),
                };
            }
        }

        private readonly string root;

        internal ApprovalScopeSettingsStore(string root)
        {
            this.root = root;
        }

        private static KeyValuePair<string, string> Pair(string key, string label)
        {
            return new KeyValuePair<string, string>(key, label);
        }

        internal Dictionary<string, object> Read()
        {
            return Run(null);
        }

        internal Dictionary<string, object> Save(bool scopeOnly, Dictionary<string, bool> scopes)
        {
            return Run(new { approval_mode = scopeOnly ? "scope_only" : "interactive", approval_scopes = scopes });
        }

        internal Dictionary<string, object> Grants(string operation, string id)
        {
            // Only an opt-in can display an authoritative native 25-second
            // local risk confirmation; never give routine settings or revoke
            // operations this extended deadline.
            return Run(new { operation = operation, id = id }, true, false, operation == "enable_remembered_launch" || operation == "enable_trusted_sidekick");
        }

        internal Dictionary<string, object> GrantsForMode(string operation, string id, bool full)
        {
            return Run(new { operation = operation, id = id }, true, false,
                operation == "enable_remembered_launch" || operation == "enable_trusted_sidekick",
                full ? AppPaths.GetFullAccessDataDir() : AppPaths.GetUserDataDir());
        }
        internal Dictionary<string, object> Tabs(bool full, string action, string sites, string browser, bool enabled = false, bool fullEnabled = false, bool confirmed = false, string method = "local")
        {
            return Run(new { full, action, sites, browser, locale = I18n.CurrentLocale, enabled = enabled, full_access_enabled = fullEnabled, confirm_full = confirmed, confirmation_method = method }, false, true);
        }

        private Dictionary<string, object> Run(object selection, bool grants = false, bool tabs = false, bool launchConsent = false, string grantFolder = null)
        {
            var script = Path.Combine(root, "desktop", "approval_settings.py");
            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(root, ".venv", "Scripts", "python.exe"),
                Arguments = "-I -B -X utf8 \"" + script + "\" " + (tabs ? "tabs" : grants ? "grants" : selection == null ? "read" : "write"),
                WorkingDirectory = root,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
            };
            if (grants && grantFolder != null) start.EnvironmentVariables["GEMINI_MCP_STATE_DIR"] = grantFolder;
            var serializer = new JavaScriptSerializer { MaxJsonLength = 4194304, RecursionLimit = 8 };
            using (var process = Process.Start(start))
            {
                if (process == null)
                    throw new InvalidDataException();
                var output = process.StandardOutput.ReadToEndAsync();
                process.BeginErrorReadLine();
                using (var input = process.StandardInput)
                {
                    if (selection != null)
                    {
                        var payload = Encoding.UTF8.GetBytes(serializer.Serialize(selection));
                        input.BaseStream.Write(payload, 0, payload.Length);
                    }
                }
                if (!process.WaitForExit(launchConsent ? 35000 : tabs ? 25000 : 5000))
                {
                    try { process.Kill(); }
                    catch (InvalidOperationException) { }
                    throw new InvalidDataException();
                }
                if (process.ExitCode != 0)
                    throw new InvalidDataException();
                return serializer.Deserialize<Dictionary<string, object>>(output.GetAwaiter().GetResult());
            }
        }

        internal static bool IsSettingsError(Exception error)
        {
            return error is IOException || error is InvalidDataException || error is Win32Exception ||
                error is UnauthorizedAccessException || error is SecurityException ||
                error is InvalidOperationException || error is ArgumentException;
        }
    }
}
