# KwikMart C kernels

These standalone C11 headers expose pure calculations without SDK libraries,
generated code, or companion objects. See [`tests/check.c`](tests/check.c)
for usage examples.

## Kernel API

All inputs and results are signed 64-bit integers. Quantities are whole
units or whole cases as named, and money is in integer cents in one currency.
Results are nonnegative on success (including zero). Check for **-1**
(invalid input) and **-2** (a quantity, intermediate sum, or result overflows
the signed 64-bit range) before using a result. In C these codes are
`KMK_INVALID` and `KMK_OVERFLOW`.

| Header suffix | Function | Result |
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
cmake --preset dev
cmake --build --preset dev --target kwikmart-kernels-test
ctest --preset dev -R '^kernels\.c$'
```

The C tests cover all three headers, including invalid input, overflow,
rounding, empty counts, and `INT64_MAX` boundaries.
