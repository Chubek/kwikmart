#include "kwik_printer_fixture.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void expect_paper(const km_printer_fixture *f, size_t count,
                         const uint8_t *text, size_t len) {
    km_printer_fixture_paper p = km_printer_fixture_inspect(f);
    assert(p.dispatches == count && p.printed == count);
    assert(p.last_receipt_len == len);
    if (len) assert(memcmp(p.last_receipt, text, len) == 0);
}

static void translation_and_replay(void) {
    km_printer_fixture *f = km_printer_fixture_create();
    km_hw_adapter_v1 a = km_printer_fixture_adapter(f);
    uint8_t text[] = "Shop\r\nItem $5\rTotal $5\n";
    const uint8_t original[] = "Shop\r\nItem $5\rTotal $5\n";
    const uint8_t paper[] = "Shop\nItem $5\nTotal $5\n";
    const uint8_t command[] = {0x1b, '@'};
    char id[] = "print-1", lane[] = "lane";
    km_hw_print_job job = {"store", lane, "printer", id, text, sizeof(text) - 1};
    km_hw_dispense_job bags = {"store", "lane", "bags", "dispense-1", 1};
    km_hw_print_job replay = {"store", "lane", "printer", "print-1", original,
                              sizeof(original) - 1};
    km_hw_print_job conflict = replay;

    assert(f);
    assert(km_hw_validate_adapter(&a) == KM_HW_OK);
    assert(a.capabilities == KM_HW_PRINT && a.dispense == NULL);
    assert(km_hw_dispense(&a, &bags).status == KM_HW_UNSUPPORTED);
    job.receipt = command;
    job.receipt_len = sizeof(command);
    assert(km_hw_print(&a, &job) == KM_HW_INVALID);
    expect_paper(f, 0, NULL, 0);

    job.receipt = text;
    job.receipt_len = sizeof(text) - 1;
    assert(km_hw_print(&a, &job) == KM_HW_OK);
    memset(text, 'x', sizeof(text));
    id[0] = 'X';
    lane[0] = 'X';
    expect_paper(f, 1, paper, sizeof(paper) - 1);
    assert(km_hw_print(&a, &replay) == KM_HW_OK);

    conflict.receipt = text; /* Same length, different bytes. */
    assert(km_hw_print(&a, &conflict) == KM_HW_UNAVAILABLE);
    conflict.receipt = paper; /* Same rendered paper, different input. */
    conflict.receipt_len = sizeof(paper) - 1;
    assert(km_hw_print(&a, &conflict) == KM_HW_UNAVAILABLE);
    conflict = replay;
    conflict.store_id = "other";
    assert(km_hw_print(&a, &conflict) == KM_HW_UNAVAILABLE);
    conflict = replay;
    conflict.lane_id = "other";
    assert(km_hw_print(&a, &conflict) == KM_HW_UNAVAILABLE);
    conflict = replay;
    conflict.device_id = "other";
    assert(km_hw_print(&a, &conflict) == KM_HW_UNAVAILABLE);
    assert(km_hw_print(&a, &replay) == KM_HW_OK);
    expect_paper(f, 1, paper, sizeof(paper) - 1);
    km_printer_fixture_destroy(f);
}

static void offline_and_lost_ack(void) {
    km_printer_fixture *f = km_printer_fixture_create();
    km_hw_adapter_v1 a = km_printer_fixture_adapter(f);
    const uint8_t first[] = "Receipt A\n", second[] = "Receipt B\n";
    km_hw_print_job job = {"store", "lane", "printer", "print-1", first, sizeof(first) - 1};
    km_hw_print_job uncertain = {"store", "lane", "printer", "print-2", second, sizeof(second) - 1};
    km_hw_print_job reprint = uncertain;

    assert(f);
    km_printer_fixture_next_reply(f, KM_PRINTER_OFFLINE_BEFORE_DISPATCH);
    assert(km_hw_print(&a, &job) == KM_HW_UNAVAILABLE);
    expect_paper(f, 0, NULL, 0);
    job.receipt = second;
    assert(km_hw_print(&a, &job) == KM_HW_UNAVAILABLE);
    expect_paper(f, 0, NULL, 0);
    job.receipt = first;
    assert(km_hw_print(&a, &job) == KM_HW_OK); /* Explicit retry, known no effect. */
    expect_paper(f, 1, first, sizeof(first) - 1);

    km_printer_fixture_next_reply(f, KM_PRINTER_LOST_ACK);
    assert(km_hw_print(&a, &job) == KM_HW_OK); /* Duplicate doesn't consume fault. */
    assert(km_hw_print(&a, &uncertain) == KM_HW_UNCERTAIN);
    expect_paper(f, 2, second, sizeof(second) - 1);
    assert(km_hw_print(&a, &uncertain) == KM_HW_UNCERTAIN);
    expect_paper(f, 2, second, sizeof(second) - 1);

    /* Simulate the host separately authorizing and submitting a print-only job. */
    reprint.job_id = "reprint-1";
    assert(km_hw_print(&a, &reprint) == KM_HW_OK);
    assert(km_hw_print(&a, &reprint) == KM_HW_OK);
    assert(km_hw_print(&a, &uncertain) == KM_HW_UNCERTAIN);
    expect_paper(f, 3, second, sizeof(second) - 1);
    km_printer_fixture_destroy(f);
}

static void capacity_keeps_history(void) {
    km_printer_fixture *f = km_printer_fixture_create();
    km_hw_adapter_v1 a = km_printer_fixture_adapter(f);
    uint8_t text[4096];
    char id[64];
    km_hw_print_job job = {"store", "lane", "printer", id, text, sizeof(text)};
    size_t i;

    assert(f);
    memset(text, 'x', sizeof(text));
    for (i = 0; i < KM_PRINTER_FIXTURE_CAPACITY; ++i) {
        snprintf(id, sizeof(id), "job-%zu", i);
        assert(km_hw_print(&a, &job) == KM_HW_OK);
    }
    job.job_id = "extra";
    assert(km_hw_print(&a, &job) == KM_HW_UNAVAILABLE);
    job.job_id = "job-0";
    assert(km_hw_print(&a, &job) == KM_HW_OK);
    expect_paper(f, KM_PRINTER_FIXTURE_CAPACITY, text, sizeof(text));
    km_printer_fixture_destroy(f);
}

int main(void) {
    translation_and_replay();
    offline_and_lost_ack();
    capacity_keeps_history();
    return 0;
}
