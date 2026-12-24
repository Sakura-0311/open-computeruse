"""Request-local commit capability; never derives a fresh remote epoch."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar

# Only authenticated server handlers install a capability. asyncio.to_thread
# propagates it to workers; unrelated local maintenance/stdio are unaffected.
commit_capability = ContextVar("remote_commit_capability", default=None)

def remote_commit_guard():
    capability = commit_capability.get()
    return capability[0]() if capability is not None else nullcontext()

def verify_remote_mutation():
    capability = commit_capability.get()
    if capability is not None:
        capability[1]()


@contextmanager
def committed_bookkeeping():
    """Internal reconciliation only, after a known external dispatch."""
    token = commit_capability.set(None)
    try:
        yield
    finally:
        commit_capability.reset(token)
