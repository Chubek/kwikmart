---
name: kwikmart-planogram
description: "Implement shelf layout versioning, planogram resets, shelf-label generation, and aisle completion evidence."
---

# Planogram and shelf reset

- Version physical fixture dimensions, locations, facings, SKU assignments, and effective dates. Validate dimensions, location IDs, blocked zones, and displayed-price source before generating work. A valid plan need not reflect current physical stock.
- Diff two versions into explicit remove/move/place/label tasks, ordered so that pending moves do not silently double-book a bay. Keep execution and actual inventory separate. Capture operator confirmation with version and location.
- Generate labels from approved effective price and currency, not guessed planogram values. Handle stale price, printer failure, and duplicate jobs. Preserve immutable prior plans for rollback and review.
- Test an oversized fixture, a price change between planning and printing, a partially completed reset, and retrying an already applied plan.
