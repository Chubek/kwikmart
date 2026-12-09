# Implementation roadmap

The synthetic CLI implements the receiving, stock and checkout path and part
of the recovery gate. Later stages describe the dependency order for the
broader pilot; their live acceptance gates remain open.

## Architecture and durable ownership

Use a local modular workflow host with one serialized write authority and a
transactional database on local disk. Start with a CLI; then expose typed
commands to a Tilly workflow. Keep kernels pure and SDK rules authoritative.

For the first receiving slice, use a Python host with a SQLite transaction and
a narrow subprocess boundary to the existing C++17 inventory ledger. This
keeps Python receiving calculations in process and uses the existing native
movement rules without adding native SQLite tooling. Decide the C POS and
Tilly boundaries when those entry points are integrated. The existing read-only
Tilly snapshots remain available.

SQLite is the proposed first durable backend. The existing Python adapter does
not expose the necessary multi-record transaction API. Explicitly design a
transaction-capable repository; do not reach into its private connection or
pretend several portable writes are atomic. If the C++ host is selected, native
SQLite development headers/library become a deliberate build/CI dependency for
the new host target. Keep the existing offline SDK-only build available.

| Logical owner | Durable records / allowed authority |
| --- | --- |
| Inventory | Catalog identity, physical movement journal, stock projections, reservations, holds; only owner of quantity mutation |
| Receiving | PO lines, receipt versions, discrepancies, claim drafts and approval history; requests inventory movements |
| POS | Basket/quote versions, tender attempts, order/sale references, reconciliation cases; requests reserved-stock commit |
| Fulfillment | Receipt jobs, bag-print jobs, dispenser attempts and acknowledgements; cannot charge or create a sale |
| Storage repository | Transactions, revisions, migrations, backup support; does not decide business approval |
| Operator workflow | Validates actor context, routes commands and displays committed/pending/uncertain state |

These are module boundaries within one host, not a requirement for separate
services. One transaction can coordinate receiving and inventory without giving
the receiving module a second balance-writing implementation.

### Minimum command contract

Include schema version, store ID, operation ID, command type, immutable payload,
expected revision, correlation/reference IDs, authenticated actor context, and
recorded time. Validate numeric range and identifier/UOM limits at each language
boundary: Python integers must not overflow C/C++ signed 64-bit quantities;
the current POS and inventory identifier limits differ.

Persist canonical command content (or its digest plus retained content), result,
and linked events. Same scoped operation ID and same payload returns the prior
result after restart. Same ID with different content conflicts. Separate an
already committed replay from a new stale-revision command. Authorize result
access on replay as well as mutation on first execution.

Each authoritative transaction records command outcome, domain state/events,
audit evidence, and any durable pending-effect notification together. Publish
pending work after commit and deduplicate consumers. No transaction spans a
payment provider or a physical device. Report unknown outcomes explicitly.

## P0 — Agree contracts and prove the integration boundary

Depends on: the current passing baseline. Owner: integration/contracts lead.

- Add an architecture decision in `docs/` describing the local host, transaction
  boundary, Python/native exchange, and optional Tilly bridge. Define one
  versioned command/result format and errors: invalid, unauthorized, conflict,
  insufficient/unavailable stock, retryable, and unknown external outcome.
- Prove that a receiving draft can produce a candidate movement that passes
  the native ledger's validation against committed history. Transfer the item,
  movement IDs and quantities to the native subprocess without a shell. Keep
  business calculations in the SDKs.
- Specify initial schema, operation-key uniqueness, event ordering, revision
  checks, opening stock import, correction links, and migration policy.
- Choose the supported store/deployment and name approvers for receipt closure,
  corrections, claim approval, and tender exceptions. Document unresolved live
  policy decisions rather than silently selecting commercial rules.

Likely paths: `docs/`, `app/`, `tests/`, root and `sdk/CMakeLists.txt` only where
the optional bridge/host target requires them.

Exit for the CLI: a tested thin boundary and reviewed contract; the default
baseline still passes. The later Tilly bridge has its own exit gate: a trusted
Tilly/Cephyr run.

## P1 — Durable inventory foundation

Depends on: P0. Owner: inventory/storage lead; one schema integrator.

- Add a transaction-capable repository and migrations, likely under
  `sdk/sdk/inventory/` and `sdk/sdk/storage/`, plus a minimal host/CLI in `app/`.
  Preserve the existing in-memory `Ledger` API for reference users.
