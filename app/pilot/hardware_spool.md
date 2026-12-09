# Pilot hardware spool: persistence handoff

`checkout.py` owns the device queue. Sale commit writes a globally unique,
SDK-compatible `job_id` for each original receipt, bag imprint, and single-bag
dispense in `fulfillment_jobs`, in the same transaction as the committed sale.
The existing `(store, sale_id, kind, unit)` identifies the business slot; `unit`
is a bag ordinal, not a count. The SDK sees `job_id`, not the sale ID. Each
`bag-dispense` job has count **1**; there is no batch dispatch or dependency
between receipt, imprint, and dispense. `show_sale` and `checkout_queue` expose
job IDs and summary status, not hardware payloads or detailed attempt evidence.

## `hardware-pos-wiring`

1. After commit, resolve a trusted route and authorize the exact store, lane,
   device and operation (`receipt`, `bag-print`, or `bag-dispense`). Render
   receipt/imprint bytes from trusted data. Construct
   `checkout.DeviceIntent(store_id, lane_id, device_id, job_id, kind, payload)`
   with immutable `bytes` for print (1–4096 plain ASCII bytes, CR/LF allowed)
   or `int` 1 for dispense. Print bytes are stored verbatim: never include
   secrets or raw card data. Neither a binding nor knowledge of an ID is a grant.
2. `bind_device_job(db, intent)` commits the scope and payload on the pending
   job. Identical replay returns the current `DeviceJob`; changing the scope,
   kind or payload fails. `claim_device_job(db, intent, actor=...)` verifies the
   exact intent and commits a unique `hardware_execution.AttemptKey`. Only the
   caller that receives a key from **claim** may submit. `None` means the matching
   job was not claimable. Reading an existing key never confers dispatch rights.
3. Outside the database transaction, call `HardwareExecutor.submit(key, invoke)`
   with an owned adapter/payload reference and the original job ID. Use the
   validated SDK helper. The host owns grant checks, including preventing a
   queued call from invoking the adapter if its grant has been revoked, and
   adapter serialization. The spool arbitrates claims per job, not ownership of
   a physical device across processes. See [executor contract](hardware_execution.md).
4. Persist `record_device_observation(db, observation)` before acknowledging
   the executor's exact final observation. On an outcome write failure, do not
   acknowledge or resubmit; read the retained observation again and retry the
   write. A synchronous `AdmissionError` for this new claim can be recorded as
   `Observation(key, State.NOT_DISPATCHED, "admission-rejected", True)`; do not
   use that reason for an ambiguous submit. Even proven non-dispatch does not
   rearm a claim in this slice.

`fulfill-sale --simulate` is a legacy development path. Under the same write
lock, binding blocks legacy execution; if legacy dispatch already made the job
`unknown` or `done`, binding fails. There is no hardware-only routing at sale
commit yet. Keep the legacy command off hardware lanes until trusted routing
and authorization are wired. The [offline host](hardware_host.md) exercises
this handoff using native fixtures and exact configured routes. It adds no
live adapter invocation or POS command.

## `hardware-reconciliation`

`device_job(db, store_id=..., lane_id=..., device_id=..., job_id=...)` reads one
bound job in the exact scope. The returned `DeviceJob` includes the intent,
sale and unit, status, claim actor/time and `AttemptKey`, and any persisted
`Observation` with its source and recording time. Only pass trusted executor
observations to `record_device_observation`; a device readback or operator
statement is **not** an SDK result.

| Durable evidence | Queue status | What can dispatch |
|---|---|---|
| Bound, no attempt | `pending` | One successful claimant |
| Claim committed, no observation (including restart) | `unknown` | Nothing |
| Non-final host timeout | `unknown` | Nothing; wait again on that same key if executor is alive |
| Final SDK `OK` matching the intent | `done` | Nothing |
| Any other final observation | `unknown` | Nothing; inspect reason/result and reconcile |

Evidence and the queue status update in one transaction. Repeating an
observation is a no-op; later non-final evidence cannot displace final evidence
or erase a confirmed bag count. A contradictory second final raises an error.
There is no valid SDK `PARTIAL` result for a one-bag request; across a sale,
confirmed and unresolved bags remain separate jobs. Final execution is not
proof of a final physical count, and a missing acknowledgement is not proof
that no effect occurred. Operator decisions, device readback, reprints and
remainder issuance are follow-ups. Record operator evidence separately with
reviewer, source and the original scoped job/attempt. Reprint or remainder jobs
require new IDs and independent authorization, never payment/stock replay.
The [v5 training review](hardware_reconciliation.md) adds separate audit and
follow-up authorization records, not claimable jobs. It makes no changes to
these spool transitions and cannot dispatch either an original or a follow-up.

## Migration and checks

Schema v4 upgrades existing v1–v3 pilot databases on open in one SQLite write
transaction. It backfills IDs, leaves statuses and the legacy effect journal
unchanged, and does not invent attempts. Existing sale readers get an additive
`job_id` field; v3 executables cannot open v4. Stop dispatch and take a checked
SQLite snapshot using `backup` from the **pre-upgrade pilot version** before
opening the file with v4 (even the v4 `backup` command migrates on open). There
is no downgrade migration;
a pre-upgrade snapshot cannot account for device effects after it was taken.
Do not release lanes against a restored snapshot until those effects have been
reconciled. Stop rollout on an integrity error, a route mismatch, or an
unaccounted in-flight effect. The fixtures do not establish device-level
exactly-once behavior.

```sh
python3 -B -m unittest app.pilot.test_hardware_spool app.pilot.test_hardware_execution
ctest --preset dev -R 'app\.(hardware_spool|pilot_receiving)'
```

Spool tests use real SQLite files and independent connections for migration,
restart, duplicate/conflicting requests, claim and legacy-route races, and
an injected failure after the outcome update. The fake executor test verifies
that that failure rolls back the status/evidence update, retains the executor
observation, and permits a later write without another callback.
