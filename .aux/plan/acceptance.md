# Acceptance and evidence

This is a specification for tests to add, **not a claim that they already pass**.
The currently executed baseline is recorded in `README.md` in this directory.

## Test rules

- Use synthetic store/vendor/customer records, real temporary on-disk SQLite,
  separate processes for restart cases, and fake external providers/devices.
- Cross the actual selected Python/native/workflow boundary. A test that
  duplicates the formula instead of invoking the SDK is insufficient.
- Inspect committed records, counts, links and balances, not only console text.
- Test invalid input and replay for every retriable durable command. Enforce
  authorization, store isolation, revision checks and bounded numeric conversion.
- Inject faults before commit, after commit before response, and around external
  dispatch/acknowledgement. Include competing writers using separate connections.
- Fakes must expose effect counts and support lost replies, delays, duplicates,
  partial completion and unknown status. An always-successful fake proves little.

## Receiving

| ID | Scenario | Required result |
| --- | --- | --- |
| R1 | Close PO line: 12 ordered cases, 10 accepted, 0 rejected, 6 units/case, 1,450 cents/case | One receipt movement adds 60 backroom units; 2 missing cases; one discrepancy and one 2,900-cent draft; no supplier contact |
| R2 | Restart, then replay R1 with identical operation ID/content | Same result and links; still 60 units, one movement, one discrepancy, one draft |
| R3 | Replay R1 ID with 9 accepted or a changed SKU/UOM | Conflict; original records and 60 units unchanged |
| R4 | Same quantities but line remains open | 60 received; 2 cases outstanding/backordered; no shortage claim solely for outstanding quantity; later closed-line reconciliation does not double-count earlier receipts |
| R5 | 12 ordered, 9 accepted, 1 rejected, 6 units/case, 1,800 cents/case; close line | 54 accepted units, 2 missing cases, 1 rejected case, 5,400-cent draft; rejected units not saleable |

Also cover zero accepted, overage, unknown lot, pack mismatch, cumulative partial
receipts, invalid/overflow input, unauthorized approval and explicit correction.
Crash during a receipt transaction yields either all linked records or none;
crash after commit returns the durable prior result on replay. A rejected
operation must not leave the in-memory ledger ahead of committed state.

## Inventory and stocking

| ID | Scenario | Required result |
| --- | --- | --- |
| I1 | Receive then move eligible backroom units to shelf; restart/replay refill | Store total conserved, exact location deltas, no second movement; stale/oversized task rejected |
| I2 | Hold a lot with 8 on hand including 3 pickup-reserved units | Still 8 physically on hand; held stock cannot sell or hand off; affected reservation enters review; releasing it does not make held units available |
| I3 | Two tills try to reserve the last eligible unit | Exactly one succeeds; no negative or duplicate allocation; GNFR and held stock fail sale eligibility |

Rebuild projections from the durable journal and compare by store/SKU/lot/location.
Test that two independent hold reasons and a reservation cannot double-subtract
the same stock; release one reason must not clear the other. Disposal is a
separate approved physical movement. Corrections link to original events.

Reorder regression: shelf 4, backroom 2, on order 0, demand 5/day, lead 2 days,
review 2 days, safety 1, pack 6 gives trigger 11, target 21 and recommendation
18 units. No order is placed. A snapshot above the trigger recommends zero.

## Checkout and external effects

| ID | Scenario | Required result |
| --- | --- | --- |
| C1 | Repeat one tag, then add a second distinct tag for the same SKU | Two units, not three; unmatched/conflicting tags require attendant resolution |
| C2 | Payment succeeds but response is lost, then process restarts | Original durable attempt queried/reconciled; no fresh unconditional charge; unknown remains visibly pending |
| C3 | Payment confirmed and local sale committed; receipt printer times out | Sale/stock and tender remain committed once; only print work retries; lost print acknowledgement becomes uncertain, not automatic physical reprint |
| C4 | Device dispenses one of two entitled bags, then jams/restarts | One confirmed, one pending or uncertain; no repeat of the full entitlement, payment or stock post; reprint never re-dispenses |
| C5 | Hold revision changes after scan or during tender | Commit/handoff rechecks eligibility; held items blocked; if money already confirmed, an auditable reconciliation/void/refund case is opened |

Also cover decline, cancellation, quote/version change, insufficient funds,
eco-bag opt-out before payment, discount/fee totals, outbox replay, duplicate
sale delivery, provider outage, storage outage, and caller lacking permission.
An unresolved tender must not silently release stock into a second sale.

### Workbook capstone (pages 12–14)

Start SKU `P-104` with 3 saleable units on shelf. Delivery `D-18` closes a
6-case order with 5 accepted, 0 rejected, and 4 units/case. Keep the received
20 units in backroom; the opening shelf stock already covers this sale. Sell
two distinct tags as `S-77`, 185 cents each, with zero tax and fees.

Replay the receipt, rescan one tag, replay the stock post, and inject confirmed
tender followed by receipt timeout and a process restart.

Required final result: **20 accepted units, 1 missing case, 21 units on hand
(1 shelf + 20 backroom), and one simulated payment effect of 370 cents**.
Retain opening-stock provenance, receipt/movement IDs, sale/movement IDs,
tender attempt/reference and state, print job and state, correlation IDs,
actors and timestamps. Printing recovery does not repeat payment or stock.

## Storage, security and release

- Stale revision rejects a new write; a duplicate committed command still
  returns its authorized prior result. Same ID/different payload conflicts.
- Concurrent writes preserve journal/projection consistency. Missing transaction
  capability fails closed; no memory fallback or silent weaker durability.
- Disk full, locked DB, malformed command and abrupt termination cannot yield
  partial receipt/sale records or misleading success. No secrets in diagnostics.
- Unapproved actors cannot correct stock, release holds, approve claims or
  access another store. Native plugin capabilities are not a security sandbox.
- Upgrade a copied fixture, refuse unsupported schemas non-destructively, and
  rehearse supported rollback. Restore a backup and reconcile effects that
  occurred after its recovery point using stable external references; never
  regenerate provider IDs and charge again because a local backup is older.
- Live enablement requires separately approved tax/payment/food policies,
  recovery point/time objectives, provider/device test evidence, and operator
  training. No unattended repair or surveillance enforcement is in scope.

## Commands and handoff

Preserve these currently runnable checks from the repository root:

```sh
cmake --preset dev
cmake --build --preset dev --parallel 2
ctest --preset dev
cmake --build --preset dev --target kwikmart-demo
```

Register new durable-workflow tests in root/SDK CMake so the normal CTest gate
executes them offline. Document exact new CLI and fault-control commands when
those interfaces exist; do not publish invented executable names as runnable.
Optional Tilly/Cephyr and WASM checks must be reported separately from the
default gate, with their actual tools and results.

For every slice, record revision, schema version, command, test output, expected
and observed durable state, integration gaps, and rollout guard. Have a separate
reviewer run at least the slice's negative and restart/replay acceptance case
without relying on the implementer's conclusion. No milestone is complete
solely because its checklist or a mock response says so.
