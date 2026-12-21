"""Remember ordinary foreground clicks for one planner and one verified executable."""

from hashlib import sha256
import json
import os
from pathlib import Path
import threading

from .oauth import _atomic_write_bytes, default_user_data_dir
from .state import dpapi


class BarApproval:
    _lock = threading.Lock()

    def __init__(self, generation: str, path: Path | None = None):
        self.generation = generation
        self.path = path or default_user_data_dir() / "text-bar-approvals.dpapi"
        self.identity = None

    def bind(self, application, policy, revision):
        data = (self.generation, application, policy.revision, policy.mode, policy.minutes,
                policy.permission_mode, sorted(policy.bundled_actions), revision)
        self.identity = sha256(json.dumps(data).encode()).hexdigest()

    def _load(self):
        if os.name != "nt":
            return []
        try:
            items = json.loads(dpapi(self.path.read_bytes(), protect=False))
            if isinstance(items, list) and all(isinstance(item, str) for item in items):
                return items
        except (OSError, ValueError):
            pass
        return []

    def allows(self):
        return self.identity is not None and self.identity in self._load()

    def remember(self):
        if os.name != "nt" or self.identity is None:
            raise ValueError("Cannot persist this approval")
        with self._lock:
            items = self._load()
            if self.identity not in items:
                data = json.dumps([*items[-31:], self.identity]).encode()
                _atomic_write_bytes(self.path, dpapi(data, protect=True))
