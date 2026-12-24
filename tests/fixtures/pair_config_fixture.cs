using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal static class PairConfigFixture
    {
        private static void Check(bool condition, string name)
        {
            if (!condition) throw new InvalidOperationException(name);
        }

        private static void Dsh(string state)
        {
            var serializer = new JavaScriptSerializer();
            string dir = Path.Combine(state, "dsh-bridge"), file = Path.Combine(dir, "discovery.json");
            Directory.CreateDirectory(dir);
            string gen = Guid.NewGuid().ToString("D"), token = new string('a', 64);
            var start = DateTimeOffset.UtcNow;
            int pid = Process.GetCurrentProcess().Id;
            using (var user = WindowsIdentity.GetCurrent())
            {
                var folderAcl = new DirectorySecurity();
                folderAcl.SetOwner(user.User);
                folderAcl.SetAccessRuleProtection(true, false);
                folderAcl.AddAccessRule(new FileSystemAccessRule(user.User, FileSystemRights.FullControl, AccessControlType.Allow));
                Directory.SetAccessControl(dir, folderAcl);
                File.WriteAllText(file, serializer.Serialize(new { version=1, port=30402, token=token,
                    generation=gen, pid=pid, started_at=start.ToString("o", CultureInfo.InvariantCulture) }), new UTF8Encoding(false));
                var fileAcl = new FileSecurity();
                fileAcl.SetOwner(user.User);
                fileAcl.SetAccessRuleProtection(true, false);
                fileAcl.AddAccessRule(new FileSystemAccessRule(user.User, FileSystemRights.FullControl, AccessControlType.Allow));
                File.SetAccessControl(file, fileAcl);
            }
            string identity;
            using (var sha = SHA256.Create())
                identity = BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(serializer.Serialize(new[]
                { gen, "30402", pid.ToString(CultureInfo.InvariantCulture), start.ToString("o", CultureInfo.InvariantCulture), token })))).Replace("-", "").ToLowerInvariant();

            bool rotated;
            string error;
            var verify = new DshHostClient.Status { Generation=gen, Identity=identity, Provider="fixture", Model="fixture-model", Effort="high", Plan=true };
            var prior = PlannerSettings.SaveDshLocal(PlannerSettings.ReadLocal(), verify, out rotated);
            Check(!rotated, "first connection");
            PlannerSettings.ReadLocal().SaveLocked();
            var active = PlannerSettings.ResolveEffective(out error);
            Check(active != null && active.ResolvedSource == "locked", "initial locked route");
            var voice = new VoiceSettings { Configured=true, Route=4 };
            voice.AudioConsent = VoiceRoutePlan.Candidate(voice, active, out error).Fingerprint;

            foreach (var change in new[] {
                new DshHostClient.Status { Generation=Guid.NewGuid().ToString("D"), Identity=identity, Provider="fixture", Model="fixture-model", Effort="high", Plan=true },
                new DshHostClient.Status { Generation=gen, Identity=new string('f',64), Provider="fixture", Model="fixture-model", Effort="high", Plan=true },
                new DshHostClient.Status { Generation=gen, Identity=identity, Provider="other", Model="fixture-model", Effort="high", Plan=true },
                new DshHostClient.Status { Generation=gen, Identity=identity, Provider="fixture", Model="other", Effort="high", Plan=true },
                new DshHostClient.Status { Generation=gen, Identity=identity, Provider="fixture", Model="fixture-model", Effort="medium", Plan=true },
                new DshHostClient.Status { Generation=gen, Identity=identity, Provider="fixture", Model="fixture-model", Effort="high", Plan=false }
            }) Check(!DshHostClient.CanKeepSavedRoute(prior, PlannerSettings.ReadLocal(), change), "changed binding not reused");

            var savedAgain = PlannerSettings.SaveDshLocal(prior, verify, out rotated);
            Check(!rotated && savedAgain.PlannerId==prior.PlannerId && savedAgain.DshConsentId==prior.DshConsentId, "unchanged consent and planner ID");
            var activeAgain = PlannerSettings.ResolveEffective(out error);
            Check(activeAgain != null && activeAgain.ResolvedSource=="locked", "unchanged locked route survives");
            Check(VoiceRoutePlan.Resolve(voice, out error) != null, "unchanged voice consent survives");

            verify.Effort = "medium";
            var changed = PlannerSettings.SaveDshLocal(savedAgain, verify, out rotated);
            Check(rotated && changed.DshConsentId!=prior.DshConsentId && changed.PlannerId!=prior.PlannerId, "effort change rotates");
            Check(!DshHostClient.IsAllowed(prior) && PlannerSettings.ResolveEffective(out error)==null && error=="dsh.unavailable", "old locked route stays fail closed");
            PlannerSettings.ClearLocked();
            Check(PlannerSettings.ResolveEffective(out error)!=null && VoiceRoutePlan.Resolve(voice, out error)==null, "unlock does not restore old voice consent");

            DshHostClient.Disable();
            Check(!DshHostClient.CanKeepSavedRoute(changed, PlannerSettings.ReadLocal(), verify), "no consent cannot reuse");
            var reenabled = PlannerSettings.SaveDshLocal(changed, verify, out rotated);
            Check(rotated && reenabled.DshConsentId!=changed.DshConsentId && DshHostClient.IsAllowed(reenabled), "explicit reapproval renews revoked binding");
        }

        public static int Main(string[] args)
        {
            try
            {
                if (args.Length == 1 && args[0] == "dsh")
                {
                    var state = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
                    Check(!String.IsNullOrEmpty(state) && File.Exists(Path.Combine(state,"synthetic-only")), "isolated state required");
                    try { Dsh(state); }
                    finally { Microsoft.Win32.Registry.CurrentUser.DeleteSubKeyTree(DshHostClient.ConsentRegistryPath, false); }
                    return 0;
                }
                var command = "C:\\pair fixture\\O\u00e9\\\"quoted\"\\python.exe";
                var result = new Dictionary<string, string>();
                foreach (LocalAgentKind kind in Enum.GetValues(typeof(LocalAgentKind)))
                {
                    if (LocalAgentConnector.SupportsPairSnippet(kind))
                        result.Add(kind.ToString(), LocalAgentConnector.PairSnippet(kind, command));
                    else
                    {
                        bool refused = false;
                        try { LocalAgentConnector.PairSnippet(kind, command); }
                        catch (ArgumentException) { refused = true; }
                        Check(refused, "unsupported client " + kind);
                    }
                }
                result.Add("Generic", LocalAgentConnector.GenericPairSnippet(command));
                bool genericControlRejected = false;
                try { LocalAgentConnector.GenericPairSnippet("x\nuntrusted"); }
                catch (ArgumentException) { genericControlRejected = true; }
                Check(genericControlRejected, "generic control characters refused");
                bool controlRejected = false;
                try { LocalAgentConnector.PairSnippet(LocalAgentKind.Codex, "x\nuntrusted"); }
                catch (ArgumentException) { controlRejected = true; }
                Check(controlRejected, "control characters refused");
                Console.OutputEncoding = new UTF8Encoding(false);
                Console.WriteLine(new JavaScriptSerializer().Serialize(result));
                return 0;
            }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }
    }
}
