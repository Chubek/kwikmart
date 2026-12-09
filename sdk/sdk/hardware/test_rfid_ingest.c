#include "kwik_rfid_ingest.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    km_rfid_basket basket;
    km_rfid_binding binding;
    km_hw_rfid_observation obs;
    km_rfid_mapping mapping;
    const char *captured;
    int source_token, other_token;
    unsigned matches, lookups;
} fixture;

static unsigned resolve_fake(void *ctx, const char *store_id, const char *tag_id,
                             km_rfid_mapping *mapping) {
    fixture *f = ctx;
    assert(!strcmp(store_id, "store") && !strcmp(tag_id, f->obs.tag_id));
    ++f->lookups;
    if (f->matches == 1) *mapping = f->mapping;
    return f->matches;
}

static void init(fixture *f) {
    *f = (fixture){0};
    f->binding = (km_rfid_binding){&f->source_token, "store", "lane", "reader", KM_HW_RFID};
    f->obs = (km_hw_rfid_observation){"store", "lane", "reader", "tag-1", 165};
    f->mapping = (km_rfid_mapping){"apple", 199};
    f->matches = 1;
    f->captured = "sale-1";
    assert(km_rfid_open(&f->basket, "store", "lane", f->captured, 100));
}

static km_rfid_result ingest_from(fixture *f, const km_rfid_binding *binding,
                                  const void *source, uint64_t now_ms) {
    return km_rfid_ingest(&f->basket, binding, source, f->captured, &f->obs,
                          now_ms, 40, 5, resolve_fake, f);
}

static km_rfid_result ingest(fixture *f) {
    return ingest_from(f, &f->binding, &f->source_token, 170);
}

static void unkeyed(km_rfid_result r, km_rfid_status expected) {
    assert(r.status == expected);
    assert(!r.store_id[0] && !r.lane_id[0] && !r.basket_id[0] && !r.tag_id[0]);
    assert(!r.mapping.sku[0]);
}

static void keyed(fixture *f, km_rfid_result r, km_rfid_status expected) {
    assert(r.status == expected);
    assert(!strcmp(r.basket_id, f->captured) && !strcmp(r.tag_id, f->obs.tag_id));
    assert(!strcmp(r.store_id, "store") && !strcmp(r.lane_id, "lane"));
    if (expected != KM_RFID_ACCEPTED) assert(!r.mapping.sku[0]);
}

static void source_scope_and_clock(void) {
    fixture f;
    init(&f);
    unkeyed(ingest_from(&f, NULL, &f.source_token, 170), KM_RFID_ATTEND_SOURCE);
    unkeyed(ingest_from(&f, &f.binding, NULL, 170), KM_RFID_ATTEND_SOURCE);
    /* Claims match the grant, but this frame came from a different transport. */
    unkeyed(ingest_from(&f, &f.binding, &f.other_token, 170), KM_RFID_ATTEND_SOURCE);
    f.binding.capabilities = KM_HW_PRINT;
    unkeyed(ingest(&f), KM_RFID_ATTEND_SOURCE);
    f.binding.capabilities = KM_HW_RFID;
    f.binding.device_id = NULL;
    unkeyed(ingest(&f), KM_RFID_ATTEND_SOURCE);
    f.binding.device_id = "reader";
    f.obs.device_id = "other";
    unkeyed(ingest(&f), KM_RFID_ATTEND_SCOPE);
    f.obs.device_id = "reader";
    f.obs.lane_id = "lane-2";
    unkeyed(ingest(&f), KM_RFID_ATTEND_SCOPE);
    /* Even a valid adjacent-lane grant matching the frame can't feed this lane. */
    f.binding.lane_id = "lane-2";
    unkeyed(ingest(&f), KM_RFID_ATTEND_SCOPE);
    f.binding.lane_id = f.obs.lane_id = "lane";
    f.obs.store_id = f.binding.store_id = "store-2";
    unkeyed(ingest(&f), KM_RFID_ATTEND_SCOPE);
    f.obs.store_id = f.binding.store_id = "store";
    f.obs.observed_at_ms = 129;
    unkeyed(ingest(&f), KM_RFID_ATTEND_STALE);
    f.obs.observed_at_ms = 176;
    unkeyed(ingest(&f), KM_RFID_ATTEND_FUTURE);
    f.obs.observed_at_ms = 99;
    unkeyed(ingest_from(&f, &f.binding, &f.source_token, 99), KM_RFID_ATTEND_INVALID);
    unkeyed(ingest_from(&f, &f.binding, &f.source_token, 0), KM_RFID_ATTEND_INVALID);
    f.obs.observed_at_ms = 0;
    unkeyed(ingest(&f), KM_RFID_ATTEND_INVALID);
    f.obs.observed_at_ms = 165;
    char tag[KM_RFID_TAG_BYTES + 1];
    memset(tag, 'T', sizeof tag - 1);
    tag[sizeof tag - 1] = '\0';
    f.obs.tag_id = tag;
    unkeyed(ingest(&f), KM_RFID_ATTEND_INVALID); /* HW-valid, too long for POS. */
    assert(f.lookups == 0 && f.basket.count == 0);
    tag[sizeof tag - 2] = '\0';
    f.obs.observed_at_ms = 130;
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED); /* age exactly 40 */
    f.obs.tag_id = "tag-2";
    f.obs.observed_at_ms = 175;
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED); /* future skew exactly 5 */
}

