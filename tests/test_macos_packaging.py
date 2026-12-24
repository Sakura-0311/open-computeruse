"""macOS universal-launcher source and mocked tool acceptance.

The mocked runs exercise packaging control flow only. Real Mach-O architecture,
code-signing and runtime evidence must come from the macOS CI build or a Mac.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
import yaml

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "macos/build_app.sh"
VERIFY = ROOT / "macos/verify_universal.sh"
ARCHIVE = "Open-Computer-Use-v3.8.0-macOS-Beta.zip"
ENTRY = "Open-Computer-Use-v3.8.0-macOS-Beta/Open Computer Use.app/Contents/MacOS/GeminiMCPApp"


def bash_path():
    if os.name == "nt":
        p = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/bin/bash.exe"
        return str(p) if p.is_file() else None
    return shutil.which("bash")


def run_bash(script, *args, env=None):
    return subprocess.run([bash_path(), "--noprofile", "--norc", script.as_posix(), *map(str, args)],
                          env=env, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


class MacArchitectureContractTests(unittest.TestCase):
    def test_build_requires_two_independently_built_slices_and_archive_gate(self):
        build = BUILD.read_text(encoding="utf-8")
        verify = VERIFY.read_text(encoding="utf-8")
        self.assertIn("for ARCH in arm64 x86_64", build)
        self.assertIn('--arch "$ARCH" --scratch-path "$SCRATCH"', build)
        self.assertIn('SCRATCH="$STAGE_ROOT/swift-$ARCH"', build)
        self.assertIn('"$(lipo -archs "$SLICE")" != "$ARCH"', build)
        self.assertIn('lipo "$SLICE" -verify_arch "$ARCH"', build)
        self.assertIn('lipo -create "${SLICE_BINS[@]}"', build)
        self.assertLess(build.index('lipo -create'), build.index('codesign --force'))
        self.assertLess(build.index('codesign --force'), build.index('--app "$APP_BUNDLE"'))
        self.assertLess(build.index('ditto -c -k --keepParent'), build.index('--archive "$STAGED_ZIP"'))
        self.assertLess(build.index('--archive "$STAGED_ZIP"'), build.index('mv -f "$STAGED_ZIP" "$ZIP_PATH"'))
        self.assertIn('lipo "$binary" -verify_arch arm64 x86_64', verify)
        self.assertIn('"arm64 x86_64"|"x86_64 arm64"', verify)
        self.assertIn('codesign --verify --deep --strict --all-architectures', verify)
        self.assertIn('unzip -p "$ARCHIVE" "$ENTRY"', verify)
        self.assertIn('grep -Fxc -- "$ENTRY"', verify)
        self.assertIn('no universal macOS archive will be produced', build)

    def test_both_workflows_gate_the_actual_archive(self):
        for name, job in (("macos-ci.yml", "macos-verify"), ("release.yml", "build-macos")):
            with self.subTest(name=name):
                data = yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))
                steps = data["jobs"][job]["steps"]
                builds = [i for i, step in enumerate(steps) if "macos/build_app.sh" in step.get("run", "")]
                gates = [i for i, step in enumerate(steps) if "macos/verify_universal.sh --archive" in step.get("run", "")]
                self.assertEqual(len(builds), 1)
                self.assertEqual(len(gates), 1)
                self.assertLess(builds[0], gates[0])
                self.assertIn("macOS-Beta.zip", steps[gates[0]]["run"])
                self.assertTrue(any("tests/test_macos_packaging.py" in step.get("run", "") for step in steps))
                uploads = [i for i, step in enumerate(steps) if "actions/upload-artifact" in step.get("uses", "")]
                for i in uploads: self.assertLess(gates[0], i)

    def test_docs_distinguish_launch_architecture_and_runtime_acceptance(self):
        for name in ("README.md", "README.zh-CN.md", "macos/build_app.sh"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("arm64", text)
            self.assertIn("x86_64", text)
            self.assertIn("macOS 13.0", text)
            self.assertIn("uv", text)
        self.assertIn("not physical-Mac testing", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("实体 Mac 真机验收", (ROOT / "README.zh-CN.md").read_text(encoding="utf-8"))
        self.assertIn(".macOS(.v13)", (ROOT / "macos/GeminiMCPApp/Package.swift").read_text(encoding="utf-8"))


@unittest.skipUnless(bash_path(), "Bash is required for mocked shell packaging")
class MockedMacBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ocu-mac-arch-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"; self.bin.mkdir()
        self.work = self.root / "tmp"; self.work.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
                        TMPDIR=self.work.as_posix(), OCU_TEST_PYTHON=Path(sys.executable).as_posix())
        self.tool("lipo", r'''#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  -archs) cat "$2";;
  -verify_arch) exit 2;; # Apple lipo consumes all trailing arguments as architectures.
  -create)
    [[ "$4" == -output ]]
    if [[ "${MOCK_THIN_MERGE:-0}" == 1 ]]; then printf arm64 > "$5"
    else printf '%s %s' "$(cat "$2")" "$(cat "$3")" > "$5"; fi;;
  *)
    [[ $# -ge 3 && "$2" == -verify_arch ]] || exit 2
    binary="$1"
    have=" $(cat "$binary") "
    shift 2
    for arch in "$@"; do [[ "$have" == *" $arch "* ]] || exit 1; done;;
esac
''')
        self.tool("swift", r'''#!/usr/bin/env bash
set -euo pipefail
arch= scratch= show=0
while [[ $# -gt 0 ]]; do
  case "$1" in --arch) arch="$2";shift 2;; --scratch-path) scratch="$2";shift 2;; --show-bin-path) show=1;shift;; *) shift;;esac
done
[[ -n "$arch" && -n "$scratch" ]]
if [[ "$show" == 1 ]]; then echo "$scratch/bin"; exit 0; fi
[[ "${MOCK_FAIL_ARCH:-}" != "$arch" ]] || exit 71
mkdir -p "$scratch/bin"
if [[ "${MOCK_WRONG_ARCH:-}" == "$arch" ]]; then printf arm64 > "$scratch/bin/GeminiMCPApp"
else printf '%s' "$arch" > "$scratch/bin/GeminiMCPApp"; fi
''')
        self.tool("codesign", '#!/usr/bin/env bash\nexit 0\n')
        # These tests simulate Mac packaging on Windows too, where Git Bash
        # need not ship Info-ZIP. Real macOS CI still uses the system unzip.
        self.tool("unzip", r'''#!/usr/bin/env bash
set -euo pipefail
"$OCU_TEST_PYTHON" - "$@" <<'PY'
import sys, zipfile
from pathlib import Path
args = sys.argv[1:]
try:
    mode, path = args[:2]
    with zipfile.ZipFile(Path(path)) as z:
        if mode == "-tq" and len(args) == 2:
            sys.exit(1 if z.testzip() is not None else 0)
        if mode == "-Z1" and len(args) == 2:
            print("\n".join(z.namelist()))
        elif mode == "-p" and len(args) == 3:
            matches = [entry for entry in z.infolist() if entry.filename == args[2]]
            if len(matches) != 1:
                sys.exit(1)
            sys.stdout.buffer.write(z.read(matches[0]))
        else:
            sys.exit(2)
except (ValueError, OSError, zipfile.BadZipFile, KeyError):
    sys.exit(1)
PY
''')
        self.tool("ditto", r'''#!/usr/bin/env bash
set -euo pipefail
[[ "$1 $2 $3" == "-c -k --keepParent" ]]
"$OCU_TEST_PYTHON" - "$4" "$5" <<'PY'
import sys, zipfile
from pathlib import Path
pkg, out = Path(sys.argv[1]), Path(sys.argv[2])
with zipfile.ZipFile(out, 'w') as z:
    for p in sorted(pkg.rglob('*')):
        if p.is_file(): z.write(p, p.relative_to(pkg.parent).as_posix())
PY
''')

    def tool(self, name, source):
        path = self.bin / name
        path.write_text(source, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def test_lipo_mock_rejects_architecture_flags_before_input(self):
        binary = self.root / "universal launcher"
        binary.write_text("arm64 x86_64", encoding="utf-8")
        self.assertNotEqual(run_bash(self.bin / "lipo", "-verify_arch", "arm64", binary.as_posix(), env=self.env).returncode, 0)
        self.assertEqual(run_bash(self.bin / "lipo", binary.as_posix(), "-verify_arch", "arm64", "x86_64", env=self.env).returncode, 0)
        self.assertNotEqual(run_bash(self.bin / "lipo", binary.as_posix(), "-verify_arch", "i386", env=self.env).returncode, 0)

    def test_fake_valid_build_and_missing_wrong_or_thin_slice_fail_closed(self):
        # These fake compiler/lipo/codesign commands never build or run real Mac code.
        for case, extra, expected in (
            ("universal", {}, True),
            ("sdk-fail", {"MOCK_FAIL_ARCH": "x86_64"}, False),
            ("wrong-arch", {"MOCK_WRONG_ARCH": "x86_64"}, False),
            ("thin-merge", {"MOCK_THIN_MERGE": "1"}, False),
        ):
            with self.subTest(case=case):
                dest = self.root / case
                result = run_bash(BUILD, "--version", "3.8.0", "--output-dir", dest.as_posix(), env=dict(self.env, **extra))
                archive = dest / ARCHIVE
                if expected:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertTrue(archive.is_file())
                    with zipfile.ZipFile(archive) as z:
                        self.assertEqual(z.read(ENTRY), b"arm64 x86_64")
                        self.assertIn(b"universal Mach-O", z.read("Open-Computer-Use-v3.8.0-macOS-Beta/README-macOS.md"))
                else:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertFalse(archive.exists())

    def test_archive_gate_rejects_thin_extra_missing_and_duplicate_launcher(self):
        for name, entries, ok in (
            ("valid", [(ENTRY, "arm64 x86_64")], True),
            ("reverse", [(ENTRY, "x86_64 arm64")], True),
            ("thin", [(ENTRY, "arm64")], False),
            ("extra", [(ENTRY, "arm64 x86_64 i386")], False),
            ("missing", [("unexpected", "arm64 x86_64")], False),
            ("duplicate", [(ENTRY, "arm64 x86_64"), (ENTRY, "arm64")], False),
        ):
            with self.subTest(name=name):
                archive = self.root / (name + ".zip")
                with warnings.catch_warnings(), zipfile.ZipFile(archive, "w") as zip_:
                    warnings.simplefilter("ignore", UserWarning)
                    for path, payload in entries: zip_.writestr(path, payload)
                result = run_bash(VERIFY, "--archive", archive.as_posix(), "3.8.0", env=self.env)
                self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
