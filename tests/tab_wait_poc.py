"""4.0 synthetic readiness-wait experiment. Not a wire protocol or runtime API.

The native Host and extension currently permit only one exchange at a time.
Never introduce this bounded wait into their serial exchange until cancellation
and version negotiation are separately designed and tested.
"""
import time

from open_computeruse.tab_bridge import decode
from open_computeruse.tab_leases import TabError

_POLL = b'{"v":1,"type":"poll"}'
MAX_WAIT_S = 0.4
WATCHDOG_S = 0.05


def wait_poll(bridge, connection, *, epoch, expected=None, timeout=MAX_WAIT_S,
              cancelled=lambda: False, entered=lambda: None):
    """Mock caller only: wait for readiness, then dispatch an unchanged poll.

    No permission decision or operation is cached. The existing condition
    provides a wakeup on bridge RPC/bind publication. Unnotified external
    events retain a 50ms watchdog; each wake rechecks live lease and policy.
    Cancellation and final readiness/poll are serialized by the same lock in
    the harness. None means there was no operation to dispatch.
    """
    if not 0 <= timeout <= MAX_WAIT_S:
        raise ValueError("bounded synthetic wait required")
    deadline = time.monotonic() + timeout
    with bridge.changed:
        close_generation = bridge.readiness_close_generation
        entered()
        first_check = True
        while True:
            if cancelled():
                raise TabError("operation_cancelled")
            if close_generation != bridge.readiness_close_generation:
                raise TabError("browser_disconnected")
            if epoch != bridge.epoch:
                raise TabError("tab_lease_revoked")
            bridge.require_enabled(expected.origin if expected is not None else None)
            if bridge.leases.stopped:
                raise TabError("emergency_stop")
            if expected is not None:
                # Do not let another connection, new generation, expired,
                # replaced or disconnected lease consume a queued operation.
                live = bridge.leases.current(connection)
                if live != expected or live.document is None:
                    raise TabError("tab_lease_revoked")
                pending = bridge.pending
                ready = pending is not None and pending["lease"] == live and not pending["sent"]
            else:
                # Idle binds are only hints, never authorization to claim.
                # Recheck expiry/policy before returning the existing bind poll.
                bridge.leases._expire()
                live = bridge.leases.lease
                pending = bridge.bind_request
                if bridge.bind_error is not None:
                    raise TabError(bridge.bind_error)
                ready = (live is not None and live.connection is None
                         and bridge.leases.pairing is not None and pending is not None
                         and not pending["sent"] and pending["origin"] == live.origin)
                if ready:
                    bridge.require_enabled(live.origin)
            if not first_check and time.monotonic() >= deadline:
                return None
            first_check = False
            if ready:
                if cancelled():
                    raise TabError("operation_cancelled")
                # No synthetic operation dispatch; this is the exact existing
                # validated v1 poll under the same lock, with fresh checks.
                return bridge.message(connection, decode(_POLL))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            bridge.changed.wait(min(remaining, WATCHDOG_S))
