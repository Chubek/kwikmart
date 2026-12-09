#include "kwik_dispenser_fixture.h"

#include <assert.h>

static const km_hw_dispense_job job = {"store", "lane", "bags", "dispense-1", 2};

static void expect_result(const km_hw_adapter_v1 *adapter, const km_hw_dispense_job *j,
    km_hw_status status, uint32_t confirmed) {
    km_hw_dispense_result r = km_hw_dispense(adapter, j);
    assert(r.status == status && r.confirmed == confirmed);
}

static void expect_evidence(const km_dispenser_fixture *f, const km_hw_dispense_job *j,
    km_dispenser_evidence_status status, uint32_t confirmed) {
    km_dispenser_fixture_evidence e = km_dispenser_fixture_readback(f, j);
    assert(e.status == status && e.confirmed == confirmed);
}

static void invalid_intents(void) {
    km_dispenser_fixture *f = km_dispenser_fixture_create("store", "lane", "bags");
    km_hw_adapter_v1 a = km_dispenser_fixture_adapter(f);
    km_hw_dispense_job j = job;
    assert(f);
    assert(km_dispenser_fixture_create("bad/store", "lane", "bags") == NULL);
    assert(km_hw_validate_adapter(&a) == KM_HW_OK && a.capabilities == KM_HW_DISPENSE);
    expect_result(&a, NULL, KM_HW_INVALID, 0);
    expect_result(&a, &j, KM_HW_UNAVAILABLE, 0);
    expect_evidence(f, &j, KM_DISPENSER_EVIDENCE_INVALID, 0);
    j.count = 0;
    assert(km_dispenser_fixture_authorize(f, &j, 2) == KM_HW_INVALID);
    expect_result(&a, &j, KM_HW_INVALID, 0);
    j.count = UINT32_MAX;
    assert(km_dispenser_fixture_authorize(f, &j, 2) == KM_HW_INVALID);
    expect_result(&a, &j, KM_HW_UNAVAILABLE, 0);
    j = job;
    assert(km_dispenser_fixture_authorize(f, &j, 0) == KM_HW_INVALID);
    j.job_id = "bad/job";
    assert(km_dispenser_fixture_authorize(f, &j, 2) == KM_HW_INVALID);
    expect_result(&a, &j, KM_HW_INVALID, 0);
    assert(km_dispenser_fixture_dispatches(f) == 0);
    km_dispenser_fixture_destroy(f);
}

static void immutable_intents(void) {
    char scope[] = "store";
    char id[] = "dispense-1";
    km_dispenser_fixture *f = km_dispenser_fixture_create(scope, "lane", "bags");
    km_hw_adapter_v1 a = km_dispenser_fixture_adapter(f);
    km_hw_dispense_job j = {scope, "lane", "bags", id, 2};
    assert(f);
    assert(km_dispenser_fixture_authorize(f, &j, 5) == KM_HW_OK);
    scope[0] = 'S';
    id[0] = 'D';
    expect_result(&a, &j, KM_HW_UNAVAILABLE, 0);
    j = job;
    expect_result(&a, &j, KM_HW_OK, 2); /* Original grant survived caller buffer changes. */
    assert(km_dispenser_fixture_authorize(f, &j, 5) == KM_HW_OK);
    assert(km_dispenser_fixture_authorize(f, &j, 6) == KM_HW_INVALID);
    j.count = 3;
    assert(km_dispenser_fixture_authorize(f, &j, 5) == KM_HW_INVALID);
    expect_result(&a, &j, KM_HW_UNAVAILABLE, 0);
    expect_evidence(f, &j, KM_DISPENSER_EVIDENCE_INVALID, 0);
    const km_hw_dispense_job foreign[] = {
        {"other", "lane", "bags", "dispense-1", 2},
        {"store", "other", "bags", "dispense-1", 2},
        {"store", "lane", "other", "dispense-1", 2}
    };
    for (size_t i = 0; i < sizeof(foreign) / sizeof(*foreign); ++i) {
        assert(km_dispenser_fixture_authorize(f, &foreign[i], 5) == KM_HW_INVALID);
        expect_result(&a, &foreign[i], KM_HW_UNAVAILABLE, 0);
        expect_evidence(f, &foreign[i], KM_DISPENSER_EVIDENCE_INVALID, 0);
    }
    expect_result(&a, &job, KM_HW_OK, 2);
    assert(km_dispenser_fixture_dispatches(f) == 1);
    km_dispenser_fixture_destroy(f);
}

