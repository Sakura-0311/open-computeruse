"""Verify the exact public MCP Registry version with an unauthenticated GET."""
import argparse
import json
from pathlib import Path
import time
from urllib.parse import quote
from urllib.request import urlopen

BASE = "https://registry.modelcontextprotocol.io/v0.1/servers"


def package_identity(server):
    entries = server["packages"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("Missing packages")
    result = [(p["registryType"], p["identifier"], p["version"]) for p in entries]
    if any(not all(isinstance(v, str) and v for v in item) for item in result):
        raise ValueError("Invalid package identity")
    if len(result) != len(set(result)):
        raise ValueError("Duplicate package entries")
    return set(result)


def expected_identity(manifest, version):
    if manifest["version"] != version or not version or version == "latest":
        raise ValueError("Manifest version does not match release tag")
    name = manifest["name"]
    if not isinstance(name, str) or not name:
        raise ValueError("Missing service name")
    packages = package_identity(manifest)
    if any(p[2] != version for p in packages):
        raise ValueError("Manifest package version does not match release tag")
    return name, version, packages


def verify_response(payload, expected):
    name, version, packages = expected
    server = payload["server"]
    if server["name"] != name or server["version"] != version:
        raise ValueError("Published service name/version differs")
    if package_identity(server) != packages:
        raise ValueError("Published package identity/version differs")
    if payload["_meta"]["io.modelcontextprotocol.registry/official"]["status"] != "active":
        raise ValueError("Published version is not active")


def verify(manifest, version, *, attempts=5):
    expected = expected_identity(manifest, version)
    name, version, _ = expected
    url = f"{BASE}/{quote(name, safe='')}/versions/{quote(version, safe='')}"
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=15) as response:
                verify_response(json.loads(response.read(1_048_577)), expected)
            return
        except (OSError, ValueError, TypeError, KeyError) as exc:
            if attempt + 1 == attempts:
                raise RuntimeError("Public Registry version could not be verified") from exc
            time.sleep(6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--manifest-only", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.manifest_only:
        expected_identity(manifest, args.version)
    else:
        verify(manifest, args.version)
