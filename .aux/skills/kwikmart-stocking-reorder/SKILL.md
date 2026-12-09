---
name: kwikmart-stocking-reorder
description: "Implement department stocking tasks, smart reorder recommendations, or suggested inventory categorization; distinguish these three workflows."
---

# Stocking, smart reorder, smart categorization

- **Stocking SDK:** move/prepare existing stock or create work, not a purchase order. Bake in scheduled batches, rotate eligible lots by earliest use-by for meat, replenish produce to display targets, and queue grocery shelf fills. Cap a pick by available backroom stock and display capacity; never pick a held lot. Completing a move changes source/destination once; cancelling it does not fabricate movement.
- **Smart Re-Order:** propose order quantity using sell-through, lead time, safety stock, open orders, pack minimums/multiples, and available stock. Distinguish proposed, approved, ordered, received, and cancelled; deterministic baseline before prediction. Make recommendations explainable and don’t submit purchase orders without authorization.
- **Smart Categorization:** suggest taxonomy and attributes with evidence, uncertainty, override, and a taxonomy version. Never infer GFR/GNFR, allergens, or legal classification solely from free text; preserve human corrections.
- Verify competing tasks for the same stock, no available lot, changed display target, an incoming order counted only once, and a renamed or retired category.
