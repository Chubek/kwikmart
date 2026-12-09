# KwikMart implementation plan

Status: proposed; no implementation authorized by this planning request.

## Recommendation

Keep the workbook's boundaries, reuse the existing SDKs, and build one durable,
single-store workflow before widening the product. The first useful increment is
**receive a partial delivery, restart, replay it, and reconcile stock and the
claim draft**. The next is checkout with uncertain payment and failed printing.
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

## Plan maintenance

The requested loop is for planning, not autonomous implementation. On a planning
wake, reread `KWIKMART.md`, inspect relevant repository changes, and revise these
documents only when evidence or requirements changed. Preserve user edits;
record newly observed test results rather than relabeling old results as fresh.
Do not install providers, connect devices, apply migrations, commit, or push.
With no changes, report no change instead of inventing new work.

`.plan` already points to `.aux/plan`; these files use that existing layout.
