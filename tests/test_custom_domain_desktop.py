"""桌面端 CustomDomainSettings.cs 单元测试：HTTPS 校验、持久化、旧环境变量迁移、5 类报错分类与日志写入。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
DESKTOP = REPO / "desktop"
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

PROBE_CS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Text;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    public static class CustomDomainDesktopTestRunner
    {
        private static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        public static int Main(string[] args)
        {
            string tmpDir = args[0];
            I18n.SetLocale("zh-CN", false);

            // 1. HTTPS validation & normalization
            string mcpUrl, hostHeader, err;
            Assert(CustomDomainSettings.TryNormalizeUrl("https://CF.Example.COM", out mcpUrl, out hostHeader, out err), "valid domain failed: " + err);
            Assert(mcpUrl == "https://cf.example.com/mcp", "normalized url mismatch: " + mcpUrl);
            Assert(hostHeader == "cf.example.com", "hostHeader mismatch: " + hostHeader);

            Assert(CustomDomainSettings.TryNormalizeUrl("https://cf.example.com:8443/ocu/mcp", out mcpUrl, out hostHeader, out err), "valid port+prefix failed");
            Assert(mcpUrl == "https://cf.example.com:8443/ocu/mcp" && hostHeader == "cf.example.com:8443", "port+prefix mismatch");

            Assert(!CustomDomainSettings.TryNormalizeUrl("http://cf.example.com/mcp", out mcpUrl, out hostHeader, out err), "http must be rejected");
            Assert(!CustomDomainSettings.TryNormalizeUrl("https://127.0.0.1/mcp", out mcpUrl, out hostHeader, out err), "raw ip must be rejected");
            Assert(!CustomDomainSettings.TryNormalizeUrl("https://localhost/mcp", out mcpUrl, out hostHeader, out err), "localhost must be rejected");
            Assert(!CustomDomainSettings.TryNormalizeUrl("https://*.example.com/mcp", out mcpUrl, out hostHeader, out err), "wildcard must be rejected");

            // 2. Save & reload persistence
            string cfgPath = Path.Combine(tmpDir, "custom-domain.json");
            var saved = CustomDomainSettings.Save(new CustomDomainConfig { enabled = true, url = "https://fan.example.com" }, cfgPath);
            Assert(saved.enabled && saved.url == "https://fan.example.com/mcp", "save mismatch");
            var loaded = CustomDomainSettings.Read(cfgPath);
            Assert(loaded.enabled && loaded.url == "https://fan.example.com/mcp", "reload mismatch");
            Assert(CustomDomainSettings.IsCustomDomainEnabled(cfgPath), "enabled helper false");

            // 3. Legacy env var migration (does not overwrite existing config)
            string migPath = Path.Combine(tmpDir, "migrated-custom-domain.json");
            string fakeRoot = Path.Combine(tmpDir, "fake-root");
            Directory.CreateDirectory(fakeRoot);
            var migrated = CustomDomainSettings.MigrateFromLegacyEnv(
                fakeRoot,
                migPath,
                name => name == "GEMINI_MCP_PUBLIC_URL" ? "https://legacy-cf.example.com/mcp" : "",
                skipTailscaleCheck: true);
            Assert(migrated.enabled && migrated.url == "https://legacy-cf.example.com/mcp", "legacy migration failed");
            Assert(migrated.migrated_from_env && migrated.migrated_source == "GEMINI_MCP_PUBLIC_URL", "legacy migration metadata missing");

            // Saving a user change must NOT be overwritten by re-running migration
            CustomDomainSettings.Save(new CustomDomainConfig { enabled = true, url = "https://new-user.example.com" }, migPath);
            var second = CustomDomainSettings.MigrateFromLegacyEnv(
                fakeRoot,
                migPath,
                name => name == "GEMINI_MCP_PUBLIC_URL" ? "https://old-again.example.com/mcp" : "",
                skipTailscaleCheck: true);
            Assert(second.url == "https://new-user.example.com/mcp", "migration overwrote existing user config");

            // 4. All 5 failure categories + remote-disabled classification
            Assert(CustomDomainSettings.ClassifyException(new WebException("no host", WebExceptionStatus.NameResolutionFailure), false) == "dns-failed", "dns category mismatch");
            Assert(CustomDomainSettings.ClassifyException(new WebException("timed out", WebExceptionStatus.Timeout), false) == "connect-timeout", "timeout category mismatch");
            Assert(CustomDomainSettings.ClassifyException(new WebException("proxy", WebExceptionStatus.ProxyNameResolutionFailure), true) == "proxy-blocked", "proxy category mismatch");
            Assert(CustomDomainSettings.ClassifyHttpStatus(407, "", true) == "proxy-blocked", "407 proxy mismatch");
            Assert(CustomDomainSettings.ClassifyException(new WebException("tls", WebExceptionStatus.TrustFailure), false) == "tls-failed", "tls category mismatch");
            Assert(CustomDomainSettings.ClassifyException(new AuthenticationException("cert invalid"), false) == "tls-failed", "auth exc tls mismatch");
            Assert(CustomDomainSettings.ClassifyHttpStatus(526, "", false) == "tls-failed", "526 tls mismatch");
            Assert(CustomDomainSettings.ClassifyHttpStatus(530, "error 1033", false) == "backend-unresponsive", "530 backend mismatch");
            Assert(CustomDomainSettings.ClassifyException(new SocketException((int)SocketError.ConnectionRefused), false) == "backend-unresponsive", "refused backend mismatch");
            Assert(CustomDomainSettings.ClassifyHttpStatus(403, "{\"error\":\"remote_access_disabled\"}", false) == "remote-disabled", "remote disabled mismatch");

            // 5. Log file written with human-readable message
            string logPath = Path.Combine(fakeRoot, ".state", "ssh-v2", "tunnel.log");
            Assert(File.Exists(logPath), "tunnel.log not written");
            string logContent = File.ReadAllText(logPath, Encoding.UTF8);
            Assert(logContent.Contains("GEMINI_MCP_PUBLIC_URL"), "migration log missing source");

            // 6. All 9 locales have all 32 cd.* keys non-empty
            string[] locales = new[] { "zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU" };
            string[] keys = new[] {
                "cd.mode_label", "cd.mode_standard", "cd.mode_custom", "cd.mode_tailscale", "cd.mode_short",
                "cd.url_box_name", "cd.btn_save", "cd.btn_test", "cd.hint", "cd.empty_hint",
                "cd.saved_ready", "cd.migrated_notice", "cd.status_checking", "cd.status_connected",
                "cd.status_connected_ms", "cd.entry_failed", "cd.mask_checking",
                "cd.err_invalid_url", "cd.err_https_required", "cd.err_invalid_host",
                "cd.err_dns", "cd.err_timeout", "cd.err_proxy", "cd.err_tls", "cd.err_backend", "cd.err_remote_disabled",
                "cd.short_dns", "cd.short_timeout", "cd.short_proxy", "cd.short_tls", "cd.short_backend", "cd.short_remote_disabled"
            };
            foreach (var loc in locales)
            {
                I18n.SetLocale(loc, false);
                foreach (var k in keys)
                {
                    var v = I18n.T(k);
                    Assert(!String.IsNullOrEmpty(v) && v != k, "Missing key " + k + " in " + loc);
                }
            }

            Console.WriteLine(new JavaScriptSerializer().Serialize(new Dictionary<string, object> {
                { "ok", true },
                { "locales_checked", locales.Length },
                { "keys_checked", keys.Length },
                { "migrated_url", migrated.url }
            }));
            return 0;
        }
    }
}
"""


