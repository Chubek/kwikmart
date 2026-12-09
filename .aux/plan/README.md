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

This historical run verified the offline reference. Live services, hardware,
crash recovery, and deployment were not verified. The capstone's `21` stock
and `370` cents were a separate acceptance fixture.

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
Authentication, live pilot gates, and the remaining expansion workflows are
still open.

## Expansion evidence (observed 2026-12-09, rev `c9c95d4`)

New observations from this wake. The historical baseline and the receiving and
store pilot evidence above are unchanged and are not relabeled as fresh. No
build or test command was rerun on this wake, so no new test results are claimed.

- Requirements/scope: `KWIKMART.md` was revised at `8a66af9` (now 607 lines).
  The Tilly/Cephyr/Marble references and the WASM offline widget were removed
  from the workbook ("Decision support" only); `app/pilot/` is the named
  workflow home and the build runs offline. The plan documents were already
  reconciled with this decommissioning at `8a66af9`; no WASM/Tilly rows remain.
- Implementation evidence: dedicated Python reference SDKs are now present and
  discoverable through `sdk-manifest.json` — `workflow`, `coldchain`, `fresh`,
  `shipments`, `shrink`, `substitutions`, `returns`, and `planogram` — each a
  reference module with its own unittest `check` command. These are reference
  implementations, not live providers, devices, deployment, or reconciled
  external effects; they do not by themselves satisfy the live pilot gates.
- In-progress (observed only, uncommitted): edits to the `returns` and
  `substitutions` modules and tests, manifest/CMake/README wiring, and an
  untracked `sdk/sdk/planogram/` directory. Not built, verified, or accepted by
  this planning loop.

The pilot, live-authentication gates, and the "Expand one workflow at a time"
roadmap in `implementation.md` remain the governing scope. `assessment.md`,
`implementation.md`, and `acceptance.md` were left intact to preserve the
upstream revisions; this section records the new evidence separately.

### Update (observed 2026-12-10, rev `1a47d52`)

Follow-up to the observations above; again no build or test command was rerun
by this planning loop, so no new test results are claimed and the historical
baseline is not relabeled as fresh. This supersedes the "in-progress" note
above.

- The previously uncommitted work is now committed at `1a47d52` (clean working
  tree): the full `sdk/sdk/planogram/` reference SDK and its tests, plus
  refinements and added test suites for `fresh`, `pos`, `returns`, `shipments`,
  `substitutions`, `supply`, and `workflow`. Observed as files and commits, not
  as passing results.
- New durability evidence: `sdk/sdk/storage/` now includes an optional
  "Transactional KV and outbox (v1)" reference contract
  (`kwikmart_storage/journal.py`, `_journal_contract.py`, `_journal_sqlite.py`,
  `README.journal.md`, `tests/test_journal.py`). It offers an atomic `put` of a
  JSON record plus one outbox event in the same local transaction, with
  idempotent operation IDs and revision/conflict checks, gated on the
  `kwikmart.storage.transactional-outbox.v1` capability; the manifest records
  it as `transactional-outbox-local-reference`. Its own README states it is not
  part of the portable storage API and that `SQLiteJournalProvider` is a
  server-local emulator, not a deployed LAN/cloud service or portable wire
  protocol. It is a reference addressing part of the durability gap, not proof
  of the plan's transaction-capable repository, atomic business boundary, or
  crash-recovery/restore guarantees; those remain for a separate, evidence-led
  review.

`assessment.md`, `implementation.md`, and `acceptance.md` were again left
intact to preserve upstream edits; this note records the new observation
separately.

## Plan maintenance

On a planning wake, reread `KWIKMART.md`, inspect relevant repository changes,
and revise these documents only when evidence or requirements changed. Preserve
user edits and record newly observed test results separately.
Do not install providers, connect devices, apply migrations, commit, or push.
With no changes, report no change instead of inventing new work.

`.plan` already points to `.aux/plan`; these files use that existing layout.