static void duplicate_and_conflict(void) {
    fixture f;
    init(&f);
    char tag[] = "tag-1";
    f.obs.tag_id = tag;
    km_rfid_result accepted = ingest(&f);
    keyed(&f, accepted, KM_RFID_ACCEPTED);
    assert(!strcmp(accepted.mapping.sku, "apple") && accepted.mapping.unit_cents == 199);
    tag[4] = '2';
    assert(!strcmp(accepted.tag_id, "tag-1")); /* No borrowed frame buffers. */
    f.obs.tag_id = "tag-1";
    f.binding.device_id = f.obs.device_id = "reader-2";
    f.binding.source = &f.other_token;
    keyed(&f, ingest_from(&f, &f.binding, &f.other_token, 170), KM_RFID_DUPLICATE);
    assert(f.lookups == 2 && f.basket.count == 1);
    strcpy(f.mapping.sku, "pear");
    keyed(&f, ingest_from(&f, &f.binding, &f.other_token, 170), KM_RFID_ATTEND_CONFLICT);
    strcpy(f.mapping.sku, "apple");
    keyed(&f, ingest_from(&f, &f.binding, &f.other_token, 170), KM_RFID_ATTEND_CONFLICT);
    assert(f.lookups == 3 && f.basket.count == 1);

    f.binding.source = &f.source_token;
    f.obs.tag_id = "tag-2";
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED);
    ++f.mapping.unit_cents;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_CONFLICT);
    f.obs.tag_id = "tag-3";
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED);
    f.matches = 0;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_UNMAPPED);
    f.matches = 1;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_UNMAPPED);
}

static void catalog_and_capacity(void) {
    fixture f;
    init(&f);
    f.matches = 2;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_AMBIGUOUS);
    f.matches = 1;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_AMBIGUOUS);
    f.obs.tag_id = "tag-2";
    memset(f.mapping.sku, 'a', sizeof f.mapping.sku);
    keyed(&f, ingest(&f), KM_RFID_ATTEND_MAPPING);
    f.obs.tag_id = "tag-3";
    strcpy(f.mapping.sku, "apple");
    f.mapping.unit_cents = -1;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_MAPPING);
    assert(f.lookups == 3);

    init(&f);
    char tag[KM_RFID_TAG_BYTES];
    f.obs.tag_id = tag;
    for (unsigned i = 0; i < KM_POS_MAX_TAGS; ++i) {
        snprintf(tag, sizeof tag, "tag-%u", i);
        keyed(&f, ingest(&f), KM_RFID_ACCEPTED);
    }
    f.obs.tag_id = "extra";
    keyed(&f, ingest(&f), KM_RFID_ATTEND_LIMIT);
    assert(f.lookups == KM_POS_MAX_TAGS && f.basket.count == KM_POS_MAX_TAGS);
    f.obs.tag_id = "tag-0";
    keyed(&f, ingest(&f), KM_RFID_DUPLICATE);
    ++f.mapping.unit_cents;
    keyed(&f, ingest(&f), KM_RFID_ATTEND_CONFLICT);
}

static void rollover(void) {
    fixture f;
    init(&f);
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED);
    assert(!km_rfid_open(&f.basket, "store", "lane", "sale-1", 166));
    assert(!km_rfid_open(&f.basket, "store", "lane-2", "sale-2", 166));
    assert(!km_rfid_open(&f.basket, "store", "lane", "sale-2", 99));
    assert(f.basket.count == 1);
    assert(km_rfid_open(&f.basket, "store", "lane", "sale-2", 166));
    /* Delayed frame carrying the previous ingress stamp, despite fresh time. */
    f.obs.observed_at_ms = 173;
    unkeyed(ingest(&f), KM_RFID_ATTEND_BASKET);
    f.captured = NULL;
    unkeyed(ingest(&f), KM_RFID_ATTEND_BASKET);
    f.captured = "sale-2";
    f.obs.observed_at_ms = 165;
    unkeyed(ingest(&f), KM_RFID_ATTEND_BASKET);
    /* A reader with +5 ms skew could have read this on the rollover tick. */
    f.obs.observed_at_ms = 171;
    unkeyed(ingest(&f), KM_RFID_ATTEND_BASKET);
    assert(f.lookups == 1 && f.basket.count == 0);
    f.obs.observed_at_ms = 172;
    keyed(&f, ingest(&f), KM_RFID_ACCEPTED); /* Same tag, confirmed new observation window. */
    f.basket = (km_rfid_basket){0};
    unkeyed(ingest(&f), KM_RFID_ATTEND_BASKET);
}

int main(void) {
    source_scope_and_clock();
    duplicate_and_conflict();
    catalog_and_capacity();
    rollover();
    return 0;
}
