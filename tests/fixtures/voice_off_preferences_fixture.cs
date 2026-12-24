using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Collections.Generic;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    public static class VoiceOffPreferencesFixture
    {
        public static string Run()
        {
            string state = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            if (String.IsNullOrEmpty(state) || Directory.Exists(state))
                throw new InvalidOperationException("Requires a fresh synthetic state directory");
            const string key = "synthetic-fixture-key";
            var voice = new VoiceSettings {
                Configured = true, Route = 2, CloudKey = key,
                HotkeyVk = 0x77, HotkeyModifiers = 0, VoiceStopEnabled = false, LanguageMode = "ja-JP"
            };
            string reason;
            voice.AudioConsent = VoiceRoutePlan.CurrentCandidate(voice, out reason).Fingerprint;
            voice.Save();
            VoiceSettings off;
            if (!VoiceSettings.TrySaveOff(voice, true, false, "ja-JP", out off))
                throw new Exception("Off persistence failed");
            off = VoiceSettings.Read();
            if (off.Configured || off.Route != 0 || off.Valid() || off.CloudKey != "" || off.AudioConsent != "" ||
                off.VoiceStopEnabled || off.LanguageMode != "ja-JP" || !off.HotkeyEnabled ||
                off.HotkeyVk != 0x77 || off.HotkeyLabel != "F8" ||
                VoiceRoutePlan.Resolve(off, out reason) != null)
                throw new Exception("Off restart lost preferences or retained a route");
            string path = Path.Combine(AppPaths.GetUserDataDir(), "voice-settings.dpapi");
            var serialized = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(Encoding.UTF8.GetString(
                ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser)));
            foreach (string field in new [] { "AudioConsent", "CloudKey", "CloudEndpoint", "CloudModel", "LocalModel", "Route" })
                if (serialized.ContainsKey(field)) throw new Exception("Unexpected Off field: " + field);
            off.Configured = true;
            off.Route = 2;
            if (off.Valid()) throw new Exception("Cloud re-enable reused a key");
            off.CloudKey = key;
            off.Save();
            if (VoiceRoutePlan.Resolve(VoiceSettings.Read(), out reason) != null)
                throw new Exception("Cloud re-enable reused consent");

            var invalid = new VoiceSettings { HotkeyModifiers = 3, HotkeyVk = 0x7A };
            if (!VoiceSettings.TrySaveOff(invalid, true, false, "ja-JP", out off) ||
                VoiceSettings.Read().HotkeyEnabled || VoiceSettings.Read().HotkeyVk != 0x20)
                throw new Exception("Off preferences admitted a reserved hotkey");

            voice.Save();
            using (var locked = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.None))
                if (VoiceSettings.TrySaveOff(voice, true, false, "ja-JP", out off))
                    throw new Exception("Locked old settings should report persistence failure");
            if (!VoiceSettings.RuntimeBlocked || off.Configured || VoiceSettings.Read().Configured)
                throw new Exception("Failed Off save did not mask old consent");
            // Simulate a fresh process independently of the process-only latch.
            typeof(VoiceSettings).GetMethod("ResumeRuntime", System.Reflection.BindingFlags.NonPublic |
                System.Reflection.BindingFlags.Static).Invoke(null, null);
            if (VoiceRoutePlan.Resolve(VoiceSettings.Read(), out reason) != null)
                throw new Exception("Old consent resurrected after restart");
            if (!VoiceSettings.TrySaveOff(voice, true, false, "ja-JP", out off) ||
                VoiceSettings.Read().LanguageMode != "ja-JP" || VoiceSettings.Read().Configured)
                throw new Exception("Off retry did not update preferences");
            return "PASS: Off restart, re-enable, binding normalization, and locked-file revocation";
        }
    }
}
