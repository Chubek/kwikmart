# Offline checkout hardware example

[`hardware_demo.c`](hardware_demo.c) uses C11 and the public [Hardware SDK](../sdk/sdk/hardware/README.md). From the repository root, run this with a POSIX shell and a C11 compiler:

```sh
(
  out=$(mktemp -d /tmp/kwik-hardware-demo.XXXXXX) || exit 1
  trap 'rm -rf "$out"' EXIT
  cc -std=c11 -Wall -Wextra -Wpedantic -Werror -O2 \
    -Isdk/sdk/hardware stdlib/hardware_demo.c \
    sdk/sdk/hardware/kwik_hardware.c -o "$out/hardware_demo" &&
    "$out/hardware_demo"
)
```

Expected output (exit status 0):

```text
RFID tag-A: accepted observation only
RFID tag-B: rejected (wrong lane); attendant review
Dispense demo-dispense-1: partial (1/2 confirmed); reconcile before further dispensing
Print demo-print-1: acknowledged by fake printer
Adapter calls: print=1 dispense=1 (no retry)
```

Both synthetic reads are fresh relative to a fixed host clock. Only the read
from the expected scope passes `km_hw_screen_observation`. Passing the screen
is not reader authentication, tag deduplication, or a cart or sale decision.

The print and dispense jobs have separate IDs, devices, and outcomes. They
represent already-authorized intents unrelated to the reads. The fake dispenser
reports a jam after one of two bags; the host reports the confirmed count and
leaves further dispensing to reconciliation rather than submitting either the
original count or the remainder. The independent print job still runs once.
The program exits nonzero if the expected SDK results or callback counts differ.

The fakes script acknowledgements in memory. They do not prove that paper or
bags moved, that a real adapter can detect a jam or lost acknowledgement, or
that a job can be deduplicated or recovered after restart. The example reports
the need for review; it does not persist intents or implement an attendant queue.
