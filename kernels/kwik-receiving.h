#ifndef KWIKMART_KERNELS_RECEIVING_H
#define KWIKMART_KERNELS_RECEIVING_H

#include "detail/checked.h"

static inline int64_t kmk_accepted_units(int64_t accepted, int64_t units_per_case)
{
    if (accepted < 0 || units_per_case <= 0) return KMK_INVALID;
    return kwik_detail_mul(accepted, units_per_case);
}

/* Rejected cases count as delivered but not accepted into stock. */
static inline int64_t kmk_short_cases(int64_t expected, int64_t accepted,
                                      int64_t rejected)
{
    if (expected < 0 || accepted < 0 || rejected < 0) return KMK_INVALID;
    int64_t delivered = kwik_detail_add(accepted, rejected);
    if (delivered < 0) return delivered;
    return expected > delivered ? expected - delivered : 0;
}

static inline int64_t kmk_overage_cases(int64_t expected, int64_t accepted,
                                         int64_t rejected)
{
    if (expected < 0 || accepted < 0 || rejected < 0) return KMK_INVALID;
    int64_t delivered = kwik_detail_add(accepted, rejected);
    if (delivered < 0) return delivered;
    return delivered > expected ? delivered - expected : 0;
}

/* Short and rejected ordered cases are claimable, not rejected extras. */
static inline int64_t kmk_claim_cents(int64_t expected, int64_t accepted,
                                      int64_t case_cost_cents)
{
    if (expected < 0 || accepted < 0 || case_cost_cents < 0) return KMK_INVALID;
    if (accepted >= expected) return 0;
    return kwik_detail_mul(expected - accepted, case_cost_cents);
}

#endif
