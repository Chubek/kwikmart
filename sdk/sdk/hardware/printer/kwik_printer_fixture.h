#ifndef KWIK_PRINTER_FIXTURE_H
#define KWIK_PRINTER_FIXTURE_H

#include "../kwik_hardware.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct km_printer_fixture km_printer_fixture;
enum { KM_PRINTER_FIXTURE_CAPACITY = 16 };

typedef enum {
    KM_PRINTER_ACK,
    KM_PRINTER_OFFLINE_BEFORE_DISPATCH,
    KM_PRINTER_LOST_ACK
} km_printer_fixture_reply;

typedef struct {
    size_t dispatches;
    size_t printed;
    const uint8_t *last_receipt; /* Simulated paper, not protocol bytes. */
    size_t last_receipt_len;
} km_printer_fixture_paper;

/* Single-threaded, in-memory fixture. Creation can fail (NULL). */
km_printer_fixture *km_printer_fixture_create(void);
void km_printer_fixture_destroy(km_printer_fixture *fixture);
/* Submit jobs through km_hw_print while the fixture is alive. */
km_hw_adapter_v1 km_printer_fixture_adapter(km_printer_fixture *fixture);
/* One-shot reply for the next eligible attempt; defaults back to ACK. */
void km_printer_fixture_next_reply(km_printer_fixture *fixture,
                                  km_printer_fixture_reply reply);
/* Borrowed paper bytes (not NUL-terminated), valid until next print or destroy. */
km_printer_fixture_paper km_printer_fixture_inspect(const km_printer_fixture *fixture);

#ifdef __cplusplus
}
#endif
#endif
