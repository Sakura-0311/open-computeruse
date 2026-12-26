"""Bind local Antigravity profiles to separate, versioned collaboration identities."""

from __future__ import annotations

from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
from typing import Mapping

PROFILE = re.compile(r"[0-9a-f]{64}")
HTTP_HEADER = b"Bearer gcu-fal.ag1."
SCOPE = "antigravity:"


def local_credential(token: str, profile: str) -> str:
    """A child credential can neither be replayed as its parent nor relabeled."""
    if not PROFILE.fullmatch(profile):
        raise ValueError("Invalid profile fingerprint")
    message = ("ocu/antigravity/v1/" + profile).encode("ascii")
    signature = hmac.new(token.encode("ascii"), message, sha256).hexdigest()
    return f"gcu-fal.ag1.{profile}.{signature}"


def stdio_binding(env: Mapping[str, str]) -> tuple[str, str] | None:
    # Only the private stdio launcher supplies this pair. Never accept it from
    # MCP arguments or headers. Choosing another profile with a fresh secret
    # produces a new, unapproved principal, even for the same display name.
    profile = env.get("OCU_AG_PROFILE", "")
    secret = env.get("OCU_AG_CREDENTIAL", "")
    if not profile and not secret:
        return None
    if not PROFILE.fullmatch(profile) or not PROFILE.fullmatch(secret):
        raise ValueError("Incomplete Antigravity stdio binding")
    digest = sha256(f"ocu/ag/stdio/v1/{profile}/{secret}".encode("ascii")).hexdigest()
    return profile, "stdio:ag1:" + digest


def profile_name(directory: Path, profile: str) -> str:
    """Read a local label only. Never expose a home directory to other agents."""
    if not PROFILE.fullmatch(profile):
        raise ValueError("Invalid profile fingerprint")
    fallback = f"Antigravity {profile[:8]}"
    folder = directory / "antigravity-profiles"
    record = folder / (profile + ".json")
    try:
        if folder.is_symlink() or folder.is_junction() or record.is_symlink() or not record.is_file():
            return fallback
        with record.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            return fallback
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict):
            name = data.get("alias") or data.get("display_name")
            if isinstance(name, str) and name.isprintable() and 0 < len(name.strip()) <= 64:
                return name.strip()
    except (OSError, ValueError, RecursionError):
        pass
    return fallback
