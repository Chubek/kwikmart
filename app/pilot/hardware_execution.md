# Synchronous hardware execution handoff

`hardware_execution.py` bounds the host's wait, not the SDK callback. Use one
long-lived `HardwareExecutor` per adapter instance, shared across its print
and dispense capabilities. This slice does not wire a native adapter into POS.

**Spool / POS wiring:** Validate scope and capability, persist immutable job
intent, and commit a unique attempt claim before calling `submit(key, invoke)`.
Do not hold a database transaction across the call or wait. `AttemptKey`
contains store, lane, device, job and attempt IDs from that claim. The callback
owns its payload and adapter references through return; its native bridge must
call the validated `km_hw_print` or `km_hw_dispense` helper, preserve the job ID,
and translate the result to `AdapterResult`. Only the SDK helpers can provide
`INVALID` or `UNSUPPORTED` as evidence that they did not invoke the adapter.
Dispense count validation against the immutable request belongs to the helper.
An `AdmissionError` rejects this submission; it says nothing about whether an
existing attempt ran. The spool is the durable deduplication authority: never
resubmit a previously admitted attempt or start another for an unresolved job,
including after an executor restart or a final observation is acknowledged.

**Reconciliation:** `wait(key, seconds)` waits on monotonic time. When the
host observes expiry, it withdraws work still pending under the dispatch lock
(`NOT_DISPATCHED`, final); after the worker commits to invocation, expiry is
`UNCERTAIN`, non-final. `cancel_pending` makes the same distinction and cannot
cancel after that commit point, even if the native call hasn't entered yet.
If completion is already published when the host takes the lock, the actual
result wins. These are execution observations, not retry decisions. After a
non-final observation, retain the attempt and call `wait` again on the same
key to collect late evidence; never submit a replacement call to do that.
Persist the observation against the matching scoped attempt before calling
`acknowledge` with the exact final observation. Evidence writes must be
idempotent: a delayed non-final write must not overwrite final evidence or
erase a confirmed count. A final observation says the
executor is done, not that physical effects are known. `PARTIAL` keeps the
confirmed count and requires reconciliation. Adapter exceptions and malformed
returns are final `UNCERTAIN` evidence, without adapter exception text. If
evidence persistence fails, leave the slot occupied and read it again; a
process crash loses the in-memory evidence, so recover an unfinished durable
claim as uncertain, not ready to replay.

**Teardown:** `close(seconds)` rejects new submissions and withdraws pending
work. If it returns `False`, the worker may still be running: keep the adapter,
native library and buffers alive, and try draining again later. A late outcome
remains readable after close. The worker must not call executor lifecycle
methods. A permanently hung callback consumes this adapter's only slot. This
uses a daemon thread; abrupt process exit can abandon in-memory evidence.
The bridge must release the Python GIL during native calls for the host to
continue running. This is not a real-time guarantee, a native crash boundary,
or a sandbox. If hard containment is required, use a separately managed worker
process; even terminating that worker would not undo a physical effect.

Run the deterministic fixtures from the repository root:

```sh
python3 -m unittest app.pilot.test_hardware_execution
```
