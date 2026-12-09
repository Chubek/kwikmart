#include "kwik_hardware.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

static km_hw_status fake_print(void *user, const km_hw_print_job *job)
{
    unsigned *calls = user;
    (void)job;
    ++*calls;
    return KM_HW_OK; /* Simulated acknowledgement, not physical output. */
}

static km_hw_dispense_result fake_dispense(void *user, const km_hw_dispense_job *job)
{
    unsigned *calls = user;
    ++*calls;
    /* Simulate a jam after the first bag. A one-bag job would be complete. */
    return (km_hw_dispense_result){
        .status = job->count == 1 ? KM_HW_OK : KM_HW_PARTIAL,
        .confirmed = 1,
    };
}

static int unexpected(const char *message)
{
    fprintf(stderr, "hardware demo: %s\n", message);
    return EXIT_FAILURE;
}

int main(void)
{
    const char store[] = "store-1", lane[] = "lane-1", reader[] = "reader-1";
    const uint64_t now_ms = UINT64_C(1700000000000);
    const km_hw_rfid_observation local = {store, lane, reader, "tag-A", now_ms - 100};
    const km_hw_rfid_observation cross_lane = {store, "lane-2", reader, "tag-B", now_ms - 100};

    /* Expected scope and clock come from the host, not from either read. */
    if (km_hw_screen_observation(&local, store, lane, reader, now_ms, 500, 0)
        != KM_HW_READ_ACCEPT)
        return unexpected("expected the fresh in-scope read to pass");
    printf("RFID %s: accepted observation only\n", local.tag_id);

    if (km_hw_screen_observation(&cross_lane, store, lane, reader, now_ms, 500, 0)
        != KM_HW_READ_WRONG_SCOPE)
        return unexpected("expected the cross-lane read to be rejected");
    printf("RFID %s: rejected (wrong lane); attendant review\n", cross_lane.tag_id);

    /* Separate, assumed-authorized intents: neither is derived from the reads. */
    const uint8_t receipt[] = "Synthetic receipt\n";
    const km_hw_print_job print_job = {
        store, lane, "printer-1", "demo-print-1", receipt, sizeof(receipt) - 1,
    };
    const km_hw_dispense_job dispense_job = {
        store, lane, "dispenser-1", "demo-dispense-1", 2,
    };
    unsigned print_calls = 0, dispense_calls = 0;
    const km_hw_adapter_v1 printer = {
        .abi_version = KM_HW_ABI_V1,
        .struct_size = sizeof(printer),
        .capabilities = KM_HW_PRINT,
        .user = &print_calls,
        .print = fake_print,
    };
    const km_hw_adapter_v1 dispenser = {
        .abi_version = KM_HW_ABI_V1,
        .struct_size = sizeof(dispenser),
        .capabilities = KM_HW_DISPENSE,
        .user = &dispense_calls,
        .dispense = fake_dispense,
    };

    const km_hw_dispense_result bags = km_hw_dispense(&dispenser, &dispense_job);
    if (bags.status != KM_HW_PARTIAL || bags.confirmed != 1)
        return unexpected("expected a partial dispense with one confirmed bag");
    printf("Dispense %s: partial (%" PRIu32 "/%" PRIu32
           " confirmed); reconcile before further dispensing\n",
           dispense_job.job_id, bags.confirmed, dispense_job.count);

    /* The partial result does not replay dispense or block this print job. */
    if (km_hw_print(&printer, &print_job) != KM_HW_OK)
        return unexpected("expected the independent print job to be acknowledged");
    printf("Print %s: acknowledged by fake printer\n", print_job.job_id);

    if (print_calls != 1 || dispense_calls != 1)
        return unexpected("expected one callback per job");
    printf("Adapter calls: print=%u dispense=%u (no retry)\n", print_calls, dispense_calls);
    return EXIT_SUCCESS;
}
