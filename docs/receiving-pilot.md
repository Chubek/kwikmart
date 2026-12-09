# Receiving pilot: first synthetic milestone

The pilot records a synthetic delivery against a seeded purchase-order line.
For a line expecting 12 cases, accepting 10 six-unit cases with no rejects
posts 60 units to the backroom. Closing the line produces one shortage claim
draft for 2 cases (12 units), valued at 2,900 cents at 1,450 cents per case.
Leaving the same delivery open records 2 cases outstanding as a backorder
with no shortage claim draft.

## P0 architecture decision

Use the Python 3.10+ application as the transaction host, backed by SQLite on
local disk. The app owns the transaction for the order-line revision, receipt
evidence, inventory event, discrepancy, operation replay record, and any claim
draft. It uses the existing Python receiving SDK (`sdk.supply`) for receiving
arithmetic and validation, with `PYTHONPATH=sdk` from the repository root.

The native C++ subprocess replays inventory events through the existing
inventory `Ledger` to validate receipts. `show-order` derives the store/SKU
backroom total from receipt movements and shelf refills. For individual lot
locations, holds, reservations and checkout, see the [store pilot](store-pilot.md).

The CLI uses synthetic orders, items, and identities. Live supplier contact,
receipt corrections, and the Tilly bridge remain outside this workflow.
Keep the pilot database on local disk.

An open line reports undelivered cases: ordered minus cumulative accepted and
rejected arrivals, floored at zero. Rejected arrivals are recorded separately
and never add to stock. At closure the claim estimate covers ordered cases
that were never accepted, without charging for extra rejected cases.

## Run the pilot

From the repository root, configure the `dev` preset and build the native
bridge:

```sh
cmake --preset dev
cmake --build --preset dev --target kwikmart-pilot-inventory kwikmart-pilot-pos
ctest --preset dev -R '^app\.pilot_receiving$'
```

The `dev` preset puts the bridge at
`build/dev/app/kwikmart-pilot-inventory`. Pass its path with
`--inventory-bridge` before `receive`; `seed-order` and `show-order` do not
need the executable.

```text
PYTHONPATH=sdk python -m app.pilot --db <file> [--inventory-bridge <executable>] <command>
```

| Command | Required flags | Optional flags |
| --- | --- | --- |
| `seed-order` | `--store`, `--po`, `--sku`, `--kind`, `--uom`, `--expected-cases`, `--units-per-case`, `--case-cost-cents` | |
| `receive` | `--store`, `--operation-id`, `--po`, `--sku`, `--uom`, `--lot`, `--location`, `--accepted-cases`, `--rejected-cases`, `--expected-revision`, `--actor` | `--close`, `--reviewer` (required with `--close`) |
| `show-order` | `--store`, `--po`, `--sku` | |

### Walkthrough

Use a fresh local SQLite file. The actor records the delivery and a separate
reviewer closes the line. Both identities are self-reported in the training
CLI; this is not authenticated approval.

```sh
pilot() {
  PYTHONPATH=sdk python -m app.pilot --db ./receiving-pilot.sqlite "$@"
}

pilot seed-order --store test-01 --po po-test-002 --sku test-sku-009 \
  --kind gfr --uom case --expected-cases 12 --units-per-case 6 \
  --case-cost-cents 1450

receive_delivery() {
  pilot --inventory-bridge build/dev/app/kwikmart-pilot-inventory \
    receive --store test-01 --operation-id receipt-test-003 \
    --po po-test-002 --sku test-sku-009 --uom case --lot lot-demo-A \
    --location backroom-A --accepted-cases "$1" --rejected-cases 0 \
    --expected-revision 0 --actor receiver-demo --close --reviewer reviewer-demo
}

receive_delivery 10
pilot show-order --store test-01 --po po-test-002 --sku test-sku-009
receive_delivery 10
receive_delivery 9  # Expected: conflict; this operation ID already has a payload.
pilot show-order --store test-01 --po po-test-002 --sku test-sku-009
```

The first receipt closes the line with one inventory posting and one claim
draft. An exact replay uses the same store, operation ID, and payload,
including the original expected revision. It returns the original result even
though the order revision has advanced and the line is now closed. A changed
payload under the same store and ID conflicts and leaves the saved result
unchanged. Both `show-order` calls should show the same closed state and
stock.

To see the open backorder, use a fresh database and seed the same order,
then submit the 10-case receipt without `--close` or `--reviewer`.
The receipt result should show 2 cases outstanding, 60 backroom units,
and zero claim value. No claim draft is created, and `show-order` should
show that the line is still open.