@unittest.skipUnless(os.name == "nt" and CSC.is_file(), "Requires Windows .NET Framework csc.exe")
class CustomDomainDesktopTests(unittest.TestCase):
    def test_custom_domain_settings_csharp_and_locales(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runner_cs = tpath / "Runner.cs"
            runner_cs.write_text(PROBE_CS, encoding="utf-8")
            exe_path = tpath / "CustomDomainTest.exe"
            fw = CSC.parent
            wpf = fw / "WPF"
            locale_res = [
                f"/resource:{p},OpenComputerUseDesktop.locales.{p.name}"
                for p in sorted((DESKTOP / "locales").glob("*.json"))
            ]
            cmd = [
                str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe_path}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{fw / 'System.Xaml.dll'}",
                f"/reference:{fw / 'System.Security.dll'}",
                f"/reference:{fw / 'System.Web.Extensions.dll'}",
                *locale_res,
                str(runner_cs),
                str(DESKTOP / "AppPaths.cs"),
                str(DESKTOP / "I18n.cs"),
                str(DESKTOP / "McpEndpoint.cs"),
                str(DESKTOP / "TunnelRecoverySettings.cs"),
                str(DESKTOP / "RuntimeController.cs"),
                str(DESKTOP / "ApprovalScopeSettings.cs"),
                str(DESKTOP / "CustomDomainSettings.cs"),
            ]
            comp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(comp.returncode, 0, f"Compile failed:\n{comp.stdout}\n{comp.stderr}")

            run = subprocess.run([str(exe_path), str(tpath / "state")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, f"Runner failed:\n{run.stdout}\n{run.stderr}")
            data = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertTrue(data["ok"])
            self.assertEqual(data["locales_checked"], 9)
            self.assertEqual(data["keys_checked"], 32)
            self.assertEqual(data["migrated_url"], "https://legacy-cf.example.com/mcp")


if __name__ == "__main__":
    unittest.main()
