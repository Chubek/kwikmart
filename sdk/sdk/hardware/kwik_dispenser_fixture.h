#ifndef KWIK_DISPENSER_FIXTURE_H
#define KWIK_DISPENSER_FIXTURE_H

#include "kwik_hardware.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Offline, single-threaded simulator for one store/lane/device. Serialize
 * all access. Connection changes preserve the ledger; destruction does not.
 * All returned adapter tables borrow the fixture until it is destroyed. */
typedef struct km_dispenser_fixture km_dispenser_fixture;

km_dispenser_fixture *km_dispenser_fixture_create(const char *store_id,
    const char *lane_id, const char *device_id);
void km_dispenser_fixture_destroy(km_dispenser_fixture *);
km_hw_adapter_v1 km_dispenser_fixture_adapter(km_dispenser_fixture *);

/* Trusted host setup only: mirror an already authorized, immutable intent.
 * Copies inputs. Zero count and count greater than entitlement are invalid.
 * Exact registration repeats are harmless; changed payloads are rejected.
 * UNAVAILABLE means allocation failed and nothing was registered. */
km_hw_status km_dispenser_fixture_authorize(km_dispenser_fixture *,
    const km_hw_dispense_job *, uint32_t entitlement);

typedef enum {
    KM_DISPENSER_COMPLETE = 0,
    KM_DISPENSER_JAM_BEFORE_FIRST,
    KM_DISPENSER_JAM_AFTER_ONE,
    KM_DISPENSER_LOST_ACK
} km_dispenser_fixture_mode;

/* Created connected, in COMPLETE mode. Mode applies to new executions only.
 * JAM_AFTER_ONE completes normally if exactly one bag was requested. */
void km_dispenser_fixture_set_connected(km_dispenser_fixture *, int connected);
km_hw_status km_dispenser_fixture_set_mode(km_dispenser_fixture *, km_dispenser_fixture_mode);
uint64_t km_dispenser_fixture_dispatches(const km_dispenser_fixture *);

typedef enum {
    KM_DISPENSER_EVIDENCE_INVALID = 0, /* Unregistered or conflicting intent. */
    KM_DISPENSER_EVIDENCE_OFFLINE,
    KM_DISPENSER_EVIDENCE_NOT_OBSERVED,
    KM_DISPENSER_EVIDENCE_FINAL
} km_dispenser_evidence_status;

typedef struct {
    km_dispenser_evidence_status status;
    uint32_t confirmed; /* Exact simulated delivery count only when FINAL. */
} km_dispenser_fixture_evidence;

/* Read-only simulated device readback; never retries or revises dispatch.
 * Correlate with the exact original intent and host-owned attempt ID. */
km_dispenser_fixture_evidence km_dispenser_fixture_readback(
    const km_dispenser_fixture *, const km_hw_dispense_job *);

#ifdef __cplusplus
}
#endif
#endif
