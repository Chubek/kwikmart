# Inter-Store Shipment SDK

`sdk.shipments` records durable evidence for an inter-store shipment: an
immutable manifest, idempotent command requests, partial receipts and the
observed in-transit balance. It builds on the Storage SDK's KV model in the
`kwikmart.shipments.v1` space and on the typed contract in `contract.py`.
Dispatch and receipt evidence describes what the host must reconcile, not a
stock mutation. Use `MemoryAdapter` for fixtures or `SQLiteAdapter` on local
disk.

## Register, dispatch and receive a partial shipment

With `PYTHONPATH=sdk`, this fixture creates a shipment, dispatches it, records
a partial receipt with damage and loss, and retries the same receipt:

```python
from datetime import datetime, timedelta, timezone

from sdk.shipments import Coordinator
from sdk.storage.kwikmart_storage import MemoryAdapter

start = datetime(2030, 1, 1, tzinfo=timezone.utc)
coordinator = Coordinator(MemoryAdapter())
created = coordinator.create(
    shipment_id="S-1", source="store-a", destination="store-b",
    lines=[("milk", "L1", 10), ("yogurt", "L2", 5)],
    carrier_ref="CR-1", created_at=start, sell_by=start + timedelta(days=1),
    grants={"shipments.create"},
)
dispatched = coordinator.dispatch(
    shipment_id="S-1", source="store-a", command_id="C-dispatch",
    actor="clerk-a", at=start + timedelta(hours=1),
    expected_revision=created.revision, grants={"shipments.dispatch"},
)
receiving = coordinator.receive(
    shipment_id="S-1", source="store-a", destination="store-b",
    command_id="C-receipt-1", receipt_id="RC-1", actor="clerk-b",
    at=start + timedelta(hours=2), accepted={"milk/L1": 3, "yogurt/L2": 1},
    damaged={"milk/L1": 1}, lost={"yogurt/L2": 1},
    expected_revision=dispatched.revision, grants={"shipments.receive"},
)
# A retry of the same command ID with identical content is a no-op.
replay = coordinator.receive(
    shipment_id="S-1", source="store-a", destination="store-b",
    command_id="C-receipt-1", receipt_id="RC-1", actor="clerk-b",
    at=start + timedelta(hours=2), accepted={"milk/L1": 3, "yogurt/L2": 1},
    damaged={"milk/L1": 1}, lost={"yogurt/L2": 1},
    expected_revision=receiving.revision, grants={"shipments.receive"},
)
report = coordinator.reconcile(shipment_id="S-1", source="store-a",
                               grants={"shipments.read"})
```

### Policy, evidence and the accounting invariant

- The host supplies the identifiers, carrier reference, manifest lines,
  timestamps and any `sell_by` deadline. Lines are canonicalized to unique,
  sorted `sku`/`lot`/`units` triples and the manifest carries a stable
  `sh-` + 32-hex digest. IDs may not contain slashes; timestamps must be
  timezone-aware and are compared as UTC instants, not offset text. Dispatch
  and receipt at exactly `sell_by` are allowed; later evidence is rejected.
  There are no built-in product, carrier or regulatory limits; the fixture
  values are illustrative.
- One KV record per shipment is keyed `<source>/<shipment_id>`. Its `status`
  is `reserved`, `in_transit`, `receiving`, `closed` or `cancelled`; `held` and
  `hold_ref` are separate fields. `hold` and `release` request a hold and its
  clearance, and both dispatch and receipt are refused while held. Terminal
  states are immutable, and `cancel` applies only to a reserved shipment.
- Receipts resolve units per `sku/lot` line key into `accepted`, `damaged` and
  `lost`; resolutions may not exceed the units still in transit. A shipment
  becomes `receiving` after a partial receipt and `closed` once every line is
  resolved. Damaged and lost units are never destination credits.
- The invariant is mass balance per line. Before dispatch, no units are
  debited at the source, credited at the destination, in transit or resolved;
  after dispatch, `shipped == accepted + damaged + lost + in_transit`. A
  cancelled reservation is never counted as shipped. `reconcile` reports
  `shipped`, `source_debited`, `destination_added`, `cancelled`,
  `expired_on_arrival`, `per_line` and `balanced`; `remaining` returns the
  in-transit units by line. These are pure observations of host-side balances,
  not ledger writes. Unattributed or over-resolved evidence makes the report
  unbalanced rather than silently correcting it.
- `suggest` is pure and advisory: it caps a draft at the source's
  `available_units` (not `physical_units`), destination demand, capacity
  headroom after outstanding replenishment and units already in transit, and
  any `requested_units`; it also compares the ETA with `sell_by` and names the
  binding constraint. It returns `None` when no units should move. A
  suggestion is not an authorization, reservation, dispatch or balance
  change, and it takes no grants and writes nothing.

## Replay, capabilities and review

`create` is idempotent by manifest digest; reusing a shipment ID for a
different manifest raises `Conflict`. `Coordinator.command` is the single
durable write path: every command carries `command_id`, `kind`, ISO UTC `at`
and `actor`, plus its kind-specific fields, and is stored in `commands` after
the transition. Replaying an identical command ID returns the stored record
with no new history entry; reusing that ID for different content raises
`Conflict`. Receipt identity is checked first: an identical `receipt_id` under
a new command ID is also a no-op, so one physical receipt cannot be credited
twice, while a receipt ID bound to different evidence is rejected. Each
command is a compare-and-set on `expected_revision`, so a stale caller must
reload. Treat `ValueError` and `Conflict` as final evidence decisions: reload
the record, do not rewrite committed evidence, and do not retry a physical
effect.

Capabilities (`shipments.create`, `shipments.read`, `shipments.dispatch`,
`shipments.receive`, `shipments.hold`, `shipments.cancel`) are checked by the
`Coordinator`, never by the pure modules; a missing grant raises
`CapabilityError` before any read or write. `get` reads one shipment by its
exact key, `pending(source=..., grants=...)` yields that source store's
non-terminal or still-held records, and `reconcile` requires
`shipments.read`. `receive` checks the destination against the same key, so a
receiving store does not scan or list the source store's records. For review,
the SDK offers evidence — revisions, history, holds, receipts and the
reconciliation report — and idempotent hold/release requests; it has no
approval state machine. The host decides who may approve a transfer or a
release and whether to act on a suggestion.

The host owns source/debited stock, destination credits, holds, carrier APIs
and approvals while the SDK stores evidence and idempotent requests. The host
authenticates actors and stores, grants capabilities, debits the source at
dispatch, credits only accepted units at the destination, applies physical
holds, talks to carriers and routes compensation for damage or loss through
its own authorized inventory workflow. The SDK never writes an inventory
balance, exposes another store's full ledger or calls a carrier. Live carrier
adapters, inventory integration, approval routing and any backfill of existing
shipments are deployment responsibilities; evidence of a transfer is not the
transfer itself.

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/shipments/tests -v
```
