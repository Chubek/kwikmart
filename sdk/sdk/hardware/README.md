# Checkout hardware SDK

A C11 reference boundary for RFID observations, receipt printers and bag
dispensers. It contains no physical drivers, discovery, transport, payment,
stock posting, authorization or durable queue. Security cameras and sensors
are outside this SDK. Integrate with the existing POS host rather than treating
an RFID observation as a cart mutation or sale.

The host supplies store, lane, device and globally unique job identifiers;
identifiers are 1–63 ASCII letters, digits, dot, underscore or hyphen, and
strings must be NUL-terminated. Observations carry adapter-supplied Unix
milliseconds; the host must validate source, lane, freshness, duplicates and
catalog mapping and send exceptions to an attendant. `km_hw_screen_observation`
compares the read to host-supplied store, lane and device IDs and checks its
age against the host clock; age and future-skew limits are inclusive. This is
not source authentication or tag deduplication. If clocks are untrustworthy,
the host must reject or review reads rather than relying on this check. It
must not infer that a read proves a purchase or wrongdoing.

The host authorizes and persists a distinct job and its immutable payload
before dispatch. Printing and dispensing are separate jobs; an explicit
reprint needs a new print job and must not repeat payment or dispensing. The
adapter must durably deduplicate by job ID where supported, rejecting reuse
with a different payload. The host tracks attempts and outcomes independently.
`KM_HW_UNAVAILABLE` means the adapter knows no physical effect occurred;
otherwise it must return `KM_HW_UNCERTAIN`. A partial dispense reports only
physically confirmed bags. Never replay an uncertain or partial operation
blindly: reconcile the device and request attendant review. The SDK cannot
verify adapter claims or enforce deduplication. No operation is retried here.

Receipt data is limited to 4096 printable ASCII bytes plus CR/LF and is not a
raw device command stream. Adapters translate it to the device protocol. The
interface borrows buffers for the duration of synchronous calls; it does not
provide thread safety, isolation, deadlines or cancellation. A blocked callback
can block its caller. An in-process adapter is trusted, not sandboxed. The host
must enforce store/lane/device grants, audit access without secrets, bound
execution and define recovery before connecting a device. Version 1 requires
the entire table; unsupported versions and unknown capabilities fail closed.
RFID ingestion is host-owned; `KM_HW_RFID` advertises that an adapter can
provide observations through an integration-specific ingestion path, which
this reference does not define.

Run `make -C sdk/sdk/hardware check` from the repository root, or build and
run the CMake SDK tests. Tests use synthetic callbacks only. A real device
requires its own protocol, hardware failure, replay and reconciliation tests.
