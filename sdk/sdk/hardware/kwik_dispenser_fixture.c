#include "kwik_dispenser_fixture.h"

#include <stdlib.h>
#include <string.h>

enum { ID_SIZE = 64 };

typedef struct intent {
    struct intent *next;
    char job_id[ID_SIZE];
    uint32_t entitlement, requested;
    int executed;
    uint32_t device_confirmed;
    km_hw_dispense_result response;
} intent;

struct km_dispenser_fixture {
    char store_id[ID_SIZE], lane_id[ID_SIZE], device_id[ID_SIZE];
    int connected;
    km_dispenser_fixture_mode mode;
    uint64_t dispatches;
    intent *jobs;
};

/* Same identifier grammar as the v1 wrapper, also needed by setup/readback. */
static int valid_id(const char *s) {
    size_t i;
    if (!s) return 0;
    for (i = 0; i < ID_SIZE && s[i]; ++i) {
        char c = s[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')) return 0;
    }
    return i > 0 && i < ID_SIZE;
}

static int scoped(const km_dispenser_fixture *f, const km_hw_dispense_job *j) {
    return f && j && valid_id(j->job_id) && j->count &&
        j->store_id && strcmp(f->store_id, j->store_id) == 0 &&
        j->lane_id && strcmp(f->lane_id, j->lane_id) == 0 &&
        j->device_id && strcmp(f->device_id, j->device_id) == 0;
}

static intent *find_job(const km_dispenser_fixture *f, const char *job_id) {
    intent *p;
    for (p = f->jobs; p; p = p->next) {
        if (strcmp(p->job_id, job_id) == 0) return p;
    }
    return NULL;
}

static intent *match_intent(const km_dispenser_fixture *f, const km_hw_dispense_job *j) {
    intent *p = scoped(f, j) ? find_job(f, j->job_id) : NULL;
    return p && p->requested == j->count ? p : NULL;
}

km_dispenser_fixture *km_dispenser_fixture_create(const char *store_id,
    const char *lane_id, const char *device_id) {
    km_dispenser_fixture *f;
    if (!valid_id(store_id) || !valid_id(lane_id) || !valid_id(device_id)) return NULL;
    f = malloc(sizeof(*f));
    if (!f) return NULL;
    *f = (km_dispenser_fixture){.connected = 1, .mode = KM_DISPENSER_COMPLETE};
    strcpy(f->store_id, store_id);
    strcpy(f->lane_id, lane_id);
    strcpy(f->device_id, device_id);
    return f;
}

void km_dispenser_fixture_destroy(km_dispenser_fixture *f) {
    if (!f) return;
    while (f->jobs) {
        intent *p = f->jobs;
        f->jobs = p->next;
        free(p);
    }
    free(f);
}

km_hw_status km_dispenser_fixture_authorize(km_dispenser_fixture *f,
    const km_hw_dispense_job *j, uint32_t entitlement) {
    intent *p;
    if (!scoped(f, j) || j->count > entitlement) return KM_HW_INVALID;
    p = find_job(f, j->job_id);
    if (p) {
        return p->requested == j->count && p->entitlement == entitlement
            ? KM_HW_OK : KM_HW_INVALID;
    }
    p = malloc(sizeof(*p));
    if (!p) return KM_HW_UNAVAILABLE;
    *p = (intent){.next = f->jobs, .entitlement = entitlement, .requested = j->count};
    strcpy(p->job_id, j->job_id);
    f->jobs = p;
    return KM_HW_OK;
}

static km_hw_dispense_result dispense(void *user, const km_hw_dispense_job *j) {
    km_dispenser_fixture *f = user;
    intent *p = match_intent(f, j);
    /* v1 accepts UNAVAILABLE, not INVALID, for callback refusals that
     * guarantee no effect from this invocation. */
    if (!p) return (km_hw_dispense_result){KM_HW_UNAVAILABLE, 0};
    if (p->executed) return p->response;
    if (!f->connected) return (km_hw_dispense_result){KM_HW_UNAVAILABLE, 0};

    ++f->dispatches;
    p->executed = 1;
    p->device_confirmed = p->requested;
    p->response = (km_hw_dispense_result){KM_HW_OK, p->requested};
    if (f->mode == KM_DISPENSER_JAM_BEFORE_FIRST) {
        p->device_confirmed = 0;
        p->response = (km_hw_dispense_result){KM_HW_UNAVAILABLE, 0};
    } else if (f->mode == KM_DISPENSER_JAM_AFTER_ONE && p->requested > 1) {
        p->device_confirmed = 1;
        p->response = (km_hw_dispense_result){KM_HW_PARTIAL, 1};
    } else if (f->mode == KM_DISPENSER_LOST_ACK) {
        p->response = (km_hw_dispense_result){KM_HW_UNCERTAIN, 0};
        f->connected = 0;
    }
    return p->response;
}

km_hw_adapter_v1 km_dispenser_fixture_adapter(km_dispenser_fixture *f) {
    return (km_hw_adapter_v1){KM_HW_ABI_V1, sizeof(km_hw_adapter_v1), KM_HW_DISPENSE,
        f, NULL, dispense};
}

void km_dispenser_fixture_set_connected(km_dispenser_fixture *f, int connected) {
    f->connected = !!connected;
}

km_hw_status km_dispenser_fixture_set_mode(km_dispenser_fixture *f, km_dispenser_fixture_mode mode) {
    switch (mode) {
    case KM_DISPENSER_COMPLETE:
    case KM_DISPENSER_JAM_BEFORE_FIRST:
    case KM_DISPENSER_JAM_AFTER_ONE:
    case KM_DISPENSER_LOST_ACK:
        f->mode = mode;
        return KM_HW_OK;
    }
    return KM_HW_INVALID;
}

uint64_t km_dispenser_fixture_dispatches(const km_dispenser_fixture *f) {
    return f->dispatches;
}

km_dispenser_fixture_evidence km_dispenser_fixture_readback(
    const km_dispenser_fixture *f, const km_hw_dispense_job *j) {
    const intent *p = match_intent(f, j);
    if (!p) return (km_dispenser_fixture_evidence){KM_DISPENSER_EVIDENCE_INVALID, 0};
    if (!f->connected) return (km_dispenser_fixture_evidence){KM_DISPENSER_EVIDENCE_OFFLINE, 0};
    if (!p->executed) return (km_dispenser_fixture_evidence){KM_DISPENSER_EVIDENCE_NOT_OBSERVED, 0};
    return (km_dispenser_fixture_evidence){KM_DISPENSER_EVIDENCE_FINAL, p->device_confirmed};
}
