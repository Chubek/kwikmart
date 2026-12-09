# Application boundaries

- **Tilly application:** orchestrates workflows and defines their visible
  inputs and outputs. The Marble manifest selects the entry point; the sample
  is read-only and has no deployment or daemon settings.
- **C kernels:** reusable arithmetic and validation. Inputs are explicit
  snapshots, not global state. Negative results identify invalid inputs or
  overflow. Do not write to storage, talk to devices, or turn a calculation
  into approval inside a kernel.
- **SDKs:** hold ledger and cart rules, adapter contracts, and persistence or
  hardware interfaces where needed. Tests use synthetic inputs and mock
  adapters. Start from the existing SDK API rather than copying its policy
  into the Tilly application.

The [store pilot](store-pilot.md) takes commands through a local CLI and commits
receipt and movement evidence together. It uses separate transactions for
simulated tender and device effects. The Tilly sample runs independently.
Before connecting a live adapter, specify authorization, durable operation IDs,
concurrency checks, and reconciliation after partial failure.
Define what gets committed before exposing the workflow to a caller. The
existing offline examples do not establish atomicity across store, payment,
and inventory systems.
