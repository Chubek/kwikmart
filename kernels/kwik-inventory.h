#ifndef KWIKMART_KERNELS_INVENTORY_H
#define KWIKMART_KERNELS_INVENTORY_H

#include "detail/checked.h"

/* Calculate a whole-case order using the same trigger as the inventory SDK. */
static inline int64_t kmk_reorder_units(int64_t shelf, int64_t backroom,
                                         int64_t open_orders, int64_t daily,
                                         int64_t lead_days, int64_t review_days,
                                         int64_t safety, int64_t pack_size)
{
    if (shelf < 0 || backroom < 0 || open_orders < 0 || daily < 0 ||
        lead_days < 0 || review_days < 0 || safety < 0 || pack_size <= 0)
        return KMK_INVALID;

    int64_t on_hand = kwik_detail_add(shelf, backroom);
    int64_t lead = kwik_detail_mul(daily, lead_days);
    int64_t review = kwik_detail_mul(daily, review_days);
    if (on_hand < 0 || lead < 0 || review < 0) return KMK_OVERFLOW;

    int64_t position = kwik_detail_add(on_hand, open_orders);
    int64_t trigger = kwik_detail_add(lead, safety);
    if (position < 0 || trigger < 0) return KMK_OVERFLOW;
    int64_t target = kwik_detail_add(trigger, review);
    if (target < 0) return KMK_OVERFLOW;
    if (position > trigger || position >= target) return 0;
    return kwik_detail_mul(kwik_detail_ceil_div(target - position, pack_size),
                           pack_size);
}

static inline int64_t kmk_refill_units(int64_t shelf, int64_t backroom,
                                        int64_t target, int64_t capacity)
{
    if (shelf < 0 || backroom < 0 || target < 0 || capacity <= 0 ||
        target > capacity) return KMK_INVALID;
    if (shelf >= target) return 0;
    int64_t deficit = target - shelf;
    return backroom < deficit ? backroom : deficit;
}

static inline int64_t kmk_refill_shortfall(int64_t shelf, int64_t backroom,
                                            int64_t target, int64_t capacity)
{
    int64_t moved = kmk_refill_units(shelf, backroom, target, capacity);
    if (moved < 0) return moved;
    return shelf >= target ? 0 : target - shelf - moved;
}

#endif
