# Offline checkout hardware host

`OfflineHardwareHost` connects the v5 checkout spool to trusted offline
fixtures. The existing native POS bridge still quotes a cashier-confirmed,
resolved basket; it does not dispatch peripherals or ingest reader frames.
An RFID candidate is not a cart line. Reader transport, active-basket handling
and the attendant confirmation path are not wired into the pilot here.

Use a disposable pilot database and one control thread per host. After the
existing checkout commits, build routes from its original job IDs and trusted
host lane configuration. Bind one exact job, operation and immutable payload
per route. Supply grants independently of the routes and bind fixture callables
by exact `(store, lane, device)`. Do not accept any of these configuration
inputs (including executable paths and rendered bytes) from device frames or
checkout requests. An illustrative receipt route, with IDs from local setup:

```python
from app.pilot.checkout import DeviceIntent
from app.pilot.hardware_fixture import NativeFixture
from app.pilot.hardware_host import OfflineHardwareHost

scope = ("shop", "lane-1", "printer-1")
route = DeviceIntent(*scope, receipt_job_id, "receipt", rendered_receipt_bytes)
host = OfflineHardwareHost(
    db,
    routes=[route],
    grants={(*scope, "receipt"), (*scope, "receipt-reprint")},
    fixtures={scope: NativeFixture("build/dev/app/kwikmart-pilot-hardware-fixture")},
)
job = host.dispatch(job_id=receipt_job_id, actor="cashier", timeout=1)
```

The host does not settle sales or post stock. Original receipt, bag imprint
and single-ordinal dispense jobs are independently authorized and dispatched.
Grants apply to one host configuration for its lifetime; stop and drain the
host before replacing that configuration. Use the same callable for all
operations on a single fixture instance; different Python wrappers must not
hide shared fixture state. The config owns lane assignment even for an
unbound job; a store or sale ID alone cannot establish the lane. The native
subprocess runs the C SDK print and dispense helpers with in-memory fixtures;
its effects and device ledger do not survive subprocess exit. Its path, fault
settings and callbacks are trusted, not sandboxed. There is no live device
adapter or CLI command for running the host. Keep legacy `fulfill-sale
--simulate` off this host's lanes: v5 still allows it to claim *unbound* jobs.

## Recovery and copies

- A committed claim is never submitted again. After restart, inspecting or
  retrying the dispatch request returns its durable state, including `unknown`
  with no evidence if the process died after the claim. It does not permit a
  replacement attempt. One bag can be confirmed while a different ordinal jams;
  the absence of confirmation for that ordinal is not a delivery count.
- While the host is alive, use `poll(job.attempt, timeout=...)` on the same
  attempt if the observation is non-final. `pending_evidence()` also exposes
  the keys retained after a persistence error. Close with `close(timeout)` and
  drain any retained final evidence before releasing the host and database.
  A `False` close means at least one callback is still running. Polling does
  not dispatch. Keep the fixture alive until it has stopped.
- A trusted caller may explicitly use `reprint_receipt(original=job.attempt,
  approval_id=..., actor=..., timeout=...)` with a separate `receipt-reprint`
  grant for the same scope. The original must have final *execution* evidence;
  it may already have printed. The one allowed copy uses a fresh job ID,
  `COPY`-labelled bytes and its own claim; it is displayed as `receipt` unit 2
  (unit 1 is the original). The copy and approval audit event commit together.
  Repeating the same approval and actor does not rearm the copy. The API does
  not accept a training follow-up ID or copy a bag imprint. It never issues a
  bag remainder or replays tender or stock posting. Actor IDs are audit labels
  from trusted fixture callers, not authenticated production identities.

No schema change is needed beyond v5. Follow the [v5 upgrade and backup
instructions](hardware_reconciliation.md) before opening older databases.
Open questions for production include authenticated operator authorization,
trusted lane assignment at commit, process/device ownership, operator
reconciliation and real adapter recovery, including after snapshot restore.

```sh
cmake --preset dev
cmake --build --preset dev
ctest --preset dev -R 'app\.(hardware_host|hardware_spool|hardware_reconciliation|pilot_receiving)|sdk\.(hardware|pos)' --output-on-failure
```
