#ifndef KWIKMART_PLUGIN_H
#define KWIKMART_PLUGIN_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { KWM_PLUGIN_ABI_V1 = 1, KWM_MAX_PAYLOAD = 65536 };
typedef enum {
    KWM_OK = 0, KWM_INVALID, KWM_ABI_MISMATCH, KWM_DENIED, KWM_NO_SPACE, KWM_PLUGIN_ERROR
} kwm_status;

#define KWM_READ   UINT32_C(1)
#define KWM_PLAN   UINT32_C(2)

typedef kwm_status (*kwm_handle_v1)(void *user, const uint8_t *request, size_t request_len,
                                   uint8_t *response, size_t response_cap, size_t *written);
typedef struct {
    uint32_t abi_version, struct_size, capabilities;
    const char *plugin_id; /* NUL-terminated static ID, <=63 ASCII characters. */
    void *user;
    kwm_handle_v1 handle;
} kwm_plugin_v1;

/* Trusted in-process extensions only. Host owns both buffers and observed
 * lengths. Calls grant exactly READ or PLAN, not payment/stock mutations. */
kwm_status kwm_dispatch_v1(const kwm_plugin_v1 *, uint32_t host_grant, uint32_t operation,
                           const uint8_t *request, size_t request_len,
                           uint8_t *response, size_t response_cap, size_t *written);

#ifdef __cplusplus
}
#endif
#endif
