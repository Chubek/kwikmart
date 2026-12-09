#include "kwik_hardware.h"
#include <string.h>

static int id_ok(const char *s) {
    size_t i;
    if (!s) return 0;
    for (i = 0; i < 64 && s[i]; ++i) {
        unsigned char c = (unsigned char)s[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.')) return 0;
    }
    return i > 0 && i < 64;
}

km_hw_status km_hw_validate_adapter(const km_hw_adapter_v1 *a) {
    if (!a) return KM_HW_INVALID;
    if (a->abi_version != KM_HW_ABI_V1 || a->struct_size < sizeof(*a)) return KM_HW_UNSUPPORTED;
    if (a->capabilities & ~(KM_HW_RFID | KM_HW_PRINT | KM_HW_DISPENSE)) return KM_HW_UNSUPPORTED;
    if (((a->capabilities & KM_HW_PRINT) && !a->print) ||
        ((a->capabilities & KM_HW_DISPENSE) && !a->dispense)) return KM_HW_INVALID;
    return KM_HW_OK;
}

int km_hw_valid_observation(const km_hw_rfid_observation *o) {
    return o && id_ok(o->store_id) && id_ok(o->lane_id) && id_ok(o->device_id) &&
           id_ok(o->tag_id) && o->observed_at_ms != 0;
}

km_hw_read_screen km_hw_screen_observation(const km_hw_rfid_observation *o,
    const char *store_id, const char *lane_id, const char *device_id,
    uint64_t now_ms, uint64_t max_age_ms, uint64_t max_future_skew_ms) {
    if (!km_hw_valid_observation(o) || !id_ok(store_id) || !id_ok(lane_id) ||
        !id_ok(device_id) || now_ms == 0) return KM_HW_READ_INVALID;
    if (strcmp(o->store_id, store_id) || strcmp(o->lane_id, lane_id) ||
        strcmp(o->device_id, device_id)) return KM_HW_READ_WRONG_SCOPE;
    /* Subtract only in the appropriate direction to avoid unsigned overflow. */
    if (o->observed_at_ms > now_ms) {
        if (o->observed_at_ms - now_ms > max_future_skew_ms) return KM_HW_READ_FUTURE;
    } else if (now_ms - o->observed_at_ms > max_age_ms) return KM_HW_READ_STALE;
    return KM_HW_READ_ACCEPT;
}

km_hw_status km_hw_print(const km_hw_adapter_v1 *a, const km_hw_print_job *j) {
    size_t i;
    km_hw_status s = km_hw_validate_adapter(a);
    if (s != KM_HW_OK) return s;
    if (!(a->capabilities & KM_HW_PRINT)) return KM_HW_UNSUPPORTED;
    if (!j || !id_ok(j->store_id) || !id_ok(j->lane_id) || !id_ok(j->device_id) ||
        !id_ok(j->job_id) || !j->receipt || !j->receipt_len || j->receipt_len > 4096) return KM_HW_INVALID;
    for (i = 0; i < j->receipt_len; ++i) {
        uint8_t c = j->receipt[i];
        if ((c < 32 || c > 126) && c != '\n' && c != '\r') return KM_HW_INVALID;
    }
    s = a->print(a->user, j);
    /* A malformed response after invocation cannot prove no effect occurred. */
    if (s != KM_HW_OK && s != KM_HW_UNAVAILABLE && s != KM_HW_UNCERTAIN) return KM_HW_UNCERTAIN;
    return s;
}

km_hw_dispense_result km_hw_dispense(const km_hw_adapter_v1 *a, const km_hw_dispense_job *j) {
    km_hw_dispense_result r = { km_hw_validate_adapter(a), 0 };
    if (r.status != KM_HW_OK) return r;
    if (!(a->capabilities & KM_HW_DISPENSE)) { r.status = KM_HW_UNSUPPORTED; return r; }
    if (!j || !id_ok(j->store_id) || !id_ok(j->lane_id) || !id_ok(j->device_id) ||
        !id_ok(j->job_id) || !j->count) { r.status = KM_HW_INVALID; return r; }
    r = a->dispense(a->user, j);
    if (r.confirmed > j->count ||
        (r.status == KM_HW_OK && r.confirmed != j->count) ||
        (r.status == KM_HW_PARTIAL && (r.confirmed == 0 || r.confirmed >= j->count)) ||
        (r.status == KM_HW_UNAVAILABLE && r.confirmed != 0) ||
        (r.status != KM_HW_OK && r.status != KM_HW_PARTIAL && r.status != KM_HW_UNAVAILABLE && r.status != KM_HW_UNCERTAIN)) {
        r.status = KM_HW_UNCERTAIN;
        r.confirmed = 0;
    }
    return r;
}
