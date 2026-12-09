#ifndef KWIKMART_KERNELS_POS_H
#define KWIKMART_KERNELS_POS_H

#include "detail/checked.h"

static inline int64_t kmk_line_cents(int64_t unit_cents, int64_t quantity)
{
    if (unit_cents < 0 || quantity <= 0) return KMK_INVALID;
    return kwik_detail_mul(unit_cents, quantity);
}

/* Single currency; no tax calculation or authorization. */
static inline int64_t kmk_due_cents(int64_t merchandise_cents,
                                     int64_t discount_cents, int64_t bag_fee_cents)
{
    if (merchandise_cents < 0 || discount_cents < 0 || bag_fee_cents < 0 ||
        discount_cents > merchandise_cents) return KMK_INVALID;
    return kwik_detail_add(merchandise_cents - discount_cents, bag_fee_cents);
}

/* Capacity estimate only; the checkout applies dispenser/checkout limits. */
static inline int64_t kmk_bag_count(int64_t packed_units, int64_t units_per_bag)
{
    if (packed_units < 0 || units_per_bag <= 0) return KMK_INVALID;
    return kwik_detail_ceil_div(packed_units, units_per_bag);
}

#endif
