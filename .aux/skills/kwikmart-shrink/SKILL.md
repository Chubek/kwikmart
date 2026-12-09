---
name: kwikmart-shrink
description: "Implement count sessions, inventory variance reconciliation, shrink reports, and approved compensating adjustments."
---

# Shrink reconciliation

- Record count scope, cutoff or ledger high-water mark, counted quantity, UOM, counter role, and any recount. Resolve movement timing relative to the count before classifying a variance.
- Reconcile with supported events: sales, returns, transfers, waste, damage, corrections. Leave residual unexplained rather than labeling it theft or forcing the total to balance. Keep stale counts, scale errors, and unresolved transfers visible as data-quality issues.
- Separate discovered variance, proposed adjustment, approved adjustment, and posted correction. Keep raw ledger and count unchanged and apply adjustments only through the ledger owner.
- Test a sale during the count, an open transfer, pack-size mismatch, duplicate approval, and an unresolved item. Assert both the explanation breakdown and the persisted balance after an authorized adjustment.
