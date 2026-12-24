"""No-network fixtures for frozen release creation/retry and partial distribution recovery."""
from __future__ import annotations

import contextlib
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
VERSION = "3.8.0"
spec = importlib.util.spec_from_file_location("release_guard", ROOT / "scripts/verify_frozen_release.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def frozen_fixture(root):
    prefix = f"Open-Computer-Use-v{VERSION}"
    archives = {f"{prefix}-win64-{locale}.zip" for locale in guard.LOCALES}
    archives.update({f"{prefix}-win64.zip", f"{prefix}-macOS-Beta.zip"})
    names = archives | guard.python_names(VERSION)
    for name in names:
        (root / name).write_bytes(name.encode())
    sums = "".join(f"{sha256((root / name).read_bytes()).hexdigest()}  {name}\n" for name in sorted(names))
    for manifest in ("SHA256SUMS", "SHA256SUMS.txt"):
        (root / manifest).write_bytes(sums.encode())
    for name in archives:
        (root / (name + ".sha256")).write_bytes(f"{sha256((root / name).read_bytes()).hexdigest()}  {name}\n".encode())
    return guard.release_digests(VERSION, root)


class FrozenReleaseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "frozen"
        self.root.mkdir()
        self.expected = frozen_fixture(self.root)
        self.marker = f"<!-- OCU-FROZEN-RUN:123:{self.expected['SHA256SUMS.txt']} -->"

    def response(self, names=None, draft=True, body=None):
        return {"tag_name": "v" + VERSION, "draft": draft,
                "body": self.marker if body is None else body,
                "assets": [{"name": k, "state": "uploaded", "digest": "sha256:" + self.expected[k]}
                           for k in (self.expected if names is None else names)]}

    def test_complete_contract_and_sidecars(self):
        self.assertEqual(len(self.expected), 26)
        (self.root / "SHA256SUMS").write_bytes(b"invalid")
        with self.assertRaises(RuntimeError):
            guard.release_digests(VERSION, self.root)

    def test_draft_and_public_recovery_from_original_only(self):
        kept = sorted(self.expected)[:9]
        missing = sorted(set(self.expected) - set(kept))
        for draft in (True, False):
            self.assertEqual(guard.github_missing(VERSION, self.root, self.response(kept, draft), source_run_id="123"), missing)
        self.assertEqual(guard.github_missing(VERSION, self.root, self.response([]), source_run_id="123"), sorted(self.expected))
        with self.assertRaises(RuntimeError):
            guard.github_missing(VERSION, self.root, self.response(kept), source_run_id="456")
        with self.assertRaises(RuntimeError):
            guard.github_missing(VERSION, self.root, self.response(kept, body=""), source_run_id="123")
        # A legacy partially-public release can be verified with manually obtained frozen originals.
        self.assertEqual(guard.github_missing(VERSION, self.root, self.response(kept, False, "")), missing)
        # An unrelated or manually prepared draft must never be automatically published.
        with self.assertRaises(RuntimeError):
            guard.github_missing(VERSION, self.root, self.response(body=""), source_run_id="123")
        self.assertEqual(guard.github_missing(VERSION, self.root, self.response(draft=False, body=""), source_run_id="456", require_published=True), [])

    def test_mismatch_extra_unverified_or_duplicate_never_repaired(self):
        for kind in ("changed", "unknown", "extra", "duplicate", "starter", "wrong-tag"):
            data = self.response(list(self.expected)[:2])
            if kind == "changed":
                data["assets"][0]["digest"] = "sha256:" + "0" * 64
            elif kind == "unknown":
                data["assets"][0]["digest"] = None
            elif kind == "extra":
                data["assets"][0]["name"] = "extra.zip"
            elif kind == "duplicate":
                data["assets"].append(data["assets"][0])
            elif kind == "starter":
                data["assets"][0]["state"] = "starter"
            else:
                data["tag_name"] = "v0.0.0"
            with self.subTest(kind=kind), self.assertRaises(RuntimeError):
                guard.github_missing(VERSION, self.root, data, source_run_id="123")

    def test_frozen_original_not_regenerated_and_publication_verified(self):
        data = self.response([next(iter(self.expected))])
        # Corrupt a missing artifact: checking the old manifest must fail before planning any upload.
        changed = next(name for name in self.expected if name.endswith(".zip") and name != data["assets"][0]["name"])
        (self.root / changed).write_bytes(b"new build")
        with self.assertRaises(RuntimeError):
            guard.github_missing(VERSION, self.root, data, source_run_id="123")
        self.expected = frozen_fixture(self.root)
        with self.assertRaises(RuntimeError):
            guard.github_missing(VERSION, self.root, self.response(), require_published=True)

    def test_pypi_partial_only_stages_missing_frozen_distribution(self):
        names = sorted(guard.python_names(VERSION))
        partial = {"urls": [{"filename": names[0], "digests": {"sha256": self.expected[names[0]]}}]}
        stage = self.root.parent / "stage"
        with patch.object(guard, "urlopen", side_effect=lambda *a, **kw: io.BytesIO(json.dumps(partial).encode())):
            self.assertEqual(guard.pypi_status(VERSION, self.root), "partial")
            argv = ["guard", "--version", VERSION, "--dist", str(self.root), "--pypi-stage-missing", str(stage)]
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()) as out:
                guard.main()
            self.assertEqual(out.getvalue().strip(), "partial")
            self.assertEqual([p.name for p in stage.iterdir()], [names[1]])
            self.assertEqual((stage / names[1]).read_bytes(), (self.root / names[1]).read_bytes())
        partial["urls"][0]["digests"]["sha256"] = "0" * 64
        with patch.object(guard, "urlopen", side_effect=lambda *a, **kw: io.BytesIO(json.dumps(partial).encode())):
            with self.assertRaises(RuntimeError):
                guard.pypi_missing(VERSION, self.root)
        with patch.object(guard, "urlopen", side_effect=HTTPError("fixture", 404, "absent", None, None)):
            self.assertEqual(guard.pypi_status(VERSION, self.root), "absent")

    def test_workflow_isolation_and_order(self):
        import yaml
        wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        jobs = wf["jobs"]
        freeze = jobs["freeze-release-assets"]
        self.assertEqual(freeze["if"], "github.ref_type == 'tag'")
        self.assertEqual(freeze["steps"][-1]["with"]["name"], "release-frozen")
        self.assertIs(freeze["steps"][-1]["with"]["overwrite"], False)
        release = jobs["publish-github-release"]
        self.assertIn("freeze-release-assets", release["needs"])
        self.assertEqual(release["if"], "github.ref_type == 'tag'")
        draft = next(s for s in release["steps"] if "Create draft" in s["name"])
        self.assertIn("--draft --title", draft["run"])
        self.assertNotIn("release upload", draft["run"])
        publish = release["steps"][-1]["run"]
        active = "\n".join(line for line in publish.splitlines() if not line.lstrip().startswith("#"))
        self.assertNotIn("--clobber", active)
        self.assertLess(active.index("--allow-partial"), active.index("gh release upload"))
        self.assertLess(active.index("verified-release.json"), active.index("-F draft=false"))
        self.assertGreater(active.index("--require-published"), active.index("-F draft=false"))
        self.assertEqual(jobs["publish-pypi"]["environment"], "pypi")
        self.assertEqual(jobs["publish-mcp-registry"]["needs"], ["publish-github-release", "publish-pypi"])


if __name__ == "__main__":
    unittest.main()
