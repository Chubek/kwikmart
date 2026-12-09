#include "kwik_printer_fixture.h"
#include <stdlib.h>
#include <string.h>

/* Match the v1 km_hw_print input bounds. */
enum { ID_SIZE = 64, RECEIPT_SIZE = 4096 };

typedef struct {
    char store[ID_SIZE], lane[ID_SIZE], device[ID_SIZE], id[ID_SIZE];
    uint8_t receipt[RECEIPT_SIZE];
    size_t len;
    km_hw_status status;
} print_record;

struct km_printer_fixture {
    print_record records[KM_PRINTER_FIXTURE_CAPACITY];
    size_t used;
    km_printer_fixture_reply next_reply;
    uint8_t paper[RECEIPT_SIZE];
    size_t paper_len, dispatches, printed;
};

/* The synthetic device uses a single LF for a line break. Normalize CRLF
 * and bare CR here; copy printable bytes literally, without a command parser. */
static void render_paper(km_printer_fixture *f, const print_record *r) {
    size_t i;
    f->paper_len = 0;
    for (i = 0; i < r->len; ++i) {
        uint8_t c = r->receipt[i];
        if (c == '\r') {
            c = '\n';
            if (i + 1 < r->len && r->receipt[i + 1] == '\n') ++i;
        }
        f->paper[f->paper_len++] = c;
    }
}

/* km_hw_print validates the job before calling this callback. */
static km_hw_status print(void *user, const km_hw_print_job *job) {
    km_printer_fixture *f = user;
    print_record *r = NULL;
    km_printer_fixture_reply reply;
    size_t i;

    if (!f) return KM_HW_UNAVAILABLE;
    for (i = 0; i < f->used; ++i) {
        if (strcmp(f->records[i].id, job->job_id) == 0) {
            r = &f->records[i];
            break;
        }
    }
    if (r) {
        /* Identity is global within the fixture; compare original bytes,
         * not rendered paper, so normalization cannot hide conflicts. */
        if (strcmp(r->store, job->store_id) || strcmp(r->lane, job->lane_id) ||
            strcmp(r->device, job->device_id) || r->len != job->receipt_len ||
            memcmp(r->receipt, job->receipt, r->len)) return KM_HW_UNAVAILABLE;
        if (r->status != KM_HW_UNAVAILABLE) return r->status;
    } else {
        /* Never evict a remembered ID to make room for a new job. */
        if (f->used == KM_PRINTER_FIXTURE_CAPACITY) return KM_HW_UNAVAILABLE;
        r = &f->records[f->used++];
        strcpy(r->store, job->store_id);
        strcpy(r->lane, job->lane_id);
        strcpy(r->device, job->device_id);
        strcpy(r->id, job->job_id);
        memcpy(r->receipt, job->receipt, job->receipt_len);
        r->len = job->receipt_len;
    }

    reply = f->next_reply;
    f->next_reply = KM_PRINTER_ACK;
    if (reply == KM_PRINTER_OFFLINE_BEFORE_DISPATCH) {
        r->status = KM_HW_UNAVAILABLE;
        return r->status;
    }

    ++f->dispatches;
    render_paper(f, r);
    ++f->printed;
    r->status = reply == KM_PRINTER_ACK ? KM_HW_OK : KM_HW_UNCERTAIN;
    return r->status;
}

km_printer_fixture *km_printer_fixture_create(void) {
    return calloc(1, sizeof(km_printer_fixture));
}

void km_printer_fixture_destroy(km_printer_fixture *f) {
    free(f);
}

km_hw_adapter_v1 km_printer_fixture_adapter(km_printer_fixture *f) {
    km_hw_adapter_v1 adapter = {KM_HW_ABI_V1, sizeof(adapter), KM_HW_PRINT, f, print, NULL};
    return adapter;
}

void km_printer_fixture_next_reply(km_printer_fixture *f, km_printer_fixture_reply reply) {
    f->next_reply = reply;
}

km_printer_fixture_paper km_printer_fixture_inspect(const km_printer_fixture *f) {
    km_printer_fixture_paper paper = {f->dispatches, f->printed, f->paper, f->paper_len};
    return paper;
}
