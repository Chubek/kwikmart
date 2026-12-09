#include "kwikmart_plugin.h"

static int id_good(const char *id) {
    if (!id) return 0;
    for (size_t i = 0; i < 64; ++i) {
        const unsigned char c = (unsigned char)id[i];
        if (!c) return i != 0;
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || (i != 0 && (c == '.' || c == '_' || c == '-')))
            continue;
        return 0;
    }
    return 0;
}

kwm_status kwm_dispatch_v1(const kwm_plugin_v1 *plugin, uint32_t host_grant, uint32_t operation,
                           const uint8_t *request, size_t request_len,
                           uint8_t *response, size_t response_cap, size_t *written) {
    if (!written) return KWM_INVALID;
    *written = 0;
    if (!plugin || (request_len && !request) || (response_cap && !response) ||
        request_len > KWM_MAX_PAYLOAD || response_cap > KWM_MAX_PAYLOAD ||
        (operation != KWM_READ && operation != KWM_PLAN))
        return KWM_INVALID;
    if (plugin->abi_version != KWM_PLUGIN_ABI_V1 || plugin->struct_size < sizeof *plugin)
        return KWM_ABI_MISMATCH;
    if (!plugin->handle || !id_good(plugin->plugin_id) ||
        plugin->capabilities & ~(KWM_READ | KWM_PLAN)) return KWM_INVALID;
    if ((operation & plugin->capabilities & host_grant) != operation) return KWM_DENIED;
    size_t produced = 0;
    const kwm_status status = plugin->handle(plugin->user, request, request_len,
                                              response, response_cap, &produced);
    if (status == KWM_NO_SPACE) return status;
    if (status != KWM_OK || produced > response_cap) return KWM_PLUGIN_ERROR;
    *written = produced;
    return KWM_OK;
}