- Persist catalog and an append-only movement journal with unique scoped event
  IDs and retained payloads. Treat balances as rebuildable projections; prove
  journal reconstruction matches them. Never report success before commit.
- Reuse existing validation and movement semantics through a reviewed repository
  boundary. A failed database transaction must leave neither an advanced
  in-memory projection nor a partial durable result. On restart rebuild from
  committed state; never continue with an unverified cache.
- Serialize writes and recheck stock/revisions inside the commit boundary.
  Prove concurrent requests cannot oversell. Add explicit compensating
  corrections rather than modifying committed history.
- Establish versioned SKU/lot/location identifiers and movement metadata needed
  by later holds. Preserve GFR/GNFR restrictions and store-total conservation.
- Test real local SQLite, disk errors, busy/conflict behavior, restart, restore,
  unknown commit outcomes, and migration rejection before domain work expands.

Exit: duplicate-after-restart and changed-payload conflict tests pass, projection
rebuild is exact, and an independent reviewer can reproduce the recovery test.

## P2 — First operator slice: receiving and claim drafts

Depends on: P1. Owner: receiving lead; inventory remains quantity authority.

Entry: CLI receipt workflow, followed by a Tilly workflow using the same command
contract once its bridge passes. Actors: receiver and discrepancy reviewer.
Start with an empty store, a GFR SKU, and an open synthetic PO line for 12 cases
at 6 units/case and 1,450 cents/case. CLI actor fields are training identifiers;
live approval requires authenticated roles.

Action: receive 10 cases into a named backroom location and lot, reject none,
close the line, and record the reviewer. Receiving invokes the existing Python
draft rules, validates PO/UOM context, and requests one inventory movement.

Persisted result: 60 backroom units, 2 missing cases, one discrepancy and one
2,900-cent claim draft, linked to the PO, receipt and movement. No supplier is
contacted and no credit or settlement is created.

- Commit receipt, movement, discrepancy, draft, operation outcome and audit
  atomically in the local host. Keep claim approval/submission separate.
- Add open-backorder behavior, cumulative partial deliveries, damaged/rejected
  quantities, unknown lot/substitution review, and explicit corrective receipts.
- Restart and resend the same scan/receipt: return the original result, with no
  extra units or drafts. Changed quantities under that ID must conflict.
- A zero-accepted receipt may record rejection/closure evidence and a draft
  without fabricating a zero-unit ledger movement; the current ledger requires
  positive movement quantities.

Pilot paths: `app/pilot/`, `tests/pilot_receiving.py`, and
`docs/receiving-pilot.md`. Receipt records include lot and location; the stock
view uses that journal alongside refill and sale movements. Known-lot
validation at intake, substitutions, corrections and authenticated approval
remain unfinished.

Exit: scenarios R1–R5 in `acceptance.md`, including the open-backorder control.
This is the recommended first deliverable, not an attempt to ship every module.

## P3 — Refill, availability, reservations, and holds

Depends on: P2. Owner: inventory lead, with stocking and food-safety reviewers.

- Add versioned refill tasks with actor confirmation and revalidation at commit;
  moving backroom to shelf preserves store total. A plan alone writes no stock.
- Persist lot/location allocations, held quantities and reservations. Define
  overlap and release rules; availability is an eligible unallocated set of
  units, not an unchecked subtraction of independent counters.
- Add manual lot hold/release and reservation invalidation. Retain physical
  counts; only an approved disposal or other movement removes units.
- Recheck availability for checkout under the same write authority. A hold
  arriving after basket creation must block handoff and trigger reconciliation
  if payment already succeeded. Do not silently release held stock.
- Show reorder and categorization as versioned proposals with input provenance;
  explicit buyer/catalog approval is separate from task execution and PO issue.

Exit: I1–I3 in `acceptance.md`, including concurrent last-unit allocation and
held pickup stock. No automated sensor or supplier adapter is needed yet.

## P4 — Durable checkout and independent fulfillment

Depends on: P3. Owner: POS lead; payment and device adapters remain fake.

- Persist basket and priced quote, validated RFID-to-SKU observations, stock
  reservation, tender attempt, sale, and independently keyed fulfillment jobs.
  Preserve the C POS arithmetic and duplicate-tag rules behind this workflow.
- Freeze the approved quote (currency, price/tax/discount version, fees) before
  tender. MVP acceptance fixtures explicitly use zero tax; live tax is gated.
