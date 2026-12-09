---
name: kwikmart-substitutions
description: "Implement pickup substitute suggestions, customer opt-outs, allergen comparison, and substitution approval."
---

# Pickup substitutions and allergen rules

- Resolve the exact SKU/variant and authoritative ingredient/allergen record before comparing. Make missing, stale, inconsistent, or jurisdiction-dependent data explicit. Do not infer equivalence from category, free text, model output, or absence of a warning.
- Apply customer's per-item and order-level substitution limits before ranking; customer opt-out and store safety blocks are hard gates. Distinguish add/remove/changed advisory statements and route uncertain cases for confirmation or no substitution.
- Record proposed, approved/rejected, picked, and charged outcomes. A substitute never silently changes receipt price, payment authorization, lot, or stock state.
- Test opt-out, missing ingredient data, a changed allergen, stale approvals after a SKU update, and a recalled alternative. Don't label a proposal allergen-safe; use structured difference/unknown language.
