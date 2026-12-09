# KwikMart implementation plan

Status: the synthetic local store pilot runs the workbook capstone.
See the [store walkthrough](../../docs/store-pilot.md) and
[receiving walkthrough](../../docs/receiving-pilot.md).

## Recommendation

Keep the workbook's boundaries, reuse the existing SDKs, and build one durable,
single-store workflow before widening the product. The first useful increment is
**receive a partial delivery, restart, replay it, and reconcile stock and the
claim draft**. The next gate in that sequence is checkout with uncertain
payment and failed printing.
More feature breadth, cloud providers, a full GUI, and AI come later.

## Documents

1. [Assessment](assessment.md): opinion, evidence, and missing requirements.
2. [Implementation](implementation.md): architecture, ownership, ordered work,
   dependencies, and pilot gate.
3. [Acceptance](acceptance.md): exact scenarios and verification requirements.

## Verified starting point

Inspected on 2026-12-09 at Git revision `7074858`; the supplied workbook names
reference revision `70748582`. `KWIKMART.md` is an untracked input and was not
edited. These documents describe the inspected checkout, not a deployed system.

| Command, from repository root | Observed result |
| --- | --- |
| `cmake --preset dev` | Passed; GNU C/C++ 16.2.1, Python 3.14.7 |
| `cmake --build --preset dev --parallel 2` | Passed |
| `ctest --preset dev` | 11/11 CTest entries passed |
| `cmake --build --preset dev --target kwikmart-demo` | `received=60 sold=2 stock=58 total_cents=258` |

This verifies the existing offline reference only. Optional Tilly/Cephyr and
WASM tests, live services, hardware, crash recovery, and deployment were not
verified. The capstone's `21` stock and `370` cents are a separate proposed
acceptance fixture, not output of the current demo.

## Receiving implementation evidence

The CLI uses a local SQLite database (schema version 1) and the existing Python
receiving and C++ inventory SDKs. The development build and `ctest --preset dev`
passed all 12 entries; `app.pilot_receiving` covered eight scenarios, including
R1–R5, an injected transaction failure, competing writers, and unsupported
schema refusal. An independent CLI rerun confirmed replay, payload conflict,
and isolation when the same receipt ID was used in two stores. The original
offline demo still reports `received=60 sold=2 stock=58 total_cents=258`.

## Store pilot implementation evidence

Schema version 3 adds lot stock and lineage, refill confirmation, distinct hold
reasons, reservations, and checkout. The default CTest gate passes all 12
entries. The CLI suite contains 18 checks covering R1–R5, I1–I3, simulated
C1–C5, SQLite upgrade, and a checked backup reopened at the backup point.
Running the documented capstone through the CLI separately
confirmed 20 backroom units, one shelf unit, one 370-cent payment, and one
acknowledged receipt.

The pilot does not establish a hardware integration, deployment readiness,
or reconciliation of external effects after restoring an older snapshot.
Authentication, Tilly/WASM operator surfaces, live pilot gates, and the
remaining expansion workflows are still open.

## Plan maintenance

On a planning wake, reread `KWIKMART.md`, inspect relevant repository changes,
and revise these documents only when evidence or requirements changed. Preserve
user edits and record newly observed test results separately.
Do not install providers, connect devices, apply migrations, commit, or push.
With no changes, report no change instead of inventing new work.

`.plan` already points to `.aux/plan`; these files use that existing layout.
