"""Synthetic ACP discovery: no real vendor program, profile or credentials."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import json
import shutil

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


@unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# discovery fixtures")
class AcpDiscoveryTests(unittest.TestCase):
    def test_fixed_paths_package_boundaries_and_candidate_ambiguity(self):
        with tempfile.TemporaryDirectory(prefix="ocu-discovery-") as tmp:
            root = Path(tmp)
            harness = root / "fixture.exe"
            cmd = [str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                   "/reference:System.Web.Extensions.dll", f"/out:{harness}",
                   str(ROOT / "desktop/AcpDiscovery.cs"), str(ROOT / "desktop/AcpAgentClient.cs"),
                   str(ROOT / "tests/fixtures/acp_discovery_fixture.cs")]
            built = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)

            def file(path, data=b"MZ" + b"\0" * 126):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                return path

            def find(kind, *dirs, **env):
                env = {"PATH": ";".join(map(str, dirs)), **env}
                argv = [str(harness), kind]
                for k, v in env.items():
                    argv.extend((k, str(v)))
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=12)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                return [line.split("|") for line in proc.stdout.splitlines()]

            a, b = root / "a", root / "b"
            names = {"gemini":"gemini", "antigravity":"agy", "qoder":"qoder", "opencode":"opencode",
                     "copilot":"copilot", "qwen":"qwen", "kimi":"kimi", "claude":"claude-agent-acp",
                     "cline":"cline", "cursor":"cursor-agent", "grok":"grok"}
            for kind, name in names.items():
                native = file(a / (name + ".exe"))
                file(b / (name + ".cmd"), b"not executed")
                rows = find(kind, a, a, b, ".", "relative", r"\\invalid\share")
                self.assertEqual(len(rows), 1, (kind, rows))
                self.assertEqual(rows[0][:4], [kind, str(native), "", "path"])
                self.assertEqual(rows[0][4:], ["", "", "eligible"])
            self.assertEqual(find("custom", a), [])
            self.assertEqual(find("unknown", a), [])
            all_rows = find("all", a, a, b)
            self.assertEqual({row[0] for row in all_rows}, set(names))
            # Cancellation before and during a scan must never return partial data.
            self.assertEqual(find("cancel", a), [["cancelled"]])
            self.assertEqual(find("cancel-during", a), [["cancelled"]])
            many = [file(root / ("many-" + str(i)) / "gemini.exe").parent for i in range(20)]
            self.assertEqual(len(find("gemini", *many)), 16)
            self.assertEqual(len([row for row in find("all", *many) if row[0]=="gemini"]), 16)
            # A large synthetic file remains only a candidate: no full hash is
            # read at discovery or included in the result (pins happen later).
            big = file(root / "large" / "gemini.exe")
            with big.open("r+b") as stream:
                stream.truncate(128 * 1024 * 1024)
            self.assertEqual(find("gemini", big.parent)[0][4:], ["", "", "eligible"])
            second = file(b / "gemini.exe")
            rows = find("gemini", a, b, a)
            self.assertEqual([r[1] for r in rows], [str(a / "gemini.exe"), str(second)])

            prefix, nodes = root / "npm", root / "node"
            node = file(nodes / "node.exe")
            pkg = prefix / "node_modules" / "@google" / "gemini-cli"
            app = file(pkg / "bundle" / "gemini.js", b"// synthetic, never executed")
            outside = file(root / "escape.js", b"// outside")
            manifest = pkg / "package.json"
            def package(bin, name="@google/gemini-cli"):
                manifest.write_text(json.dumps({"name":name, "bin":bin}), encoding="utf-8")
            package({"gemini":"./bundle/gemini.js"})
            row, = find("gemini", prefix, nodes, prefix, nodes)
            self.assertEqual(row[:4], ["gemini", str(app), str(node), "node-package"])
            self.assertEqual(row[4:], ["", "", "eligible"])
            other = file(root / "node2" / "node.exe")
            self.assertEqual(len(find("gemini", prefix, nodes, other.parent)), 2)
            for invalid in ("../../../../escape.js", str(outside), "/bundle/gemini.js",
                            r"C:bundle\gemini.js", r"bundle\..\bundle\gemini.js",
                            "bundle/gemini.cmd", "bundle/unknown.js", "bundle/gemini.js:stream"):
                package({"gemini":invalid})
                self.assertEqual(find("gemini", prefix, nodes), [], invalid)
            package({"gemini":"bundle/gemini.js"}, "unrelated")
            self.assertEqual(find("gemini", prefix, nodes), [])
            manifest.write_text('{"name":"@google/gemini-cli","bin":{"gemini":"bundle/gemini.js","gemini":"bundle/gemini.js"}}')
            self.assertEqual(find("gemini", prefix, nodes), [])
            package({"gemini":"bundle/gemini.js"})
            junction = root / "alias"
            create = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",
                "New-Item -ItemType Junction -Path $env:OCU_TEST_LINK -Target $env:OCU_TEST_TARGET | Out-Null"],
                env={**os.environ,"OCU_TEST_LINK":str(junction),"OCU_TEST_TARGET":str(prefix)},
                capture_output=True, text=True, timeout=12)
            self.assertEqual(create.returncode,0,create.stderr)
            try:
                self.assertEqual(find("gemini", junction, nodes), [])
            finally:
                os.rmdir(junction)
            runtime = root / "local" / "qwen-code" / "qwen-code"
            js = file(runtime / "lib" / "cli-entry.js", b"// not executed")
            n = file(runtime / "node" / "node.exe")
            found, = find("qwen", LOCALAPPDATA=root/"local")
            self.assertEqual(found[:4], ["qwen",str(js),str(n),"known-install"])

            # Native opencode npm package uses a fixed layout. No Node is
            # required and no shim/manifest-declared alternate target runs.
            opkg = prefix / "node_modules" / "opencode-ai"
            op = file(opkg / "bin" / "opencode.exe")
            opmanifest = opkg / "package.json"
            def opackage(bin="./bin/opencode.exe", name="opencode-ai"):
                opmanifest.write_text(json.dumps({"name":name,"bin":{"opencode":bin}}),encoding="utf-8")
            opackage()
            row, = find("opencode", prefix)
            self.assertEqual(row, ["opencode",str(op),"","known-install","","","eligible"])
            for invalid in ("bin/../bin/opencode.exe", "../../escape.exe", str(op), "bin/opencode.cmd", "bin/other.exe"):
                opackage(invalid)
                self.assertEqual(find("opencode", prefix), [], invalid)
            opackage(name="unrelated")
            self.assertEqual(find("opencode", prefix), [])
            opackage()
            # A compiler output named bun.exe has OriginalFilename=bun.exe.
            # Its bytes are never run, only copied into the package layout.
            code=root/"bun-fixture.cs"
            code.write_text("public class NeverRun { public static void Main() {} }",encoding="utf-8")
            bun=root/"bun.exe"
            built=subprocess.run([str(CSC),"/nologo","/target:exe",f"/out:{bun}",str(code)],capture_output=True,text=True,timeout=30)
            self.assertEqual(built.returncode,0,built.stdout+built.stderr)
            shutil.copyfile(bun, op)
            row, = find("opencode", prefix)
            self.assertEqual(row, ["opencode",str(op),"","known-install","","","blocked"])
            probe=subprocess.run([str(harness),"pin-synthetic",str(op)],capture_output=True,text=True,timeout=12)
            self.assertEqual(probe.returncode,0,probe.stderr)
            self.assertEqual(probe.stdout.strip(),"rejected")
            # Outside the exact package the interpreter name cannot be used.
            renamed=file(root/"renamed"/"opencode.exe",bun.read_bytes())
            self.assertEqual(find("opencode", renamed.parent), [])
