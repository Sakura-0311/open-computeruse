"""Release guard. Read-only verification; optional staging copies only validated missing files.
No upload or publication; use PyPI HTTP only inside the approved release workflow.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from urllib.error import HTTPError
from urllib.request import urlopen

LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
DIGEST = re.compile(r"[a-f0-9]{64}")


def missing_named_digests(expected: dict[str, str], observed: dict[str, str]) -> list[str]:
    missing = sorted(expected.keys() - observed.keys())
    extra = sorted(observed.keys() - expected.keys())
    changed = sorted(k for k in expected.keys() & observed.keys() if expected[k] != observed[k])
    if extra or changed:
        raise RuntimeError(f"Existing release version is immutable: missing={missing}, extra={extra}, changed={changed}")
    return missing


def check_named_digests(expected: dict[str, str], observed: dict[str, str]) -> None:
    missing = missing_named_digests(expected, observed)
    if missing:
        raise RuntimeError(f"Existing release version is incomplete: missing={missing}")


def digest_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
        raise RuntimeError(f"Unsafe local artifact: {path.name}")
    checksum = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def local_digests(directory: Path, patterns: tuple[str, ...]) -> dict[str, str]:
    return {p.name: digest_file(p) for glob in patterns for p in directory.glob(glob) if p.is_file()}


def python_names(version: str) -> set[str]:
    return {f"open_computeruse-{version}-py3-none-any.whl", f"open_computeruse-{version}.tar.gz"}


def release_digests(version: str, directory: Path) -> dict[str, str]:
    prefix = f"Open-Computer-Use-v{version}"
    archives = {f"{prefix}-win64-{locale}.zip" for locale in LOCALES}
    archives.update({f"{prefix}-win64.zip", f"{prefix}-macOS-Beta.zip"})
    binary_names = archives | python_names(version)
    expected_names = binary_names | {name + ".sha256" for name in archives} | {"SHA256SUMS.txt", "SHA256SUMS"}
    entries = {p.name for p in directory.iterdir()}
    if entries != expected_names:
        raise RuntimeError(f"Frozen asset contract mismatch: missing={sorted(expected_names-entries)}, extra={sorted(entries-expected_names)}")
    expected = {name: digest_file(directory / name) for name in sorted(expected_names)}
    sums = "".join(f"{expected[name]}  {name}\n" for name in sorted(binary_names)).encode("ascii")
    for name in ("SHA256SUMS", "SHA256SUMS.txt"):
        if (directory / name).read_bytes() != sums:
            raise RuntimeError(f"Invalid frozen manifest: {name}")
    for name in archives:
        if (directory / (name + ".sha256")).read_bytes() != f"{expected[name]}  {name}\n".encode("ascii"):
            raise RuntimeError(f"Invalid frozen sidecar: {name}")
    return expected


def github_missing(version: str, directory: Path, data: dict, *, source_run_id: str | None = None,
                   require_published: bool = False) -> list[str]:
    expected = release_digests(version, directory)
    if data.get("tag_name") != f"v{version}" or type(data.get("draft")) is not bool:
        raise RuntimeError("GitHub release identity mismatch")
    if require_published and data["draft"]:
        raise RuntimeError("GitHub release is still draft")
    observed = {}
    for asset in data["assets"]:
        name, digest = asset["name"], asset.get("digest", "")
        if name in observed or asset.get("state") != "uploaded" or not isinstance(digest, str) or not digest.startswith("sha256:") or not DIGEST.fullmatch(digest[7:]):
            raise RuntimeError(f"Unverified or duplicate GitHub asset: {name}")
        observed[name] = digest[7:]
    missing = missing_named_digests(expected, observed)
    if (missing or data["draft"]) and source_run_id is not None:
        marker = f"<!-- OCU-FROZEN-RUN:{source_run_id}:{expected['SHA256SUMS.txt']} -->"
        if marker not in (data.get("body") or ""):
            raise RuntimeError("Partial publication is not bound to this frozen Actions run; recover the original artifact manually, do not rebuild")
    return missing


def pypi_missing(version: str, directory: Path) -> list[str]:
    expected = local_digests(directory, ("*.whl", "*.tar.gz"))
    if set(expected) != python_names(version):
        raise RuntimeError("Expected exactly the two versioned Python distributions")
    try:
        with urlopen(f"https://pypi.org/pypi/open-computeruse/{version}/json", timeout=30) as response:
            data = json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            return sorted(expected)
        raise
    observed = {}
    for item in data["urls"]:
        name, digest = item["filename"], item["digests"]["sha256"]
        if name in observed or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise RuntimeError("Duplicate or unverified PyPI distributions")
        observed[name] = digest
    return missing_named_digests(expected, observed)


def pypi_status(version: str, directory: Path) -> str:
    missing = pypi_missing(version, directory)
    return "identical" if not missing else "absent" if len(missing) == 2 else "partial"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--github-release", type=Path, help="Existing release response from gh api")
    parser.add_argument("--allow-partial", action="store_true", help="Print missing GitHub assets; if run provenance is omitted, operator must independently supply original frozen bytes")
    parser.add_argument("--source-run-id", help="Require frozen run and manifest provenance for draft or incomplete GitHub release")
    parser.add_argument("--require-published", action="store_true")
    parser.add_argument("--validate-local-release", action="store_true")
    parser.add_argument("--pypi-stage-missing", type=Path, help="Copy only missing versioned Python distributions to an empty upload directory")
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error("Invalid version")
    if args.source_run_id is not None and not re.fullmatch(r"[0-9]+", args.source_run_id):
        parser.error("Invalid Actions run ID")
    if args.github_release:
        data = json.loads(args.github_release.read_text(encoding="utf-8"))
        missing = github_missing(args.version, args.dist, data, source_run_id=args.source_run_id,
                                 require_published=args.require_published)
        if args.allow_partial:
            print(json.dumps(missing))
        elif missing:
            raise RuntimeError(f"Existing release version is incomplete: missing={missing}")
    elif args.validate_local_release:
        release_digests(args.version, args.dist)
    elif args.pypi_stage_missing:
        missing = pypi_missing(args.version, args.dist)
        args.pypi_stage_missing.mkdir(parents=True, exist_ok=False)
        for name in missing:
            shutil.copyfile(args.dist / name, args.pypi_stage_missing / name)
        print("identical" if not missing else "absent" if len(missing) == 2 else "partial")
    else:
        print(pypi_status(args.version, args.dist))


if __name__ == "__main__":
    main()