- Journal tender intent before dispatch. Model pending, confirmed, declined,
  and unknown outcomes; query the same provider attempt before retrying an
  ambiguous result. Do not reserve under an expiring lease then release stock
  blindly while a tender may have succeeded.
- On confirmed tender, atomically commit the local sale, reserved-stock
  consumption, effect intents, and evidence. If confirmation races a hold or
  stock exception, block handoff and create a reconcile/void/refund case; never
  claim atomicity with the provider. A recovery worker resumes pending cases.
- Separate receipt printing, bag imprinting, and dispensing from tender and
  stock. Retry known incomplete jobs only. Lost device acknowledgement becomes
  uncertain unless status can be queried; an explicit reprint has its own ID.
- Add attendant resolution for unreadable/conflicting/cross-lane tags, partial
  bag delivery, and unknown payment state. Never store raw card data.

Likely paths: `sdk/sdk/pos/`, durable POS/fulfillment host modules, inventory
reservation interface, `app/`, and application integration tests.

Exit: C1–C5 and the workbook capstone in `acceptance.md`; one simulated tender
effect and one sale movement survive printing failure and process restart.

## P5 — Controlled single-store pilot and release hardening

Depends on: P4. Owner: release/operations lead, with named store reviewers.

- Add an operator queue for pending, failed and uncertain commands, with a
  reconciliation view joining receipt, stock, sale, tender and device job IDs.
  Make committed versus pending state unambiguous in the CLI/Tilly UI.
- Enforce authenticated roles at command boundaries; bind approvals to versions.
  Add audit access controls, retention, redacted logs, disk-capacity alerts and
  metrics for outbox age, unknown tenders, conflicts, and unreconciled jobs.
- Test upgrade on a copied database, unsupported-schema refusal, rollback
  compatibility, backup/restore and projection reconstruction. Store operations
  and release owners must approve recovery objectives before a live pilot.
- Document safe mode: no new sale when authoritative stock/hold state or
  required tender authorization cannot be established; preserve pending work.
- Only after synthetic gates pass, approve exactly one payment provider and one
  device. Run their sandbox/hardware contract and failure tests separately.
  Establish maintenance host verification and least privilege before remote
  deployment; do not enable camera or employee-data access as a side effect.

Pilot release requires reproducible evidence, an independent acceptance rerun,
a reviewer for every unresolved exception, a rollback/runbook, and successful
restore/reconciliation at the approved recovery point. Fixture success alone
must never be reported as live payment or hardware support.

## P6 — Expand one workflow at a time

Depends on: pilot gates; each row also needs its own policy and release review.

| Sequence / capability | Dependency and observable increment |
| --- | --- |
| Recall and cold-chain | Lot journal + holds; trace impacted lots, ingest fake telemetry, persist excursion incident, approve release/removal |
| Fresh markdown, donation, production and yield | Lots + expiry + holds; approved price version or disposition; explicit input/output/waste movements with mass balance |
| Shrink | Count snapshot + authorized review; one auditable compensating adjustment, never destructive balance replacement |
| Transfers | Reservations + shipping/receiving identities; source, in-transit and destination accounting, partial receipt and loss reconciliation |
| Pickup and substitutions | Reservations + holds + customer consent + verified allergen evidence; approved substitution and one verified handoff |
| Returns and deposits | Original sale/tender links; bounded return/refund entitlement, restock inspection and idempotent refund |
| Planogram resets | Versioned layout/tasks, labels and aisle completion evidence; stale task rejection |
| LAN or hosted storage | Explicit capability contract, real local conformance plus provider emulator/sandbox, conditional transactions and recovery tests; never shared SQLite over LAN storage |
| WASM/offline operator UI | Stable command/query API, platform bridges, sync conflicts and stale-data policy; never treat an offline local estimate as a committed sale |
| Workforce and social | Separate sensitive stores/roles, version-bound approvals, publishing intents; no implicit payroll or external send |
| Security and maintenance | Separate principals, retention and review queues, host identity and explicit repair approval; no automated accusation or unrestricted repair executor |
| Decision support | Authorized read-only snapshots, provenance and deterministic baseline; forecast validation before use, no model authority to approve writes |

Do not parallelize schema or public-interface changes without one integrator.
Independent modules may later have exclusive file ownership, a shared typed
contract and their own acceptance checks. No transport/broker is mandated.
