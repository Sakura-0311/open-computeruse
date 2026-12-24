# Emergency-stop durable receipt (isolated candidate)

Scope: emergency stop only, atop the frozen Python server hardening candidate.
This is not the ordinary remote admission generation/precommit change and is not a release claim.

- Stop latches the local cancellation event and remote in-memory veto before any durable work.
  All public scoped, legacy and OAuth bearer routes reject after the latch. An authenticated
  local emergency request remains effective if the client disconnects before the receipt.
- Local stop handlers run once. Durable OAuth and remote closure operations are independently
  tracked as pending, failed, confirmed or not required. Concurrent Stop receives a pending
  receipt; subsequent Stop only retries incomplete durable operations.
- Remote closure is verified by rereading the actual metadata within the shared lock. No
  credential reissuance, clearing of credential-recovery veto, or re-opening occurs.
- Full-mode OAuth writes a separate emergency epoch marker and verifies it. New tokens
  include the epoch; legacy missing-epoch records are valid only while no emergency epoch
  exists. Stale disk rows or a stale process cannot resurrect old grants after marker
  confirmation. Cleanup removes old full-mode rows without deleting safe or current-epoch
  rows. Failure is visible and retryable; malformed markers fail closed.
- Failure receipt is HTTP 503, with local_stopped=true, durable_confirmed=false,
  restart_safe=false, retry_stop_before_restart=true. Local hotkey/launcher prints a
  do-not-restart warning. This receipt concerns state protection of the stopped full-access
  instance, not a claim that every OS process has already exited or every disk is power-loss safe.

## Synthetic evidence

Windows: 11 new tests passed (raw ASGI, isolated TemporaryDirectory, no live service):
concurrent retry, cancelled HTTP wait, all three remote bearer paths after latch, metadata write
failure and no-op false acknowledgement, lock contention, OAuth marker/each cleanup failure,
OAuth marker contention, legacy missing epoch, malformed epoch, stale data restored after
revocation, new-epoch and safe preservation. 6 prior revoke/CAS tests also passed.
Earlier run of inherited server hardening passed 7 tests (2 platform skips).

### Known limit: total durable failures

The tests deliberately create a new synthetic store after a failed remote metadata write;
the old persisted remote setting remains enabled until retry succeeds. Likewise, total
OAuth marker-write failure leaves legacy persisted data usable by a fresh service while the
stopped process rejects them. The explicit receipt warns not to restart; it does not claim
cross-process closure or physical durability under a storage failure.

## Next, separate cross-language remote veto protocol (not implemented here)

1. Shared owner-private marker separate from metadata (strict schema, random emergency ID,
   pending/confirmed state, closed metadata generation, OAuth epoch, no bearer material).
   Atomic exclusive write/readback, directory fsync where supported. Emergency latch first,
   independent marker write before waiting for metadata lock. Missing is allowed only for
   an uninitialized protocol; unreadable/corrupt/inconsistent marker is a denial, not empty state.
2. A pending marker always vetoes Python public auth, all precommits, WPF offline enable,
   tunnel start and reported remote_allowed. A new local process may retry Stop using the
   same ID. After metadata OFF and OAuth marker are both verified, record completion
   without erasing the veto. No automatic clear, no automatic token issuance.
3. Fresh local operator recovery is an explicit, separately confirmed CAS against the
   emergency ID, metadata generation and durable closed receipt. Only compatible
   Python/WPF protocol versions may enable. Publish new metadata generation and recovery
   marker atomically under the shared protocol; if interrupted, fail closed (pending wins).
   UI must show "locally stopped/persistence unconfirmed", "fault/recovery required",
   "durably stopped", and confirmed enabled distinctly.
4. Fault-injection matrix: stop marker success/metadata lock fail; marker failure/meta close;
   marker and meta failure; OAuth revocation fail; crash after every write/readback; stale
   offline enable and cross-process racing Stop/recovery; missing, malformed, redirected,
   mode/owner invalid and partial file; restarted backend; stale legacy/scoped/OAuth principal;
   WPF online/offline status and authorized recovery with old and new generations.
   If all persistent writers fail, no software can promise restart protection: explicit
   warning, prevent normal restart where possible, manual recovery required.


## Follow-up after blind review

The full-access startup constructs the store and registers both durable handlers
before hotkey activation; scoped credential issuance, disclosure and listener
binding occur only after successful registration and a non-stopped check.
Expected-but-unregistered durable handlers are pending, never not-required.
Startup cancellation waits up to eight seconds for completion before shutdown;
a blocked callback cannot turn this into an unbounded wait. A timeout emits
the explicit do-not-restart warning, not a successful receipt.

The admin wrapper no longer repeats process termination or lock release;
the core records counts from its single cleanup pass. Admin/MCP audit writes
are reported separately and cannot mask failure receipts. FileNotFoundError
during OAuth cleanup write or readback fails the receipt; only initial absence
is allowed. The private launcher pipe retries Stop while still open or after EOF
until durable confirmation (the current launcher path is safe mode only).

Follow-up Windows synthetic regression: 21 emergency tests + six existing
StartupTests passed, including deterministic Esc during hotkey.start, no
credential issuance before hotkey success, audit failure, concurrent admin
calls, actual MCP structured response path, bounded blocked-writer shutdown,
initial OAuth absence versus write/readback disappearance, and no signing
when an in-memory initial issuance is interrupted before committing.


## Shutdown admission and pending fast path (second blind-review follow-up)

The hotkey dispatcher now records accepted callbacks under the same admission
lock that closes the receiver. Full Access launcher shutdown clears runtime
publication, closes callback admission, checks whether the message thread
really exited, and only then evaluates the stop latch. A late Esc during
runtime cleanup is still honored. If a callback was accepted but suspended
before its latch, or the bounded join could not establish thread exit, the
shutdown path conservatively latches and attempts bounded durable confirmation.
Unconfirmed durable work or an unjoined callback explicitly warns and returns
exit code 26 on an otherwise normal exit; successful normal shutdown without
Esc remains 0, and hotkey-registration failure remains 23.

Concurrent pending Stop receipts skip secondary audit and hub reads, report
audit_confirmed=false/audit_deferred=true, and return HTTP 503 without waiting
on the primary stop's real LocalState audit lock.

Final follow-up regression (Windows, no service/network/actual credentials):
28 emergency cases + six prior StartupTests passed (34/34), including
actual launcher late-Esc during cleanup (success and failed variants),
pre-latch admitted callback, rejected post-close callback, unjoined hotkey,
normal shutdown, registration failure and actual audit-lock contention.
