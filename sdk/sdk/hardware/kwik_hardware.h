#ifndef KWIK_HARDWARE_H
#define KWIK_HARDWARE_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Trusted, in-process C adapters. The host owns all buffers and persistence. */
enum { KM_HW_ABI_V1 = 1 };
#define KM_HW_RFID UINT32_C(1)
#define KM_HW_PRINT UINT32_C(2)
#define KM_HW_DISPENSE UINT32_C(4)

typedef enum {
    KM_HW_OK = 0, KM_HW_INVALID, KM_HW_UNSUPPORTED, KM_HW_UNAVAILABLE,
    /* Effect may have happened. Reconcile; do not blindly repeat it. */
    KM_HW_UNCERTAIN, KM_HW_PARTIAL
} km_hw_status;

typedef struct {
    const char *store_id, *lane_id, *device_id;
    const char *tag_id; /* Observation only: not a sale or identification. */
    uint64_t observed_at_ms; /* Unix milliseconds, supplied by adapter. */
} km_hw_rfid_observation;

typedef struct {
    const char *store_id, *lane_id, *device_id, *job_id;
    const uint8_t *receipt;
    size_t receipt_len; /* Plain text bytes, not device commands. */
} km_hw_print_job;

typedef struct {
    const char *store_id, *lane_id, *device_id, *job_id;
    uint32_t count;
} km_hw_dispense_job;

typedef struct {
    km_hw_status status;
    uint32_t confirmed; /* Physically acknowledged bags, never an estimate. */
} km_hw_dispense_result;

/* Calls are synchronous. Pointers are borrowed only for the call; adapters
 * must copy data they retain. An adapter may block; no timeout is enforced.
 * Host authorizes and scopes each call. Callbacks do not authorize a sale.
 * Adapter job IDs must be deduplicated durably where supported; otherwise an
 * ambiguous outcome requires human reconciliation, not automatic replay.
 * RFID data is delivered separately to the host via its own ingestion path.
 */
typedef struct {
    uint32_t abi_version, struct_size, capabilities;
    void *user;
    km_hw_status (*print)(void *, const km_hw_print_job *);
    km_hw_dispense_result (*dispense)(void *, const km_hw_dispense_job *);
} km_hw_adapter_v1;

/* Verify the full v1 table before use. Unknown capabilities are rejected. */
km_hw_status km_hw_validate_adapter(const km_hw_adapter_v1 *adapter);
/* These helpers validate input and result, but do not grant authorization,
 * schedule, persist, enforce timeouts, retry, or reconcile device effects. */
km_hw_status km_hw_print(const km_hw_adapter_v1 *, const km_hw_print_job *);
km_hw_dispense_result km_hw_dispense(const km_hw_adapter_v1 *, const km_hw_dispense_job *);
int km_hw_valid_observation(const km_hw_rfid_observation *);

/* Compare an observation with the host's trusted scope and clock. This does
 * not authenticate the adapter or deduplicate tags. The host must route every
 * non-ACCEPT result to its own exception policy, not silently sell the tag. */
typedef enum {
    KM_HW_READ_ACCEPT = 0, KM_HW_READ_INVALID, KM_HW_READ_WRONG_SCOPE,
    KM_HW_READ_STALE, KM_HW_READ_FUTURE
} km_hw_read_screen;
km_hw_read_screen km_hw_screen_observation(const km_hw_rfid_observation *,
    const char *store_id, const char *lane_id, const char *device_id,
    uint64_t now_ms, uint64_t max_age_ms, uint64_t max_future_skew_ms);

#ifdef __cplusplus
}
#endif
#endif
