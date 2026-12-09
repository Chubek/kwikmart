#include "kwik_pos.h"
#include <inttypes.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

enum { OPEN, PENDING, PAID };

static int ident(const char *s, size_t capacity) {
    size_t n = 0;
    if (!s || !*s) return 0;
    for (; s[n]; ++n) {
        char c = s[n];
        if (n + 1 >= capacity ||
            !((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.')) return 0;
    }
    return 1;
}

static int valid(const km_pos_cart *c) { return c && c->sale[0]; }

km_pos_status km_pos_init(km_pos_cart *c, const char *sale) {
    if (!c || !ident(sale, sizeof c->sale)) return KM_POS_INVALID;
    char sale_copy[sizeof c->sale];
    strcpy(sale_copy, sale);
    memset(c, 0, sizeof *c);
    strcpy(c->sale, sale_copy);
    return KM_POS_OK;
}

static km_pos_status scan(km_pos_cart *c, const char *sku, int64_t unit, size_t *at) {
    size_t i;
    for (i = 0; i < c->line_count; ++i)
        if (!strcmp(c->lines[i].sku, sku)) break;
    if (i < c->line_count) {
        if (c->lines[i].unit_cents != unit) return KM_POS_ALERT;
        if (c->lines[i].quantity == UINT_MAX) return KM_POS_LIMIT;
        ++c->lines[i].quantity;
    } else {
        if (i == KM_POS_MAX_LINES) return KM_POS_LIMIT;
        strcpy(c->lines[i].sku, sku);
        c->lines[i].unit_cents = unit;
        c->lines[i].quantity = 1;
        ++c->line_count;
    }
    if (at) *at = i;
    return KM_POS_OK;
}

km_pos_status km_pos_scan(km_pos_cart *c, const char *sku, int64_t unit) {
    if (!valid(c) || !ident(sku, sizeof c->lines[0].sku) || unit < 0) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    return scan(c, sku, unit, NULL);
}

km_pos_status km_pos_rfid(km_pos_cart *c, const char *tag, unsigned matches,
                         const char *sku, int64_t unit) {
    if (!valid(c) || !ident(tag, sizeof c->tags[0].id)) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    if (matches != 1) return KM_POS_ALERT;
    if (!ident(sku, sizeof c->lines[0].sku) || unit < 0) return KM_POS_INVALID;
    for (size_t i = 0; i < c->tag_count; ++i) {
        if (!strcmp(c->tags[i].id, tag)) {
            const km_pos_line *line = &c->lines[c->tags[i].line];
            return strcmp(sku, line->sku) || unit != line->unit_cents ? KM_POS_ALERT : KM_POS_DUPLICATE;
        }
    }
    if (c->tag_count == KM_POS_MAX_TAGS) return KM_POS_LIMIT;
    size_t i;
    km_pos_status r = scan(c, sku, unit, &i);
    if (r != KM_POS_OK) return r;
    c->tags[c->tag_count].line = i;
    strcpy(c->tags[c->tag_count++].id, tag);
    return KM_POS_OK;
}

km_pos_status km_pos_bags(km_pos_cart *c, unsigned bags, int64_t fee) {
    if (!valid(c) || bags > 32 || fee < 0) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    if (bags && fee > INT64_MAX / bags) return KM_POS_LIMIT;
    c->bags = bags;
    c->bag_unit_cents = fee;
    return KM_POS_OK;
}

km_pos_status km_pos_plan_bags(km_pos_cart *c, uint64_t units,
                              uint64_t capacity, int64_t fee, unsigned *estimated) {
    if (!valid(c) || !capacity || fee < 0) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    const uint64_t needed = units / capacity + (units % capacity != 0);
    if (needed > 32) return KM_POS_LIMIT;
    const km_pos_status r = km_pos_bags(c, (unsigned)needed, fee);
    if (r == KM_POS_OK && estimated) *estimated = (unsigned)needed;
    return r;
}

km_pos_status km_pos_store_header(km_pos_cart *c, const char *header) {
    if (!valid(c) || !header) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    size_t i = 0;
    for (; header[i]; ++i) {
        const unsigned char ch = (unsigned char)header[i];
        if (i >= sizeof c->store_header - 1 || ch < 0x20 || ch > 0x7e)
            return KM_POS_INVALID;
    }
    memmove(c->store_header, header, i + 1);
    return KM_POS_OK;
}

km_pos_status km_pos_totals(const km_pos_cart *c, km_pos_quote *out) {
    if (!valid(c) || !out) return KM_POS_INVALID;
    km_pos_quote q = {0, c->discount_cents, c->bag_unit_cents * c->bags, 0, c->bags};
    for (size_t i = 0; i < c->line_count; ++i) {
        const km_pos_line *line = &c->lines[i];
        if (line->unit_cents > (INT64_MAX - q.merchandise_cents) / line->quantity) return KM_POS_LIMIT;
        q.merchandise_cents += line->unit_cents * line->quantity;
    }
    if (q.discount_cents > q.merchandise_cents) return KM_POS_INVALID;
    int64_t net = q.merchandise_cents - q.discount_cents;
    if (q.bag_cents > INT64_MAX - net) return KM_POS_LIMIT;
    q.due_cents = net + q.bag_cents;
    *out = q;
    return KM_POS_OK;
}

km_pos_status km_pos_discount(km_pos_cart *c, int64_t cents) {
    if (!valid(c) || cents < 0) return KM_POS_INVALID;
    if (c->state != OPEN) return KM_POS_LOCKED;
    km_pos_quote q;
    km_pos_status r = km_pos_totals(c, &q);
    if (r != KM_POS_OK) return r;
    if (cents > q.merchandise_cents) return KM_POS_INVALID;
    c->discount_cents = cents;
    return KM_POS_OK;
}

km_pos_status km_pos_pay(km_pos_cart *c, int64_t tendered, km_pos_tender tender, void *ctx) {
    if (!valid(c)) return KM_POS_INVALID;
    if (c->state == PAID) return KM_POS_DUPLICATE;
    if (!c->line_count || !tender) return KM_POS_INVALID;
    if (c->state == PENDING && c->tendered_cents != tendered) return KM_POS_LOCKED;
    km_pos_quote q;
    km_pos_status r = km_pos_totals(c, &q);
    if (r != KM_POS_OK) return r;
    if (tendered < q.due_cents) return KM_POS_DECLINED;
    c->tendered_cents = tendered;
    c->state = PENDING;
    r = tender(ctx, c->sale, q.due_cents, tendered);
    if (r == KM_POS_OK) c->state = PAID;
    else if (r == KM_POS_DECLINED) c->state = OPEN; /* Definitive decline only. */
    else r = KM_POS_RETRY; /* An uncertain outcome must retry the same sale. */
    return r;
}

static int append(char **out, size_t *cap, const char *format, ...) {
    va_list ap;
    va_start(ap, format);
    int n = vsnprintf(*out, *cap, format, ap);
    va_end(ap);
    if (n < 0 || (size_t)n >= *cap) return 0;
    *out += n;
    *cap -= (size_t)n;
    return 1;
}

km_pos_status km_pos_receipt(const km_pos_cart *c, char *out, size_t capacity) {
    if (!valid(c) || !out || !capacity) return KM_POS_INVALID;
    *out = '\0';
    if (c->state != PAID) return KM_POS_LOCKED;
    km_pos_quote q;
    km_pos_status r = km_pos_totals(c, &q);
    if (r != KM_POS_OK) return r;
    char *p = out;
    size_t cap = capacity;
    if (!append(&p, &cap, "%s / Sale %s\n",
                c->store_header[0] ? c->store_header : "KwikMart", c->sale)) goto truncated;
    for (size_t i = 0; i < c->line_count; ++i) {
        const km_pos_line *l = &c->lines[i];
        if (!append(&p, &cap, "%u x %s @ %" PRId64 " cents\n",
                    l->quantity, l->sku, l->unit_cents)) goto truncated;
    }
    if (!append(&p, &cap,
                "Items: %" PRId64 "\nDiscount: %" PRId64 "\nBags: %u (%" PRId64 " cents)\n"
                "Total: %" PRId64 " cents\nTendered: %" PRId64 " cents\nChange: %" PRId64 " cents\n",
                q.merchandise_cents, q.discount_cents, q.bags, q.bag_cents,
                q.due_cents, c->tendered_cents, c->tendered_cents - q.due_cents)) goto truncated;
    return KM_POS_OK;
truncated:
    *out = '\0';
    return KM_POS_LIMIT;
}

km_pos_status km_pos_finish(km_pos_cart *c, km_pos_print printer, km_pos_dispense dispenser, void *ctx) {
    if (!valid(c)) return KM_POS_INVALID;
    if (c->state != PAID) return KM_POS_LOCKED;
    if ((!c->printed && !printer) || (!c->dispensed && c->bags && !dispenser)) return KM_POS_INVALID;
    if (!c->printed) {
        char receipt[KM_POS_RECEIPT_BYTES];
        km_pos_status r = km_pos_receipt(c, receipt, sizeof receipt);
        if (r != KM_POS_OK) return r;
        if (printer(ctx, c->sale, receipt) != KM_POS_OK) return KM_POS_IO;
        c->printed = 1;
    }
    if (!c->dispensed) {
        if (c->bags && dispenser(ctx, c->sale, c->bags) != KM_POS_OK) return KM_POS_IO;
        c->dispensed = 1;
    }
    return KM_POS_OK;
}
