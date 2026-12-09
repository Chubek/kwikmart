# Offline receipt printer fixture

Use `km_printer_fixture_adapter` with `km_hw_print` from the hardware SDK. The
adapter advertises only `KM_HW_PRINT`. It accepts the existing plain-text job
contract and translates CRLF and bare CR to the synthetic printer's LF line
breaks. Printable bytes are copied literally. The fixture has no command parser,
device connection, or raw-command API. Its inspection function exposes simulated
paper and counts to tests; it is not a host reconciliation interface.

| Fixture event | SDK result | Effect of this invocation |
| --- | --- | --- |
| Print acknowledged | `KM_HW_OK` | Receipt printed in the simulator |
| Offline before dispatch | `KM_HW_UNAVAILABLE` | Nothing sent or printed |
| Receipt printed, ACK lost | `KM_HW_UNCERTAIN` | Dispatched; caller cannot confirm the effect |
| Job ID reused with different scope or original bytes | `KM_HW_UNAVAILABLE` | Conflicting request rejected, no new effect |
| No room for a new ID | `KM_HW_UNAVAILABLE` | No dispatch, existing history retained |

Job IDs are global within one fixture instance. For a known ID the fixture
compares store, lane, device and exact input bytes, not the normalized paper.
Identical requests after confirmation or lost ACK return the recorded result
without dispatching. After a known pre-dispatch failure the same ID and payload
can be explicitly submitted again; the fixture does not retry on its own.
`KM_HW_UNAVAILABLE` is not a blanket retry instruction: the v1 callback has no
separate conflict status. Rejection does not change the original job's outcome.

This synchronous, single-threaded fixture keeps at most 16 jobs in memory. It
copies retained input and never evicts IDs. Destruction or process restart loses
all history; do not use a new instance to replay an unresolved job. The host
owns durable intents, scope and authorization, and recovery. An explicit reprint
must be separately authorized with a new print job ID. This adapter cannot
invoke tender or dispense. No approved printer model or protocol was used, and
these tests do not validate physical hardware or recovery across process restarts.

Run the contract tests from the repository root without changing shared builds:

```sh
out=$(mktemp -d)
cc -std=c11 -Wall -Wextra -Wpedantic -Werror -O2 \
  sdk/sdk/hardware/kwik_hardware.c \
  sdk/sdk/hardware/printer/kwik_printer_fixture.c \
  sdk/sdk/hardware/printer/test_printer_fixture.c -o "$out/test_printer" &&
  "$out/test_printer"
status=$?
rm -rf -- "$out"
exit "$status"
```
