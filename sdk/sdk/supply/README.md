# Supply and fulfillment SDKs

Python 3.10+ standard-library reference code. Run `make check` in this
directory. With the SDK kit root (`sdk/`) on `sys.path`, import these APIs as
`sdk.supply`; with `sdk/sdk/` on `sys.path`, import them as `supply`.

| SDK | Entry point | Result |
| --- | --- | --- |
| Receiving & Supplier Claims | `receive` | Accepted units, rejections, short and excess cases, and a draft claim at the ordered cost. |
| Shrink Reconciliation | `reconcile_shrink` | Missing units, supported losses, remaining unexplained losses and estimated cost. |
| Inter-Store Transfers | `plan_transfer` | Same-SKU, same-lot transfer proposal bounded by source availability. |
| Recall & Lot Traceability | `LotAt`, `TraceEdge`, `trace_recall` | Downstream locations, batches, and movement references from explicitly affected lots. |
| Fresh Markdown & Donation | `plan_markdown_donation` | Time-based price proposal and a separate donation candidate when eligible. |
| Cold-Chain | `screen_cold_chain` | Temperature excursions and measurement gaps for the supplied observation window. |
| Substitutions & Allergen Rules | `AllergenEvidence`, `review_substitution` | Proposal only when customer opt-in, allowed SKU, stock and complete allergen evidence agree. |
| Fresh Production & Yield | `production_yield` | Input/output mass balance, unexplained variance, and percentage yield. |
| Pickup Fulfillment | `review_pickup` | Missing and unexpected lines; eligible to offer handoff only after identity verification. |
| Returnables & Deposits | `draft_deposit_refund` | Receipt-linked draft value and remaining refundable units. |

## Receiving example

```python
from sdk.supply import receive

draft = receive(expected_cases=12, accepted_cases=10, units_per_case=6,
                case_cost_cents=1450)
assert draft.accepted_units == 60
assert draft.short_cases == 2
assert draft.claim_cents == 2900
assert draft.status == "draft"
```

All money uses integer minor units, called cents here; keep every calculation
within a single configured currency. One basis point is 1/100 of a percent.
Fresh production quantities are integer grams; Cold-Chain temperatures are
integer tenths of °C, and observation windows use timezone-aware datetimes.
Use the same canonical allergen vocabulary for customer restrictions and
supplier records. An empty, verified restriction set is distinct from unknown
restrictions (`None`).

These are deterministic in-process functions: they do not post stock, approve
claims, send recall notices, clear products for sale/donation, publish prices,
release orders, or issue refunds. The host must authorize the action, recheck
inputs against current records, record evidence, and commit changes atomically
with deduplication. Use validated supplier declarations, the store's configured
food handling rules, and approved identity checks. A result of
`within_configured_limits` only describes the supplied sensor data. A recall
result is limited by the movement history supplied; missing links need review.
No live hardware, payment, ERP, warehouse or store service is included.
