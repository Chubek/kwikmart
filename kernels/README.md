# KwikMart kernels for Tilly

These C11 headers expose pure calculations to Tilly through `G:ImportKernel`.
No SDK libraries, generated code, or companion objects are needed in this
directory. `.tilly` maps `kernels.kwikmart.NAME` to `kwik-NAME.h` and only
exports `kmk_` functions. Each header also works as a standalone C include.

## Run the example

Use a Linux x86-64 build of libstone's Tilly with runtime kernel support,
a Cephyr executable from the same checkout, and a host C compiler. From the
KwikMart repo root, set paths to your existing tools:

```sh
export TILLY_KERNEL_PATH="$PWD/kernels"
export TILLY_ALLOW_NATIVE_KERNELS=1
export TILLY_CEPHYR=/path/to/cephyr
/path/to/tilly run kernels/examples/CheckoutAndStock.tly
```

Append any other **trusted** roots with `:` separators. Tilly compiles and
loads native code into its own process, not a sandbox. Enable that flag only
for trusted programs, tool binaries, and kernel roots.

```text
G:ImportKernel(KStock){kernels.kwikmart.inventory};
KStock:kmk_refill_units{0, 60, 65, 72};  -- 60
```

## Kernel API

All values cross the bridge as signed 64-bit integers. Quantities are whole
units or whole cases as named, and money is in integer cents in one currency.
Results are nonnegative on success (including zero). Check for **-1**
(invalid input) and **-2** (a quantity, intermediate sum, or result overflows
the signed 64-bit range) before using a result. In C these codes are
`KMK_INVALID` and `KMK_OVERFLOW`.

| Import suffix | Function | Result |
| --- | --- | --- |
| `receiving` | `kmk_accepted_units(accepted, units_per_case)` | Saleable/accepted units only; case size must be positive. |
| `receiving` | `kmk_short_cases(expected, accepted, rejected)` | Cases not delivered at all. |
| `receiving` | `kmk_overage_cases(expected, accepted, rejected)` | Cases delivered beyond the order, including rejected extras. |
| `receiving` | `kmk_claim_cents(expected, accepted, case_cost_cents)` | Estimate for missing and rejected **ordered** cases. Equivalent to `max(expected - accepted, 0) * case_cost_cents`; extra rejected cases do not raise a claim. |
| `inventory` | `kmk_reorder_units(shelf, backroom, open_orders, daily, lead_days, review_days, safety, pack_size)` | Units to order in whole packs, not the number of cases. Position is shelf + backroom + open orders. Trigger is daily × lead days + safety. Target adds daily × review days to the trigger. Order only if position is at or below trigger and below target. |
| `inventory` | `kmk_refill_units(shelf, backroom, target, capacity)` | Units to move from backroom, capped by the shelf deficit; target must not exceed positive capacity. |
| `inventory` | `kmk_refill_shortfall(shelf, backroom, target, capacity)` | Unfilled units after that proposed move. |
| `pos` | `kmk_line_cents(unit_cents, quantity)` | Line subtotal; quantity must be positive. |
| `pos` | `kmk_due_cents(merchandise_cents, discount_cents, bag_fee_cents)` | Merchandise less discount plus total bag fee. Discounts cannot exceed merchandise. No tax calculation. |
| `pos` | `kmk_bag_count(packed_units, units_per_bag)` | Round-up capacity estimate. Not a fit guarantee or a check against the dispenser limit. |

These functions take an already selected SKU/cart/shelf snapshot. The SDK
and application still own GFR/GNFR rules, eligibility and tax policy, RFID
deduplication, ledgers, live stock revalidation, payments, claim approval,
hardware commands, and idempotent writes. A successful recommendation does
not reserve, order, sell, dispense, or post anything.

## Tests

```sh
sh kernels/tests/check.sh                          # strict C11 and edge cases
sh kernels/tests/check.sh /path/to/tilly /path/to/cephyr  # also check and run .tly
```

The example checks all three imports, including the eight-argument reorder
call and signed invalid-input/overflow results. The C tests also exercise
rounding, empty counts, and `INT64_MAX` boundaries.
