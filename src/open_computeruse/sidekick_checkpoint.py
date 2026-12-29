"""Local write-ahead record. No executable payloads or replay dependency."""
import json
import os
import re
import time
import uuid

from .oauth import default_user_data_dir
from .state import dpapi


class Checkpoint:
    def __init__(self, key, goal, folder=None):
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError("invalid checkpoint")
        self.path = (folder or default_user_data_dir() / "sidekick-checkpoints") / (key + ".bin")
        self.data = dict(goal=goal if goal in ("open", "input", "click", "scroll") else "task",
                         sent=0, verified=0, step=0, state="new")
        if self.path.exists():
            saved = json.loads(dpapi(self.path.read_bytes(), protect=False))
            if saved["state"] not in ("verified", "new"):
                raise ValueError("previous result unknown")
            self.data = saved

    def mark(self, state, substep=0):
        d = self.data
        if state == "pending":
            d.update(step=d["sent"] + 1, substep=substep)
        elif state == "sent":
            d.update(sent=d["step"])
        elif state == "verified":
            d.update(verified=d["sent"])
        d.update(state=state, updated=int(time.time()))
        self.path.parent.mkdir(exist_ok=True, parents=True)
        tmp = self.path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            with tmp.open("xb") as out:
                out.write(dpapi(json.dumps(d).encode(), protect=True))
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)
