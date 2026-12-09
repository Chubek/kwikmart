#include "kwik_rfid_ingest.h"
#include <string.h>

static int ident(const char *s, size_t capacity) {
    if (!s || !*s) return 0;
    for (size_t i = 0; i < capacity; ++i) {
        char c = s[i];
        if (!c) return 1;
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')) return 0;
    }
    return 0;
}

int km_rfid_open(km_rfid_basket *b, const char *store_id, const char *lane_id,
                 const char *basket_id, uint64_t opened_at_ms) {
    if (!b || !opened_at_ms || !ident(store_id, KM_RFID_SCOPE_BYTES) ||
        !ident(lane_id, KM_RFID_SCOPE_BYTES) || !ident(basket_id, KM_RFID_BASKET_BYTES)) return 0;
    if (b->opened_at_ms && (strcmp(store_id, b->store_id) || strcmp(lane_id, b->lane_id) ||
        !strcmp(basket_id, b->basket_id) || opened_at_ms < b->opened_at_ms)) return 0;
    km_rfid_basket next = {0};
    strcpy(next.store_id, store_id);
    strcpy(next.lane_id, lane_id);
    strcpy(next.basket_id, basket_id);
    next.opened_at_ms = opened_at_ms;
    *b = next;
    return 1;
}

km_rfid_result km_rfid_ingest(km_rfid_basket *b, const km_rfid_binding *binding,
    const void *source, const char *captured_basket_id,
    const km_hw_rfid_observation *o, uint64_t now_ms, uint64_t max_age_ms,
    uint64_t max_future_skew_ms, km_rfid_resolve resolve, void *catalog) {
    km_rfid_result r = {0};
    if (!source || !binding || source != binding->source || !(binding->capabilities & KM_HW_RFID)) {
        r.status = KM_RFID_ATTEND_SOURCE;
        return r;
    }
    if (!b || !b->opened_at_ms || !ident(captured_basket_id, KM_RFID_BASKET_BYTES) ||
        strcmp(captured_basket_id, b->basket_id)) {
        r.status = KM_RFID_ATTEND_BASKET;
        return r;
    }
    if (!ident(binding->store_id, KM_RFID_SCOPE_BYTES) || !ident(binding->lane_id, KM_RFID_SCOPE_BYTES) ||
        !ident(binding->device_id, KM_RFID_SCOPE_BYTES)) {
        r.status = KM_RFID_ATTEND_SOURCE;
        return r;
    }
    if (strcmp(binding->store_id, b->store_id) || strcmp(binding->lane_id, b->lane_id)) {
        r.status = KM_RFID_ATTEND_SCOPE;
        return r;
    }
    switch (km_hw_screen_observation(o, binding->store_id, binding->lane_id, binding->device_id,
                                     now_ms, max_age_ms, max_future_skew_ms)) {
    case KM_HW_READ_WRONG_SCOPE: r.status = KM_RFID_ATTEND_SCOPE; return r;
    case KM_HW_READ_STALE: r.status = KM_RFID_ATTEND_STALE; return r;
    case KM_HW_READ_FUTURE: r.status = KM_RFID_ATTEND_FUTURE; return r;
    case KM_HW_READ_ACCEPT: break;
    default: return r;
    }
    if (now_ms < b->opened_at_ms || !ident(o->tag_id, KM_RFID_TAG_BYTES) || !resolve) return r;
    /* Even a fresh read near the boundary could precede basket open if the
     * reader clock is ahead. Reject that interval rather than guessing. */
    if (o->observed_at_ms <= b->opened_at_ms ||
        o->observed_at_ms - b->opened_at_ms <= max_future_skew_ms) {
        r.status = KM_RFID_ATTEND_BASKET;
        return r;
    }
    strcpy(r.store_id, b->store_id);
    strcpy(r.lane_id, b->lane_id);
    strcpy(r.basket_id, b->basket_id);
    strcpy(r.tag_id, o->tag_id);

    size_t i = 0;
    while (i < b->count && strcmp(b->entries[i].tag_id, r.tag_id)) ++i;
    int seen = i < b->count;
    if (!seen && b->count == KM_POS_MAX_TAGS) {
        r.status = KM_RFID_ATTEND_LIMIT;
        return r;
    }
    if (seen && b->entries[i].review) {
        r.status = b->entries[i].review;
        return r;
    }

    km_rfid_mapping m = {{0}, -1};
    unsigned matches = resolve(catalog, r.store_id, r.tag_id, &m);
    if (matches == 0) r.status = KM_RFID_ATTEND_UNMAPPED;
    else if (matches != 1) r.status = KM_RFID_ATTEND_AMBIGUOUS;
    else if (!ident(m.sku, sizeof m.sku) || m.unit_cents < 0) r.status = KM_RFID_ATTEND_MAPPING;
    else if (!seen) r.status = KM_RFID_ACCEPTED;
    else if (strcmp(m.sku, b->entries[i].mapping.sku) || m.unit_cents != b->entries[i].mapping.unit_cents)
        r.status = KM_RFID_ATTEND_CONFLICT;
    else r.status = KM_RFID_DUPLICATE;

    if (!seen) {
        strcpy(b->entries[i].tag_id, r.tag_id);
        ++b->count;
    }
    if (r.status == KM_RFID_ACCEPTED) {
        strcpy(r.mapping.sku, m.sku);
        r.mapping.unit_cents = m.unit_cents;
        b->entries[i].mapping = r.mapping;
    } else if (r.status != KM_RFID_DUPLICATE) {
        b->entries[i].review = r.status;
    }
    return r;
}
