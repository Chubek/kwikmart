#include "kwik_pos.h"
#include <assert.h>
#include <string.h>

typedef struct { int tender, printer, bags; } log_t;

static km_pos_status tender(void *ctx, const char *sale, int64_t due, int64_t amount) {
    log_t *l = ctx;
    assert(!strcmp(sale, "test-1") && due == 318 && amount == 350);
    return ++l->tender == 1 ? KM_POS_RETRY : KM_POS_OK;
}
static km_pos_status printer(void *ctx, const char *sale, const char *receipt) {
    log_t *l = ctx;
    assert(!strcmp(sale, "test-1"));
    assert(strstr(receipt, "Market 100% / Sale test-1\n") == receipt);
    assert(strstr(receipt, "2 x EGGS @ 150 cents"));
    assert(strstr(receipt, "Change: 32 cents"));
    ++l->printer;
    return KM_POS_OK;
}
static km_pos_status bags(void *ctx, const char *sale, unsigned number) {
    log_t *l = ctx;
    assert(!strcmp(sale, "test-1") && number == 2);
    return ++l->bags == 1 ? KM_POS_IO : KM_POS_OK;
}

int main(void) {
    km_pos_cart c;
    km_pos_quote q;
    log_t l = {0};
    char short_receipt[2];
    assert(km_pos_init(&c, "test-1") == KM_POS_OK);
    assert(km_pos_rfid(&c, "two-choices", 2, "EGGS", 150) == KM_POS_ALERT);
    assert(km_pos_rfid(&c, "unknown", 0, NULL, 0) == KM_POS_ALERT);
    assert(km_pos_rfid(&c, "tag1", 1, "EGGS", 150) == KM_POS_OK);
    assert(km_pos_rfid(&c, "tag1", 1, "EGGS", 150) == KM_POS_DUPLICATE);
    assert(km_pos_rfid(&c, "tag1", 1, "BACON", 150) == KM_POS_ALERT);
    assert(km_pos_scan(&c, "EGGS", 151) == KM_POS_ALERT);
    assert(km_pos_rfid(&c, "tag2", 1, "EGGS", 150) == KM_POS_OK);
    unsigned planned = 99;
    assert(km_pos_plan_bags(&c, 0, 3, 10, &planned) == KM_POS_OK && planned == 0);
    assert(km_pos_plan_bags(&c, 6, 3, 10, &planned) == KM_POS_OK && planned == 2);
    assert(km_pos_plan_bags(&c, UINT64_MAX, 1, 0, &planned) == KM_POS_LIMIT && planned == 2);
    assert(km_pos_plan_bags(&c, 1, 0, 0, &planned) == KM_POS_INVALID && planned == 2);
    assert(km_pos_plan_bags(&c, 5, 3, 10, &planned) == KM_POS_OK && planned == 2);
    assert(km_pos_store_header(&c, "Market 100%") == KM_POS_OK);
    assert(km_pos_store_header(&c, "Market\nBAD") == KM_POS_INVALID);
    assert(km_pos_store_header(&c, "Bad\033@") == KM_POS_INVALID);
    assert(km_pos_discount(&c, 301) == KM_POS_INVALID);
    assert(km_pos_discount(&c, 2) == KM_POS_OK);
    assert(km_pos_totals(&c, &q) == KM_POS_OK && q.due_cents == 318);
    assert(km_pos_finish(&c, printer, bags, &l) == KM_POS_LOCKED);
    assert(km_pos_pay(&c, 317, tender, &l) == KM_POS_DECLINED && l.tender == 0);
    assert(km_pos_pay(&c, 350, tender, &l) == KM_POS_RETRY);
    assert(km_pos_scan(&c, "EGGS", 150) == KM_POS_LOCKED);
    assert(km_pos_plan_bags(&c, 1, 1, 0, &planned) == KM_POS_LOCKED);
    assert(km_pos_store_header(&c, "") == KM_POS_LOCKED);
    assert(km_pos_pay(&c, 351, tender, &l) == KM_POS_LOCKED && l.tender == 1);
    assert(km_pos_pay(&c, 350, tender, &l) == KM_POS_OK && l.tender == 2);
    assert(km_pos_pay(&c, 350, tender, &l) == KM_POS_DUPLICATE && l.tender == 2);
    assert(km_pos_receipt(&c, short_receipt, sizeof short_receipt) == KM_POS_LIMIT && !*short_receipt);
    assert(km_pos_finish(&c, printer, bags, &l) == KM_POS_IO);
    assert(km_pos_finish(&c, printer, bags, &l) == KM_POS_OK);
    assert(km_pos_finish(&c, printer, bags, &l) == KM_POS_OK);
    assert(l.printer == 1 && l.bags == 2);
    assert(km_pos_init(&c, "overflow") == KM_POS_OK);
    assert(km_pos_bags(&c, 2, INT64_MAX) == KM_POS_LIMIT);
    assert(km_pos_scan(&c, "A", INT64_MAX) == KM_POS_OK);
    assert(km_pos_scan(&c, "A", INT64_MAX) == KM_POS_OK);
    assert(km_pos_totals(&c, &q) == KM_POS_LIMIT);
    assert(km_pos_init(&c, "reinit") == KM_POS_OK);
    assert(km_pos_init(&c, c.sale) == KM_POS_OK);
    assert(!strcmp(c.sale, "reinit"));
    return 0;
}
