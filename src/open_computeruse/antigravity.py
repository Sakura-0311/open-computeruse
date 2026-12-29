"""Bind local Antigravity profiles to separate, versioned collaboration identities."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping

from . import instance_identity
from .instance_identity import AG_HTTP_HEADER as HTTP_HEADER, AG_SCOPE as SCOPE, PROFILE


def local_credential(token: str, profile: str) -> str:
    """A child credential can neither be replayed as its parent nor relabeled."""
    return instance_identity.local_credential(token, "antigravity", profile)


def stdio_binding(env: Mapping[str, str]) -> tuple[str, str] | None:
    # Only the private stdio launcher supplies this pair. Never accept it from
    # MCP arguments or headers. Choosing another profile with a fresh secret
    # produces a new, unapproved principal, even for the same display name.
    binding = instance_identity.stdio_binding(env)
    if binding is None:
        return None
    return binding.profile, binding.key


def profile_name(directory: Path, profile: str) -> str:
    """Read a local label only. Never expose a home directory to other agents."""
    return instance_identity.profile_name(directory, "antigravity", profile)
