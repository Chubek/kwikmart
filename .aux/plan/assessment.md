# Assessment of KWIKMART.md

## Opinion

The workbook is a good operational specification and training aid. Its strongest
idea is separating observations, proposals, approvals, and committed effects.
It correctly avoids equating RFID with payment, a hold with disposal, a claim
with supplier settlement, or a calculation with a stock movement. Keep those
distinctions visible in the interfaces and durable records, not just the prose.

It is **not yet an implementation specification or production readiness claim**.
The breadth is appropriate for a roadmap but too large for a first release.
The key risk is turning many working local examples into the impression of one
recoverable store system. Prioritize a small, auditable operational core over
additional SDK names or a visually complete dashboard.

## What actually exists

Paths below are relative to the repository root. Readme descriptions of reference
modules are not evidence of deployment or live integration.

| Workbook area | Repository evidence | Remaining integration work |
| --- | --- | --- |
| Application and kernels | `app/kwikmart.tly`, `app/pilot/`, `kernels/` | The SQLite CLI runs the synthetic capstone and checkout queue; Tilly still prints independent snapshots |
| Inventory, refill, reorder, categorization | `sdk/sdk/inventory/inventory.hpp`, `app/pilot/inventory_bridge.cpp`, `app/pilot/stock.py` | Durable lot views, refill, holds and reservations; reorder and categories are read-only proposals, with no buyer or catalogue approval workflow |
| Receiving and claims | `sdk/sdk/supply/operations.py`, `app/pilot/receiving.py`, `tests/pilot_receiving.py` | Synthetic PO linkage, backorders, explicit closure, discrepancy and draft persistence; supplier linkage, authenticated approval, and corrections remain |
| Checkout and peripherals | `sdk/sdk/pos/kwik_pos.h`, `app/pilot/pos_bridge.cpp`, `app/pilot/checkout.py` | Durable simulated tender, reconciliation and independent device jobs; live provider, lane hardware and authenticated roles remain |
| Cross-language integration | `sdk/examples/receiving_to_checkout.cpp`, `verify_demo.py` | Sequential happy-path fixture; does not establish a transaction across receiving, inventory, and payments |
| Storage | `sdk/sdk/storage/kwikmart_storage/__init__.py`, `README.md`, `tests/test_storage.py` | Real SQLite and memory adapters; portable API has per-record revisions, not multi-record transactions; remote transport is a fixture |
| Recall, cold-chain, fresh, transfers, pickup, deposits, shrink, substitutions, production | `sdk/sdk/supply/README.md`, `operations.py`, `fresh.py`, `fulfillment.py`, `tests/test_supply.py` | Deterministic reference proposals, not end-to-end operational state machines |
| Security and maintenance | `sdk/sdk/security/README.md`, `sdk/sdk/maintenance/README.md` | Reference CCTV spool/review and SSH diagnostic/plan seams; no approved production maintenance execution |
| Workforce and social | `sdk/sdk/extensions/README.md`, `hr.py`, `social.py` | Reference review workflows, not payroll or external publishing |
| Rules, RNN, LLM, Jev | `sdk/sdk/decision/README.md` | Rules and fixtures; toy untrained RNN and optional provider seam; no validated forecasting or autonomous authority |
| WASM and plugins | `sdk/sdk/wasm/README.md`, `sdk/sdk/core/README.md` | Read-only refill widget; trusted native read/plan ABI is not a sandbox or production extension host |
| CI | `.github/workflows/check.yml`, `sdk/CMakeLists.txt` | Good offline baseline; optional runtimes, restart/recovery, migrations, hardware, and provider conformance are separate gates |

## Requirements to settle before live operations

1. **Stock identity and accounting.** Define store, SKU, vendor SKU, canonical
   UOM, pack conversion, lot, location, owner, disposition, expiry, and precision.
   GFR/GNFR is an item classification, not a physical location. Preserve
   on-hand, held, reserved, and in-transit separately; do not subtract overlapping
   restrictions twice when computing availability.
2. **Receiving semantics.** The workbook's shortage assumes a closed delivery
   line. Ten accepted against twelve ordered may instead leave two on backorder.
   Track cumulative receipts and explicit closure. Rejection, missing quantity,
   outstanding quantity, claim draft, approval, submission, and settlement are
   separate facts. The current draft formula alone cannot decide them.
3. **Durability and concurrency.** Specify the command transaction boundary,
   operation scope, payload conflict behavior, revision checks, and recovery
   after commit with a lost response. A sequence of `Store.put` calls is not an
   atomic business transaction.
4. **Checkout safety.** Define stock reservation before tender, quote lifetime,
   concurrent tills, payment timeout/unknown status, and late holds. Never
   convert a timeout into a decline or blindly issue a new charge. Physical
   printing/dispensing may remain uncertain even when software records survive.
5. **Authorization and evidence.** Name roles for receiving, stock corrections,
   claim approval, checkout reconciliation, hold release, maintenance, and
   confidential cases. Approval binds the exact version, not a mutable draft.
6. **Deployment and recovery.** Choose the initial store host, backup policy,
   recovery objectives, disk-failure behavior, clock policy, diagnostic access,
   and safe mode when stock, holds, or tender status cannot be verified.
7. **Commercial and food policy.** Currency, taxes, discounts, returns, retention,
   allergen evidence, and food-handling thresholds require approved local
   policy. Workbook examples are synthetic arithmetic, not regulatory policy.

## Scope decisions

- Start with a Linux single-store, local-disk pilot and synthetic data; this is
  a planning assumption, not a newly imposed product requirement.
- Favor a modular monolith with one local write authority. Do not introduce a
  distributed broker, microservices, or a general plugin marketplace first.
- Retain C11 arithmetic/POS, C++17 inventory rules, Python draft functions, and
  the optional Tilly orchestration layer. Do not rewrite policy in the GUI.
- Make the initial integration durable using explicit local transactions.
  Select a wider storage/provider strategy only after proving the requirements.
- Defer live purchasing, supplier contact, payroll, social publishing, model
  execution, cameras, and privileged repair. Those require independent approval
  and release gates; they are not prerequisites for receiving or checkout.
