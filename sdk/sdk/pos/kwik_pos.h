#ifndef KWIK_POS_H
#define KWIK_POS_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { KM_POS_MAX_LINES = 32, KM_POS_MAX_TAGS = 64, KM_POS_RECEIPT_BYTES = 4096 };
typedef enum {
    KM_POS_OK = 0, KM_POS_DUPLICATE, KM_POS_ALERT, KM_POS_INVALID, KM_POS_LIMIT,
    KM_POS_LOCKED, KM_POS_DECLINED, KM_POS_RETRY, KM_POS_IO
} km_pos_status;

typedef struct {
    char sku[24];
    int64_t unit_cents; /* Single, merchant-selected currency. */
    unsigned quantity;
} km_pos_line;

typedef struct {
    int64_t merchandise_cents, discount_cents, bag_cents, due_cents;
    unsigned bags;
} km_pos_quote;

typedef struct {
    /* Treat these fields as read-only outside this SDK. */
    char sale[32];
    km_pos_line lines[KM_POS_MAX_LINES];
    size_t line_count, tag_count;
    struct { char id[48]; size_t line; } tags[KM_POS_MAX_TAGS];
    unsigned bags;
    int64_t bag_unit_cents, discount_cents, tendered_cents;
    unsigned state, printed, dispensed;
    char store_header[49];
} km_pos_cart;

/*
 * These are simulated adapter interfaces, not payment/device drivers.
 * An adapter must deduplicate repeated callbacks by sale ID and operation
 * type. Use a unique sale ID for every cart, including after process restart.
 */
typedef km_pos_status (*km_pos_tender)(void *, const char *sale, int64_t due, int64_t tendered);
typedef km_pos_status (*km_pos_print)(void *, const char *sale, const char *receipt);
typedef km_pos_status (*km_pos_dispense)(void *, const char *sale, unsigned bags);

km_pos_status km_pos_init(km_pos_cart *, const char *sale);
km_pos_status km_pos_scan(km_pos_cart *, const char *sku, int64_t unit_cents);
/* Match count 0 or >1 alerts; the cart is unchanged. */
km_pos_status km_pos_rfid(km_pos_cart *, const char *tag, unsigned matches,
                         const char *sku, int64_t unit_cents);
km_pos_status km_pos_bags(km_pos_cart *, unsigned bags, int64_t eco_cents_each);
/* Estimate bag count from caller-provided packed units; not a fit guarantee.
 * Result is optional and is written only on success. Use fee 0 for no surcharge.
 */
km_pos_status km_pos_plan_bags(km_pos_cart *, uint64_t packed_units,
                              uint64_t units_per_bag, int64_t eco_cents_each,
                              unsigned *estimated_bags);
/* Select up to 48 printable ASCII characters. Empty restores the default. */
km_pos_status km_pos_store_header(km_pos_cart *, const char *header);
km_pos_status km_pos_discount(km_pos_cart *, int64_t cents);
km_pos_status km_pos_totals(const km_pos_cart *, km_pos_quote *);
km_pos_status km_pos_pay(km_pos_cart *, int64_t tendered, km_pos_tender, void *);
km_pos_status km_pos_receipt(const km_pos_cart *, char *, size_t capacity);
/* Dispatches printing before bag dispensing and retries just incomplete steps. */
km_pos_status km_pos_finish(km_pos_cart *, km_pos_print, km_pos_dispense, void *);

#ifdef __cplusplus
}
#endif

#endif
