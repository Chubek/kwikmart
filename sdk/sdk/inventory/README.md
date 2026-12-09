# Inventory & Stocking SDKs (C++17)

Build from this directory with `make`, run `make check`, then try
`./build/inventory-demo`. Use `make clean` to remove build products.
Include `inventory.hpp`, link `build/libkwikmart_inventory.a`, and use the
`kwikmart::inventory` namespace. No external dependencies.

## Inventory

Register the catalog with `Ledger::register_item`. Process receipts, sales,
consumption, shelf transfers and waste through `Ledger::apply(Event)`. Read
`balance(sku)` or `journal()`. Inventory is counted in an application-defined
integral unit. For weight-priced stock, grams are suitable if all input
and supplier-pack values use the same unit.

- Receipts add to backroom stock for GFR (goods for resale) and GNFR (goods
  not for resale).
- Sales remove GFR from the shelf. Refills move GFR from backroom to shelf.
- Consumption removes GNFR from supply stock. Waste can remove stock from
  either applicable location.

An identical event ID and payload is a no-op on retry. A conflicting ID
raises an error. Rejected events do not consume their IDs or alter balances.
Unknown SKUs, nonpositive movement quantities, negative stock and checked
arithmetic overflow raise exceptions. Register the same catalog, then
replay journal events in order to restore a ledger. The caller owns durable
storage and must serialize access.

`categorize(description, kind)` suggests bakery, butchery, produce or
grocery for GFR and operations for GNFR. Explicit GNFR metadata can still
assign it to a department. Routing uses deterministic exact ASCII words,
case-insensitively. Review labels marked `matched_rule == false`. It is not
a natural-language taxonomy service or a food-safety classifier.

## Stocking

`recommend(ledger, ReorderInput{...})` uses the shelf balance, backroom
balance, and supplied outstanding order quantity as the stock position.
The trigger is lead-day demand plus safety stock, and the order-up-to target
adds review-day demand. At or below the trigger a positive shortfall is
rounded up to whole supplier packs. Above it the result is zero. Daily
demand is provided by the caller; this function does not forecast it, post
an order, or change stock.

`plan_refills(ledger, shelves)` calculates a read-only task list for
planogram targets and capacities. Tasks are ordered by largest deficit
before refill, with SKU breaking ties; remaining shortages are reported
even with no backroom stock. Each SKU and shelf location may appear once
per plan. GNFR is not assigned retail facing. Revalidate under the
caller's lock against current stock and planogram before posting an
`Operation::refill` using a stable event ID. The ledger by itself knows only
stock, not current planograms or task reservations.

Scope: one outlet in memory; no database, checkout integration, network,
authentication, parallel writers, food-handling compliance, lot tracking,
or expiration rules. The example runs produce checkout and shelf refill,
GNFR consumption, and a supplier reorder recommendation.
