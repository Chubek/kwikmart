# Pickup Substitution SDK

`sdk.substitutions` records durable evidence for a pickup substitution: the
customer's immutable opt-in request, an allergen-gated proposal, host
approval, the exact picked units and the exact charged amount. It builds on
the Storage SDK's KV model in the `kwikmart.substitutions.v1` space and on
the typed contract in `contract.py`. Substitution evidence describes what the
host must reconcile, not a stock, price or payment mutation. Use
`MemoryAdapter` for fixtures or `SQLiteAdapter` on local disk.

## Register, propose, approve, pick, charge and replay a substitute

With `PYTHONPATH=sdk`, this fixture opens a request, proposes a safe
candidate, approves and picks it, charges the exact candidate amount, and
replays the proposal:

```python
from datetime import datetime, timedelta, timezone

from sdk.substitutions import Coordinator
from sdk.storage.kwikmart_storage import MemoryAdapter

start = datetime(2030, 1, 1, tzinfo=timezone.utc)
coordinator = Coordinator(MemoryAdapter())

opened = coordinator.open(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    ordered_sku="sku-milk", ordered_units=2,
    ordered_evidence={"contains": ["milk"], "may_contain": [], "complete": True},
    requested_units=2, opt_in=True, avoidance_codes=["peanut"],
    allowed_skus=["sku-soy"], max_price_cents=None,
    created_at=start, grants={"substitutions.create"},
)
proposed = coordinator.propose(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    command_id="cmd-propose", actor="picker-1", at=start + timedelta(minutes=1),
    expected_revision=opened.revision, candidate_sku="sku-soy",
    available_units=2, price_cents=350,
    evidence={"contains": ["soy"], "may_contain": [], "complete": True},
    grants={"substitutions.propose"},
)
# A retry of the same command ID with identical content is a no-op.
replay = coordinator.propose(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    command_id="cmd-propose", actor="picker-1", at=start + timedelta(minutes=1),
    expected_revision=proposed.revision, candidate_sku="sku-soy",
    available_units=2, price_cents=350,
    evidence={"contains": ["soy"], "may_contain": [], "complete": True},
    grants={"substitutions.propose"},
)
approved = coordinator.approve(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    command_id="cmd-approve", actor="manager-1", at=start + timedelta(minutes=2),
    expected_revision=proposed.revision, grants={"substitutions.approve"},
)
picked = coordinator.pick(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    command_id="cmd-pick", actor="picker-1", at=start + timedelta(minutes=3),
    expected_revision=approved.revision, picked_units=2,
    grants={"substitutions.pick"},
)
charged = coordinator.charge(
    store_id="store-a", order_id="order-1001", line_id="line-1",
    command_id="cmd-charge", actor="cashier-1", at=start + timedelta(minutes=4),
    expected_revision=picked.revision, charged_cents=700, reference="txn-1",
    grants={"substitutions.charge"},
)
view = coordinator.get(store_id="store-a", order_id="order-1001",
                       line_id="line-1", grants={"substitutions.read"})
```

### The allergen gate and the no-silent-change invariant

- The host supplies the identifiers, ordered line, requested units, opt-in
  flag, allowed SKUs, price ceiling, candidate availability and prices, and
  every timestamp. Allergen codes come from one caller-controlled vocabulary
  and are canonicalized to sorted, deduplicated, casefolded form; the
  `contains` and `may_contain` sets must be disjoint. Nothing is inferred
  from product names, categories or free text, so missing, stale or
  jurisdiction-dependent ingredient data stays explicit.
- `safety.compare` is a pure, deterministic gate that never labels a proposal
  "allergen-safe". It returns `proposable: True` only when both the ordered
  and candidate evidence are `complete` and the candidate's declared allergens
  (both `contains` and `may_contain`) do not intersect the customer's
  avoidance codes. Missing or incomplete evidence fails closed, so the call
  site routes the request for human confirmation or no substitution. The
  verdict also reports `added`, `removed` and `changed` codes plus an
  `unknown` flag for incomplete evidence.
- One KV record per substitution request is keyed
  `<store_id>/<order_id>/<line_id>`. Its `status` is `draft`, `proposed`,
  `approved`, `picked`, `charged`, `rejected` or `unavailable`. `propose`
  requires the customer to have opted in and the candidate to differ from the
  ordered SKU, be in `allowed_skus`, equal `requested_units`, stay within any
  `max_price_cents` and have a proposable safety verdict. `pick` must record
  exactly the candidate units; `charge` must record exactly
  `candidate price × units`. Terminal states are immutable.
- The invariant is that a substitute never silently changes receipt price,
  payment authorization, lot or stock state. `propose`, `pick` and `charge`
  record evidence and idempotent requests only; they never write an inventory
  balance, change a receipt price or authorize a payment, and `propose` never
  debits stock. `charged_cents` must equal the proposed price times the
  proposed units, and `picked_units` must equal the proposed units, so a
  proposal that changed any of these would be rejected rather than folded into
  a silent override. The host reconciles the evidence against its own
  order, stock, lot and payment systems.

## Replay, capabilities and review

`open` is idempotent by record: reusing the same key for identical seed data
returns the stored record, while the same key bound to different evidence
raises `Conflict`. Every command carries `command_id`, `kind`, ISO UTC `at`
and `actor`, plus its kind-specific fields, and is stored in `commands`
after the transition. A new `Coordinator.command("propose", ...)` must supply
`candidate` and `safety`. Like the convenience `propose`, it records only the
verdict computed from the stored ordered evidence, stored avoidance codes,
and the candidate evidence. Both evidence records must explicitly declare
`contains`, `may_contain` (empty lists are valid), and `complete`. A supplied
verdict that does not match the computed verdict is rejected.

Replaying an identical command ID returns the stored record with no new
history entry; reusing that ID for different content raises `Conflict`. Each
command is a compare-and-set on `expected_revision`, so a stale caller must
reload. Treat `ValueError` and `Conflict` as final evidence decisions: reload
the record, do not rewrite committed evidence, and do not retry a physical
effect.

Capabilities (`substitutions.create`, `substitutions.propose`,
`substitutions.approve`, `substitutions.pick`, `substitutions.charge`,
`substitutions.reject`, `substitutions.unavailable`,
`substitutions.read`) are checked by the `Coordinator`, never by the pure
modules; a missing grant raises `CapabilityError` before any read or write.
`get` reads one substitution request by its exact key, and
`pending(store_id=..., grants=...)` yields that store's non-terminal
requests, both requiring `substitutions.read`. `suggest` is pure and advisory:
it has no capability, no storage and no stock write, and it applies the
opt-out gate, allowed SKUs, availability, price cap and allergen gate before
returning one ranked candidate or `None`. For review, the SDK offers evidence
— revisions, history, commands, safety verdicts, approvals, picks and charges
— and idempotent requests; it has no approval or payment authority. The host
decides who may approve, pick or charge and whether to act on a suggestion.

The host owns the customer's order, stock, pricing and payment while the SDK
stores substitution evidence and idempotent requests. The host authenticates
actors and stores, grants capabilities, supplies the authoritative order
quantities, opt-in flags, allowed SKUs and price ceilings, owns the lot and
inventory that a pick consumes, and debits stock, reauthorizes payment and
finalizes the receipt price through its own authorized workflows. The SDK
never writes an inventory balance, changes a receipt price, authorizes
payment, assigns a lot or exposes another store's records. Live order,
inventory, allergen-catalog, pricing and payment integrations, and any
backfill of existing orders, are deployment responsibilities; evidence of a
substitution is not the substitution itself.

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/substitutions/tests -v
```
