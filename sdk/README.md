# KwikMart SDK kit · 0.1.0

A standalone, source-first reference kit for the KwikMart SDKs. It contains
working C11, C++17 and Python 3.10+ modules with offline tests and more
specialized optional examples. It does not contain a complete KwikMart store
server, payment processor, production connectors, or model weights.

## Start here

```sh
# From the repository root:
cmake --preset dev
cmake --build --preset dev --parallel
ctest --preset dev
cmake --build --preset dev --target kwikmart-demo
```

For an SDK-only build, use `cmake -S sdk -B build/sdk`,
`cmake --build build/sdk`, and `ctest --test-dir build/sdk`.

The cross-language demo starts with a Python receiving draft: 12 cases
expected, 10 accepted, 6 units per case. It posts the 60 accepted units to
the C++ fixture ledger, scans and pays for two units with the C POS library,
then replays the stock post. The duplicate RFID scan and the duplicate
ledger post are both ignored. It prints:

```text
received=60 sold=2 stock=58 total_cents=258
```

The tender is simulated, and the sample does not post a supplier claim.
You can build the main kit on Linux with CMake, a C11 compiler, a C++17
compiler, and Python 3.10+ with its standard SQLite module. The OpenAIpp
adapter example uses C++20 with third-party dependencies and is not built
by default.

## What's included

| SDK | Entry point | What runs locally |
|---|---|---|
| [Platform and native plugins](sdk/core/) | C11 `kwikmart_plugin.h` | Versioned read/plan adapter ABI and authorization checks for trusted in-process plugins |
| [Point-of-Sale / RFID / bags / auto-printing](sdk/pos/) | C11 `kwik_pos.h` | Cart and tag deduplication, scan alerts, integer totals/discounts, simulated tender, estimated bag count and eco surcharge, store-selected receipt header, printer and dispenser callbacks |
| [Checkout hardware](sdk/hardware/) | C11 `kwik_hardware.h` | RFID observations and printer/dispenser adapter jobs; no device drivers or durable queue |
| [Inventory and Stocking](sdk/inventory/) | C++17 `inventory.hpp` | Goods for resale (GFR) and not for resale (GNFR); event ledger, departmental shelf rules, planogram/refill tasks, Smart Categorization and pack-rounded Smart Re-Order |
| [Supply and store operations](sdk/supply/) | Python `sdk.supply` | Receiving and Supplier Claims, Shrink Reconciliation, Inter-Store Transfers, Recall and Lot Traceability, Fresh Markdown and Donation, cold-chain screening, Substitutions and Allergen Rules, Fresh Production and Yield, Pickup Fulfillment, Returnables and Deposits |
| [Cloud Storage Adapter API](sdk/storage/) | Python `kwikmart_storage` | SQLite and in-memory adapters, SQL rows / NoSQL documents / key-value records, revision checks, a local transactional outbox, and serialized LAN/SaaS fixtures |
| [Modular Security](sdk/security/) | Python `kwikmart_security.py` | Separate CCTV adapter API, offline SQLite tape spool, and detector-to-human-review handoff |
| [HR / Workforce and Social Media](sdk/extensions/) | Python `sdk.extensions` | Shifts, parental leave, compensation proposals/approvals, confidential HR intake, social draft approval and queueing |
| [Decision Support](sdk/decision/) | Python and optional C++20 | Expert rules, offline toy RNN, OpenAI-compatible response fixtures, OpenAIpp seam, and Jev mock routing |
| [Recovery Console / Maintenance](sdk/maintenance/) | Python `kwikmaint_sdk.py` | Typed SSH diagnostics and repair-plan client, a local protocol fixture, and technician terminal/desktop integration guidance |
| [Workflow automation](sdk/workflow/) | Python `sdk.workflow` | Event-triggered graphs, registered actions, conditional routing, approvals and SQLite checkpoints |
| [Cold-Chain](sdk/coldchain/) | Python `sdk.coldchain` | Cooler and freezer telemetry windows, sustained excursions and signal gaps, lot hold requests, and persisted incident review |
| [Fresh Disposition](sdk/fresh/) | Python `sdk.fresh` | Markdown suggestions and approved price snapshots, donation/disposal movement requests, regulatory holds, and production-yield evidence |
| [Shrink](sdk/shrink/) | Python `sdk.shrink` | Count evidence, timed variance reconciliation, adjustment review, and ledger posting receipts |
| [Inter-Store Shipments](sdk/shipments/) | Python `sdk.shipments` | Advisory transfer suggestions, reservation → dispatch → partial receipt evidence, in-transit mass-balance reconciliation, and separate loss, damage and cancellation records |
| [Pickup Substitutions](sdk/substitutions/) | Python `sdk.substitutions` | Customer opt-in/out and fail-closed allergen comparison, advisory substitute ranking, propose → approve → pick → charge evidence, and separate reject/unavailable outcomes |
| [Returns and Deposits](sdk/returns/) | Python `sdk.returns` | Receipt-linked entitlement at historical amounts, inspection and approval evidence, and refund-attempt reconciliation |
| [Planogram Resets](sdk/planogram/) | Python `sdk.planogram` | Versioned fixture layouts, ordered reset tasks, effective-price labels, and completion evidence; no printing or stock posting |

Each module has its own public entry point and README. Use the root
`sdk-manifest.json` for machine discovery. The native interfaces use
in-process C/C++ calls, not pointer serialization across processes.

## Boundaries for real integrations

- **Payments, printers and bags:** adapters are simulations or callbacks.
  No card data, POS hardware, payment capture or refund is implemented.
  Use an approved payment provider and persistent, idempotent fulfillment.
- **Storage:** SQLite is local; LAN and SaaS transports are simulated.
  `KwikMart::AWS` and `KwikMart::Azure` are provider extension points, not
  packaged live cloud drivers. Map revisions to provider-specific
  conditional operations and rerun conformance tests.
- **Security and maintenance:** separate SDKs. Camera alerts are review
  cues, not identifications or decisions about a person. The SSH fixture
  supports diagnostics and plans only. A deployment needs a separate
  authorized service, network and host identity controls, and audit logs.
- **Inter-store shipments:** the shipment SDK records evidence and idempotent
  commands; it never debits the source, credits the destination, applies a
  hold, or calls a carrier. A destination reads only its own shipment record,
  not the source store's ledger. Suggestions are advisory.
- **Pickup substitutions:** the substitution SDK records evidence and
  idempotent requests; it never changes a receipt price, payment
  authorization, lot or stock state, and never debits stock. Allergen
  comparison fails closed on missing, stale or conflicting declared evidence
  and is never labeled allergen-safe. A proposal is advisory until the host
  approves, picks and charges it.
- **Returns and deposits:** the SDK reserves receipt-linked refund entitlement
  and records inspection, approval, and provider outcome evidence. An unknown
  outcome holds entitlement pending reconciliation by the original attempt ID.
  The host verifies the sale and provider evidence; the SDK never issues a
  refund or posts stock.
- **People, publishing, and suggestions:** leave, compensation, and HR
  reports are reference workflows, not a payroll or employment policy
  engine. Social publishing is not wired to a service. Rules, the
  illustrative untrained RNN, LLM and Jev all yield suggestions, never
  approve stock, payments, hiring, or enforcement.
- **Persistence:** unless a module explicitly documents otherwise, it is
  an in-memory reference or returns a draft. Do not equate the demo’s
  sequential calls to an atomic transaction across services. In a real
  deployment, journal committed actions and use tested replay and
  idempotency rules at each boundary.

The root `.gitignore` ignores dot-directories except `.aux`, `.git`, and
`.github`, without ignoring dotfiles.
