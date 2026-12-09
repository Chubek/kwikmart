# KwikMart store pilot

The local CLI runs receiving, shelf refill, lot holds, reservations, and
checkout on SQLite. Receiving uses the Python supply SDK and C++ inventory
ledger. Checkout uses the C POS SDK for RFID deduplication and pricing.
Tender and device effects are simulated in separate transactions, with stable
keys for reconciliation across process restarts.

## Run the workbook capstone

From the repository root, build both bridges and use a fresh database:

```sh
cmake --preset dev
cmake --build --preset dev --parallel 2
ctest --preset dev
```

```sh
work=$(mktemp -d)
pilot() {
  PYTHONPATH=sdk python3 -B -m app.pilot --db "$work/pilot.sqlite" \
    --inventory-bridge build/dev/app/kwikmart-pilot-inventory \
    --pos-bridge build/dev/app/kwikmart-pilot-pos "$@"
}

# Establish the opening balance: three P-104 units on the shelf.
pilot seed-order --store demo --po opening --sku P-104 \
  --kind gfr --uom case --expected-cases 3 --units-per-case 1 --case-cost-cents 0
pilot receive --store demo --po opening --sku P-104 --operation-id opening-3 \
  --uom case --lot opening-lot --location backroom --accepted-cases 3 --rejected-cases 0 \
  --expected-revision 0 --actor receiver --close --reviewer receiving-lead
pilot refill --store demo --sku P-104 --operation-id opening-shelf --actor stocker \
  --lot opening-lot --source backroom --destination shelf --target 3 --quantity 3 \
  --expected-revision 1

pilot seed-order --store demo --po order-18 --sku P-104 \
  --kind gfr --uom case --expected-cases 6 --units-per-case 4 --case-cost-cents 1200
receive_delivery() {
  pilot receive --store demo --po order-18 --sku P-104 --operation-id D-18 \
    --uom case --lot delivery-18 --location backroom --accepted-cases 5 --rejected-cases 0 \
    --expected-revision 0 --actor receiver --close --reviewer receiving-lead
}
receive_delivery
receive_delivery

pilot prepare-sale --store demo --sale-id S-77 --actor cashier \
  --scan tag-a P-104 opening-lot shelf 185 \
  --scan tag-a P-104 opening-lot shelf 185 \
  --scan tag-b P-104 opening-lot shelf 185
pilot settle-sale --store demo --sale-id S-77 --actor cashier --expected-cents 370 --simulate lost
pilot reconcile-sale --store demo --sale-id S-77 --actor cashier
pilot settle-sale --store demo --sale-id S-77 --actor cashier --expected-cents 370

pilot fulfill-sale --store demo --sale-id S-77 --actor cashier --job receipt --simulate timeout
pilot fulfill-sale --store demo --sale-id S-77 --actor cashier --job receipt
pilot show-sale --store demo --sale-id S-77
pilot show-stock --store demo --sku P-104
```

`D-18` records 20 accepted units and one missing case. The duplicated tag
does not add an item. `S-77` has one simulated 370-cent payment and sells two
units. It leaves 20 units in the backroom and one on the shelf. The receipt
job can be retried after a known pre-effect timeout. Use `--simulate lost`
to simulate an effect with no acknowledgement, then use `--simulate reconcile`
to confirm its existing result.

## Other operator commands

- `plan-refill` returns the lot, source, destination, target, quantity and
  stock revision that `refill` rechecks on confirmation.
- `place-hold` and `release-hold` use a lot and a reason. Multiple reasons
  can overlap. Holds block movement and sale without reducing physical stock.
  `trace-lot` shows the lot's receipts, refills, sales and remaining stock
  for a manual recall review.
- `reserve` identifies a lot, area, location and quantity. `release-reservation`
  uses its reservation ID. An affected pickup reservation must be reviewed;
  releasing a hold does not silently reactivate it.
- `propose-reorder` takes demand, lead days (`--lead`), review days (`--review`),
  safety units (`--safety`), on-order units and pack size (`--pack`). It never
  issues a purchase order. `propose-category` takes an item description and
  leaves the catalogue unchanged.
- `checkout-queue --store demo` lists unresolved tenders and jobs.
  `refund-blocked-sale` records a synthetic refund for a paid sale blocked
  by a hold, with a separate reviewer and reason.
- `backup --output <new-file>` writes an integrity-checked SQLite snapshot
  and refuses to replace an existing file. For a recovery drill, point
  `--db` at the backup and compare `show-stock`, `show-sale`, and the checkout
  queue with the source at the backup point.

Use `pilot <command> --help` for the flags. Actor and reviewer names are
self-reported training identifiers. Refunds, payments, RFID observations, and
device effects are synthetic. This pilot does not establish authentication,
physical dispatch, regulatory policy, or reconstruction of external effects
after restoring an older database backup.
