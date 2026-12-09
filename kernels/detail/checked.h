#ifndef KWIKMART_KERNELS_DETAIL_CHECKED_H
#define KWIKMART_KERNELS_DETAIL_CHECKED_H

#include <stdint.h>

#define KMK_INVALID (-1)
#define KMK_OVERFLOW (-2)

/* Internal helpers: operands are nonnegative, and divisors are positive. */
static inline int64_t kwik_detail_add(int64_t a, int64_t b)
{
    if (a > INT64_MAX - b) return KMK_OVERFLOW;
    return a + b;
}

static inline int64_t kwik_detail_mul(int64_t a, int64_t b)
{
    if (b != 0 && a > INT64_MAX / b) return KMK_OVERFLOW;
    return a * b;
}

static inline int64_t kwik_detail_ceil_div(int64_t n, int64_t d)
{
    return n / d + (n % d != 0);
}

#endif
