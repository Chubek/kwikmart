#include "kwikmart_plugin.h"
#include <assert.h>

static kwm_status handler(void *user, const uint8_t *req, size_t n,
                          uint8_t *out, size_t cap, size_t *written) {
    unsigned *calls = user;
    ++*calls;
    if (n != 1 || cap < 1) return KWM_NO_SPACE;
    out[0] = req[0];
    *written = 1;
    return KWM_OK;
}
static kwm_status broken(void *user, const uint8_t *req, size_t n,
                         uint8_t *out, size_t cap, size_t *written) {
    (void)user; (void)req; (void)n; (void)out;
    *written = cap + 1;
    return KWM_OK;
}

int main(void) {
    unsigned calls = 0;
    kwm_plugin_v1 p = {KWM_PLUGIN_ABI_V1, sizeof p, KWM_READ, "kwm.fixture", &calls, handler};
    uint8_t req = 42, out = 0;
    size_t n = 0;
    assert(kwm_dispatch_v1(&p, KWM_READ, KWM_READ, &req, 1, &out, 1, &n) == KWM_OK);
    assert(n == 1 && out == 42 && calls == 1);
    assert(kwm_dispatch_v1(&p, 0, KWM_READ, &req, 1, &out, 1, &n) == KWM_DENIED);
    assert(kwm_dispatch_v1(&p, KWM_PLAN, KWM_PLAN, &req, 1, &out, 1, &n) == KWM_DENIED);
    assert(kwm_dispatch_v1(&p, KWM_READ, KWM_READ, &req, 1, NULL, 0, &n) == KWM_NO_SPACE);
    assert(n == 0 && calls == 2);
    p.struct_size = 8;
    assert(kwm_dispatch_v1(&p, KWM_READ, KWM_READ, &req, 1, &out, 1, &n) == KWM_ABI_MISMATCH);
    p.struct_size = sizeof p;
    p.handle = broken;
    assert(kwm_dispatch_v1(&p, KWM_READ, KWM_READ, &req, 1, &out, 1, &n) == KWM_PLUGIN_ERROR);
    assert(n == 0);
}
