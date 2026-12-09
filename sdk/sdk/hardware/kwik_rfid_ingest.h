#ifndef KWIK_RFID_INGEST_H
#define KWIK_RFID_INGEST_H

#include "kwik_hardware.h"
#include "../pos/kwik_pos.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Host-side reference module, not a transport or an adapter ABI. */
enum {
    KM_RFID_SCOPE_BYTES = 64,
    KM_RFID_BASKET_BYTES = sizeof(((km_pos_cart *)0)->sale),
    KM_RFID_TAG_BYTES = sizeof(((km_pos_cart *)0)->tags[0].id),
    KM_RFID_SKU_BYTES = sizeof(((km_pos_line *)0)->sku)
};

typedef struct {
    /* Host-owned connection-instance token and current grant. Neither may
     * come from a reader frame. A missing grant denies by default. */
    const void *source;
    const char *store_id, *lane_id, *device_id;
    uint32_t capabilities;
} km_rfid_binding;

typedef struct {
    char sku[KM_RFID_SKU_BYTES];
    int64_t unit_cents;
} km_rfid_mapping;

/* Resolve in the trusted store catalog. Return match count (exactly one is
 * required); on lookup failure return zero. Write the mapping only for one
 * match. Do not retain arguments or re-enter ingestion from this callback. */
typedef unsigned (*km_rfid_resolve)(void *, const char *store_id,
                                    const char *tag_id, km_rfid_mapping *);

typedef enum {
    KM_RFID_ATTEND_INVALID = 0,
    KM_RFID_ACCEPTED, KM_RFID_DUPLICATE,
    KM_RFID_ATTEND_SOURCE, KM_RFID_ATTEND_SCOPE,
    KM_RFID_ATTEND_STALE, KM_RFID_ATTEND_FUTURE, KM_RFID_ATTEND_BASKET,
    KM_RFID_ATTEND_UNMAPPED, KM_RFID_ATTEND_AMBIGUOUS, KM_RFID_ATTEND_MAPPING,
    KM_RFID_ATTEND_CONFLICT, KM_RFID_ATTEND_LIMIT
} km_rfid_status;

typedef struct {
    km_rfid_status status;
    /* ACCEPTED, DUPLICATE, UNMAPPED, AMBIGUOUS, MAPPING, CONFLICT and LIMIT
     * carry a verified scope and basket/tag key. Other statuses leave the
     * key empty. Only ACCEPTED carries a candidate mapping. */
    char store_id[KM_RFID_SCOPE_BYTES], lane_id[KM_RFID_SCOPE_BYTES];
    char basket_id[KM_RFID_BASKET_BYTES], tag_id[KM_RFID_TAG_BYTES];
    km_rfid_mapping mapping;
} km_rfid_result;

typedef struct {
    /* Host allocates and zero-initializes; treat all fields as private. */
    char store_id[KM_RFID_SCOPE_BYTES], lane_id[KM_RFID_SCOPE_BYTES];
    char basket_id[KM_RFID_BASKET_BYTES];
    uint64_t opened_at_ms;
    size_t count;
    struct {
        char tag_id[KM_RFID_TAG_BYTES];
        km_rfid_mapping mapping;
        km_rfid_status review; /* Zero until unresolved catalog exception. */
    } entries[KM_POS_MAX_TAGS];
} km_rfid_basket;

/* Start/replace a lane's active basket with a never-reused host POS sale ID.
 * Returns 1 on success. A rejected call leaves the current basket unchanged.
 * At close (without immediate rollover), zero the state to deny reads. */
int km_rfid_open(km_rfid_basket *, const char *store_id, const char *lane_id,
                 const char *basket_id, uint64_t opened_at_ms);

/* source is attached by the authenticated/configured transport. The host
 * stamps captured_basket_id at ingress, before application buffering; never
 * derive either value from the frame or stamp a delayed read at dequeue.
 * now_ms is trusted Unix time (zero if unsynchronized). Calls and lifecycle
 * changes must be serialized. Returned strings are owned by the result. */
km_rfid_result km_rfid_ingest(km_rfid_basket *, const km_rfid_binding *,
    const void *source, const char *captured_basket_id,
    const km_hw_rfid_observation *, uint64_t now_ms, uint64_t max_age_ms,
    uint64_t max_future_skew_ms, km_rfid_resolve, void *catalog);

#ifdef __cplusplus
}
#endif
#endif
