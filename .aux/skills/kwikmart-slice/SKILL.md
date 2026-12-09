---
name: kwikmart-slice
description: "Plan or implement a KwikMart vertical slice; route ownership, dependencies, and acceptance evidence for a new feature."
---

# Deliver a KwikMart slice

1. Inspect the checkout, its instructions, CI, language/toolchain, and public interfaces. Treat poster features as product intent, not evidence that a module exists. Note the files or tests supporting claims about the current state.
2. Write one observable operator workflow with an entry point, actors, exact initial state, action, and persisted post-state. Identify the service that owns each durable mutation and who can approve it. Choose the domain skill using [routing and boundaries](references/routing.md).
3. Build the narrow path through the real integration boundary, using the repository's existing conventions. Use a fake vendor/device/provider at external boundaries and a real local database when testing durability. Add one negative case and a replay case wherever an operation can be retried.
4. If the harness supports parallel workers, give each exclusive file ownership, a shared typed contract, and an independent acceptance check. Name one integrator for schema/public interfaces. Ask a separate reviewer to rerun an acceptance test without relying on the implementer's conclusion; use [the handoff template](references/handoff.md). Do not require a particular broker or shared-memory transport.
5. Report change, exact test command/result, integration gaps, and rollout guard. Do not mark the feature live based on stubs, fixtures, or a mocked boundary.

Recommended first slice if the repo does not already have it: receive 10 of 12 cases, create one discrepancy, resend the same scan, then verify both stock and the draft claim. Do not mix supplier purchasing with shelf tasks.
