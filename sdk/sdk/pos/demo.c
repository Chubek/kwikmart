#include "kwik_pos.h"
#include <stdio.h>
#include <stdlib.h>

static km_pos_status sim_tender(void *ctx, const char *sale, int64_t due, int64_t tendered) {
    (void)ctx; (void)sale;
    return tendered >= due ? KM_POS_OK : KM_POS_DECLINED;
}
static km_pos_status sim_print(void *ctx, const char *sale, const char *text) {
    (void)ctx; (void)sale;
    return fputs(text, stdout) < 0 ? KM_POS_IO : KM_POS_OK;
}
static km_pos_status sim_bags(void *ctx, const char *sale, unsigned bags) {
    (void)ctx;
    return printf("[simulated] dispense %u bag(s) for %s\n", bags, sale) < 0 ? KM_POS_IO : KM_POS_OK;
}
int main(void) {
    km_pos_cart sale;
    if (km_pos_init(&sale, "demo-0001") != KM_POS_OK ||
        km_pos_scan(&sale, "APPLE", 129) != KM_POS_OK ||
        km_pos_rfid(&sale, "tag-A", 1, "MILK", 279) != KM_POS_OK ||
        km_pos_rfid(&sale, "tag-A", 1, "MILK", 279) != KM_POS_DUPLICATE ||
        km_pos_plan_bags(&sale, 7, 4, 10, NULL) != KM_POS_OK ||
        km_pos_discount(&sale, 25) != KM_POS_OK ||
        km_pos_store_header(&sale, "KwikMart East") != KM_POS_OK ||
        km_pos_pay(&sale, 500, sim_tender, NULL) != KM_POS_OK ||
        km_pos_finish(&sale, sim_print, sim_bags, NULL) != KM_POS_OK)
        return EXIT_FAILURE;
    return EXIT_SUCCESS;
}