static void partial_jam(void) {
    km_dispenser_fixture *f = km_dispenser_fixture_create("store", "lane", "bags");
    km_hw_adapter_v1 a = km_dispenser_fixture_adapter(f);
    const km_hw_dispense_job remainder = {"store", "lane", "bags", "dispense-2", 1};
    assert(f);
    assert(km_dispenser_fixture_authorize(f, &job, 3) == KM_HW_OK);
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_JAM_AFTER_ONE) == KM_HW_OK);
    expect_result(&a, &job, KM_HW_PARTIAL, 1);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_FINAL, 1);
    km_dispenser_fixture_set_connected(f, 0);
    expect_result(&a, &job, KM_HW_PARTIAL, 1);
    km_dispenser_fixture_set_connected(f, 1);
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_COMPLETE) == KM_HW_OK);
    expect_result(&a, &job, KM_HW_PARTIAL, 1);
    expect_result(&a, &remainder, KM_HW_UNAVAILABLE, 0);
    assert(km_dispenser_fixture_dispatches(f) == 1);
    km_dispenser_fixture_destroy(f);
}

static void lost_ack(void) {
    km_dispenser_fixture *f = km_dispenser_fixture_create("store", "lane", "bags");
    km_hw_adapter_v1 a = km_dispenser_fixture_adapter(f);
    assert(f);
    assert(km_dispenser_fixture_authorize(f, &job, 2) == KM_HW_OK);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_NOT_OBSERVED, 0);
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_LOST_ACK) == KM_HW_OK);
    expect_result(&a, &job, KM_HW_UNCERTAIN, 0);
    expect_result(&a, &job, KM_HW_UNCERTAIN, 0);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_OFFLINE, 0);
    km_dispenser_fixture_set_connected(f, 1);
    a = km_dispenser_fixture_adapter(f); /* A fresh table over the same device ledger. */
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_COMPLETE) == KM_HW_OK);
    assert(km_dispenser_fixture_authorize(f, &job, 2) == KM_HW_OK);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_FINAL, 2);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_FINAL, 2);
    expect_result(&a, &job, KM_HW_UNCERTAIN, 0);
    assert(km_dispenser_fixture_dispatches(f) == 1);
    km_dispenser_fixture_destroy(f);
}

static void no_effect(void) {
    km_dispenser_fixture *f = km_dispenser_fixture_create("store", "lane", "bags");
    km_hw_adapter_v1 a = km_dispenser_fixture_adapter(f);
    assert(f);
    assert(km_dispenser_fixture_authorize(f, &job, 2) == KM_HW_OK);
    km_dispenser_fixture_set_connected(f, 0);
    expect_result(&a, &job, KM_HW_UNAVAILABLE, 0);
    assert(km_dispenser_fixture_dispatches(f) == 0);
    km_dispenser_fixture_set_connected(f, 1);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_NOT_OBSERVED, 0);
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_JAM_BEFORE_FIRST) == KM_HW_OK);
    expect_result(&a, &job, KM_HW_UNAVAILABLE, 0);
    expect_evidence(f, &job, KM_DISPENSER_EVIDENCE_FINAL, 0);
    assert(km_dispenser_fixture_set_mode(f, KM_DISPENSER_COMPLETE) == KM_HW_OK);
    expect_result(&a, &job, KM_HW_UNAVAILABLE, 0);
    assert(km_dispenser_fixture_dispatches(f) == 1);
    km_dispenser_fixture_destroy(f);
}

int main(void) {
    invalid_intents();
    immutable_intents();
    partial_jam();
    lost_ack();
    no_effect();
    return 0;
}
