#include "kwik-inventory.h"
#include "kwik-pos.h"
#include "kwik-receiving.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(expr) do { \
    if (!(expr)) { fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return EXIT_FAILURE; } \
} while (0)

int main(void)
{
    CHECK(kmk_accepted_units(10, 6) == 60);
    CHECK(kmk_accepted_units(0, 6) == 0);
    CHECK(kmk_accepted_units(3, 0) == KMK_INVALID);
    CHECK(kmk_accepted_units(INT64_MAX, 1) == INT64_MAX);
    CHECK(kmk_accepted_units(INT64_MAX, 2) == KMK_OVERFLOW);
    CHECK(kmk_short_cases(12, 10, 1) == 1);
    CHECK(kmk_short_cases(12, 11, 1) == 0);
    CHECK(kmk_short_cases(12, 13, 1) == 0);
    CHECK(kmk_short_cases(12, 10, -1) == KMK_INVALID);
    CHECK(kmk_short_cases(12, INT64_MAX, 1) == KMK_OVERFLOW);
    CHECK(kmk_overage_cases(12, 10, 1) == 0);
    CHECK(kmk_overage_cases(12, 10, 4) == 2);
    CHECK(kmk_overage_cases(-1, 1, 0) == KMK_INVALID);
    CHECK(kmk_overage_cases(12, INT64_MAX, 1) == KMK_OVERFLOW);
    CHECK(kmk_claim_cents(12, 10, 500) == 1000);
    CHECK(kmk_claim_cents(12, 13, 500) == 0);
    CHECK(kmk_claim_cents(12, 10, -1) == KMK_INVALID);
    CHECK(kmk_claim_cents(12, 10, INT64_MAX) == KMK_OVERFLOW);

    CHECK(kmk_refill_units(0, 60, 65, 72) == 60);
    CHECK(kmk_refill_units(1, 12, 10, 12) == 9);
    CHECK(kmk_refill_units(11, 12, 10, 12) == 0);
    CHECK(kmk_refill_units(0, 6, 8, 7) == KMK_INVALID);
    CHECK(kmk_refill_units(-1, 6, 8, 9) == KMK_INVALID);
    CHECK(kmk_refill_shortfall(0, 60, 65, 72) == 5);
    CHECK(kmk_refill_shortfall(70, 60, 65, 72) == 0);
    CHECK(kmk_refill_shortfall(1, 12, 10, 12) == 0);
    CHECK(kmk_refill_shortfall(0, 6, 8, 0) == KMK_INVALID);

    CHECK(kmk_reorder_units(5, 1, 2, 5, 2, 2, 0, 6) == 12);
    CHECK(kmk_reorder_units(5, 3, 2, 5, 2, 2, 0, 6) == 12);
    CHECK(kmk_reorder_units(5, 4, 2, 5, 2, 2, 0, 6) == 0);
    CHECK(kmk_reorder_units(0, 0, 0, 0, 0, 0, 0, 1) == 0);
    CHECK(kmk_reorder_units(0, 0, 0, 0, 0, 0, 0, 0) == KMK_INVALID);
    CHECK(kmk_reorder_units(0, 0, 0, 5, -1, 2, 0, 6) == KMK_INVALID);
    CHECK(kmk_reorder_units(0, 0, 0, INT64_MAX, 2, 0, 0, 6) == KMK_OVERFLOW);
    CHECK(kmk_reorder_units(INT64_MAX, 1, 0, 0, 0, 0, 0, 1) == KMK_OVERFLOW);
    CHECK(kmk_reorder_units(0, INT64_MAX, 1, 0, 0, 0, 0, 1) == KMK_OVERFLOW);
    CHECK(kmk_reorder_units(0, 0, 0, INT64_MAX, 1, 1, 0, 6) == KMK_OVERFLOW);
    CHECK(kmk_reorder_units(0, 0, 0, INT64_MAX, 0, 1, 0, 2) == KMK_OVERFLOW);

    CHECK(kmk_line_cents(129, 2) == 258);
    CHECK(kmk_line_cents(0, 1) == 0);
    CHECK(kmk_line_cents(129, 0) == KMK_INVALID);
    CHECK(kmk_line_cents(-129, 2) == KMK_INVALID);
    CHECK(kmk_line_cents(INT64_MAX, 2) == KMK_OVERFLOW);
    CHECK(kmk_due_cents(258, 8, 15) == 265);
    CHECK(kmk_due_cents(258, 258, 0) == 0);
    CHECK(kmk_due_cents(258, 259, 0) == KMK_INVALID);
    CHECK(kmk_due_cents(INT64_MAX, 0, 1) == KMK_OVERFLOW);
    CHECK(kmk_bag_count(0, 4) == 0);
    CHECK(kmk_bag_count(8, 4) == 2);
    CHECK(kmk_bag_count(9, 4) == 3);
    CHECK(kmk_bag_count(INT64_MAX, INT64_MAX) == 1);
    CHECK(kmk_bag_count(INT64_MAX, 1) == INT64_MAX);
    CHECK(kmk_bag_count(9, 0) == KMK_INVALID);
    CHECK(kmk_bag_count(-1, 1) == KMK_INVALID);
    puts("KwikMart C kernels: OK");
    return EXIT_SUCCESS;
}
