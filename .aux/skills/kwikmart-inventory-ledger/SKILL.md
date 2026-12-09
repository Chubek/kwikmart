---
name: kwikmart-inventory-ledger
description: "Implement KwikMart inventory ledger, GFR/GNFR separation, inventory balances, reservations, movements, and stock adjustments."
---

# Inventory Engine and stock ledger

- Keep Goods for Resale (GFR) separate from Goods Not for Resale (GNFR). GNFR includes operating and employee supplies; it is not eligible for retail sale. Neither type means a physical stock location.
- Distinguish item, SKU, vendor SKU, package/unit of measure, lot, owner, store, bin, and disposition. Use explicit conversions, quantity precision, and currency. Separate physical on-hand from reserved, held, available-to-sell, and in-transit. Read [ledger examples](references/ledger-invariants.md) for movement and replay cases.
- Define movement semantics once: receiving adds stock, bin moves preserve store totals, sale/consumption remove stock, and an adjustment compensates an existing error with an auditable reason. Treat balances as projections of the durable record where that design is adopted.
- Keep idempotency key and command payload bound together; same key/different payload is a conflict. Commit the movement and durable notification intent together if separate consumers need it. Never silently clamp a negative count or recalculate history in place.
- Prove replay, cross-location conservation, hold/reservation interaction, and GFR/GNFR permissions; check the resulting ledger and inventory view.
