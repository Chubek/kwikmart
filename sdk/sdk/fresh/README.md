# Fresh Disposition SDK

`sdk.fresh` records reviewable markdown, donation, disposal and production-yield
evidence for fresh lots. It builds on the Supply SDK's markdown/donation and
production-yield drafts and stores durable observations through the Storage
SDK. A price suggestion is never a published price; a completed donation or
disposal is a separate movement request, and this SDK is not the stock
authority. Use `MemoryAdapter` for fixtures or `SQLiteAdapter` on local disk.

## Suggest, approve, then hand off a lot

With `PYTHONPATH=sdk`, this fixture suggests a markdown price, approves it, and
records a donation handoff as its own idempotent movement:

```python
from datetime import datetime, timedelta, timezone

from sdk.fresh import Coordinator, Policy
from sdk.storage.kwikmart_storage import MemoryAdapter

now = datetime(2030, 1, 1, tzinfo=timezone.utc)
sell_until = now + timedelta(minutes=10)
coordinator = Coordinator(MemoryAdapter())
scope = dict(store_id="store-a", sku="milk", lot="lot-1")

coordinator.open_lot(
    **scope, location="shelf-1", quantity=10, price_cents=1450,
    policy=Policy("fresh-a", [(600, 1000), (120, 2500)]),
    sell_until=sell_until, donate_until=now + timedelta(minutes=8),
    donation_eligible=True, grants={"fresh.open"},
)
tip = coordinator.suggest(**scope, suggester="clerk", as_of=now,
                          expected_revision=1, grants={"fresh.suggest"})
coordinator.publish_price(
    **scope, approver="lead", suggestion_id=tip.data["suggestion"]["suggestion_id"],
    effective_from=now, effective_until=sell_until, expected_revision=2,
    grants={"fresh.publish"},
)
coordinator.record_disposition(
    **scope, kind="donate", quantity=4, reason_text="surplus",
    handover_ref="charity-1", operation_id="op-1", expected_revision=3,
    as_of=now, grants={"fresh.disposition"},
)
```

### Policy, suggestions and approvals

- `Policy` carries a `policy_id` and ordered `markdown_tiers` of
  `(lead_seconds, discount_basis_points)` pairs supplied by the host; the SDK
  invents no prices or legal/food-safety limits. The closest active tier wins,
  both sale and donation cutoffs are exclusive, and all datetimes are
  normalized to UTC. Money uses integer minor units.
- `open_lot` records immutable opening provenance: store, SKU, lot, location,
  quantity, regular price, policy, sale/donation cutoffs, and whether product
  policy and site approval have decided donation eligibility. Reusing a lot ID
  for different opening provenance conflicts; an identical replay is idempotent.
- `suggest` stores a suggestion that explains the rule that triggered a
  markdown (`triggered_rule` and `triggered_tier`) and emits a separate
  `donation_candidate`. It never publishes a price. A held or non-eligible item
  gets no sale or donation candidate. `suggest` returns the current observation
  revision.
- `publish_price` approves a suggestion as a price **snapshot** with the
  approver and an effective interval inside the suggestion's interval. The
  approver must differ from the suggester; a stale suggestion ID, out-of-range
  interval, held item, or stale revision is rejected. Hosts preserve this
  snapshot on receipts.

## Statuses and holds

The durable lot keeps `status`, `held`, and `hold_ref` as separate fields rather
than one flag:

| Value | Meaning |
| --- | --- |
| `sellable` | Normal sale; may carry an approved markdown price snapshot |
| `markdown_eligible` | A markdown price is suggested but not yet approved |
| `donation_review` | A donation candidate awaits qualified review |
| `donated` / `disposed` | All units dispositioned through donation or disposal |

`held` is an independent regulatory/recall dimension. `set_hold` applies or
clears it, keeping the existing suggestion: a recall arriving after a
suggestion but before handoff blocks donation handoff rather than silently
deleting evidence. Disposal remains a separate, reviewed physical movement.

## Movements, replay and production yield

`record_disposition` appends one movement with `kind`, `quantity`, `reason`,
`handover_ref`, and `operation_id`, and decrements `remaining`. The quantity is
bounded by the remaining units and the call is a compare-and-set on the current
revision, so retries and concurrent callers cannot change the same quantity
twice. Replaying the same `operation_id` with identical content returns the
stored result with no new movement; different content under that ID conflicts.
A donation additionally requires eligibility, an active window, and a reviewed
candidate; a hold blocks it. Partial lots are supported.

`record_batch` stores a `production_yield` mass-balance report (inputs,
finished, scrap, variance, yield) as idempotent evidence keyed by batch and
operation ID. It posts no stock.

The host authenticates actors, decides product/site policy and eligibility,
owns holds and inventory quantities, and routes donation/disposal movements to
its authorized inventory workflow. Capabilities (`fresh.open`, `fresh.read`,
`fresh.suggest`, `fresh.publish`, `fresh.hold`, `fresh.disposition`,
`fresh.production`) are checked before each operation, and keys are scoped by
store. Live price publication, donation requests, custody claims and stock
writes are deployment responsibilities; a recommendation is not a clearance.

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/fresh/tests -v
```
