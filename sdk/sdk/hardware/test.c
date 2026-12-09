#include "kwik_hardware.h"
#include <assert.h>
#include <string.h>

typedef struct { int calls; km_hw_status status; uint32_t confirmed; } fake;
static km_hw_status print_fake(void *p, const km_hw_print_job *j) {
    fake *f = p; (void)j; ++f->calls; return f->status;
}
static km_hw_dispense_result dispense_fake(void *p, const km_hw_dispense_job *j) {
    fake *f = p; km_hw_dispense_result r = {f->status, f->confirmed};
    (void)j; ++f->calls; return r;
}
int main(void) {
    fake f = {0, KM_HW_OK, 2};
    km_hw_adapter_v1 a = {KM_HW_ABI_V1, sizeof(a), KM_HW_PRINT | KM_HW_DISPENSE, &f, print_fake, dispense_fake};
    const uint8_t text[] = "Receipt\n";
    km_hw_print_job p = {"store", "lane", "printer", "print-1", text, sizeof(text)-1};
    km_hw_dispense_job d = {"store", "lane", "bags", "dispense-1", 2};
    km_hw_rfid_observation o = {"store", "lane", "reader", "tag-1", 1};
    km_hw_dispense_result r;
    assert(km_hw_valid_observation(&o));
    o.lane_id = ""; assert(!km_hw_valid_observation(&o));
    o.lane_id = "lane";
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 11, 10, 0) == KM_HW_READ_ACCEPT);
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 12, 10, 0) == KM_HW_READ_STALE);
    assert(km_hw_screen_observation(&o, "store", "other", "reader", 1, 0, 0) == KM_HW_READ_WRONG_SCOPE);
    assert(km_hw_screen_observation(&o, "other", "lane", "reader", 1, 0, 0) == KM_HW_READ_WRONG_SCOPE);
    assert(km_hw_screen_observation(&o, "store", "lane", "other", 1, 0, 0) == KM_HW_READ_WRONG_SCOPE);
    o.observed_at_ms = 12;
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 10, 0, 2) == KM_HW_READ_ACCEPT);
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 10, 0, 1) == KM_HW_READ_FUTURE);
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 0, 0, 1) == KM_HW_READ_INVALID);
    o.observed_at_ms = UINT64_MAX;
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", 1, 0, 1) == KM_HW_READ_FUTURE);
    o.observed_at_ms = 1;
    assert(km_hw_screen_observation(&o, "store", "lane", "reader", UINT64_MAX, 1, 0) == KM_HW_READ_STALE);
    assert(km_hw_validate_adapter(&a) == KM_HW_OK);
    a.abi_version = 2; assert(km_hw_print(&a, &p) == KM_HW_UNSUPPORTED); a.abi_version = 1;
    a.struct_size = 0; assert(km_hw_validate_adapter(&a) == KM_HW_UNSUPPORTED); a.struct_size = sizeof(a);
    assert(km_hw_print(&a, &p) == KM_HW_OK && f.calls == 1);
    p.receipt = (const uint8_t *)"\033x"; p.receipt_len = 2;
    assert(km_hw_print(&a, &p) == KM_HW_INVALID && f.calls == 1);
    f.status = KM_HW_UNCERTAIN; p.receipt = text; p.receipt_len = sizeof(text)-1;
    assert(km_hw_print(&a, &p) == KM_HW_UNCERTAIN && f.calls == 2);
    f.status = KM_HW_PARTIAL; f.confirmed = 1;
    r = km_hw_dispense(&a, &d); assert(r.status == KM_HW_PARTIAL && r.confirmed == 1);
    f.status = KM_HW_OK; f.confirmed = 1;
    r = km_hw_dispense(&a, &d); assert(r.status == KM_HW_UNCERTAIN && r.confirmed == 0);
    a.capabilities = KM_HW_RFID; assert(km_hw_dispense(&a, &d).status == KM_HW_UNSUPPORTED);
    return 0;
}
