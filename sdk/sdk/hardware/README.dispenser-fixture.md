# Offline bag dispenser fixture

`kwik_dispenser_fixture.h` exposes an in-process fixture for the existing
`KM_HW_ABI_V1` dispenser callback. It opens no port and requires no hardware.
Create one fixture per store/lane/device and serialize its use. The trusted
host must authorize and persist the original intent before mirroring it with
`km_dispenser_fixture_authorize`; this call does not decide entitlement or
authenticate the caller. The host owns global job-ID uniqueness across
fixtures, and must validate counts before converting them to `uint32_t`.
The fixture copies identifiers and keeps entitlement, requested count, and
confirmed count distinct. It rejects conflicting registrations. Through the
v1 dispatch wrapper, a well-formed but unmatched intent returns `UNAVAILABLE`
without issuing a simulated command or leaking the original outcome.

| Scenario | Dispatch result | Simulated readback when connected |
|---|---|---|
| Disconnected before any dispatch | `UNAVAILABLE/0`; no command sent | `NOT_OBSERVED` |
| Complete | `OK/requested` | `FINAL/requested` |
| Jam before first bag | `UNAVAILABLE/0`; execution recorded | `FINAL/0` |
| Jam after one of multiple bags | `PARTIAL/1` | `FINAL/1` |
| Full delivery, then lost ACK and disconnect | `UNCERTAIN/0` | `FINAL/requested` after reconnect |

An exact duplicate of an executed intent returns the original response
without sending a command, even after reconnect or readback. A disconnect
before execution leaves the intent unexecuted; reconnect itself never sends
a command. The in-memory ledger is neither evicted nor persisted: it survives
connection changes and replacement of the adapter table over that same
fixture, not fixture destruction, process restart, or independent fixtures.

For reconciliation, query `km_dispenser_fixture_readback` with the exact
original store/lane/device/job ID and requested count. Record the source as
**fixture device readback** and correlate with the host's original attempt ID
and observation time; the v1 adapter does not carry attempt IDs. Only `FINAL`
is positive evidence of an exact count, including zero. `OFFLINE`,
`NOT_OBSERVED`, and `INVALID` do not resolve an uncertain outcome. Readback
never changes the dispatch result or authorizes another dispense. A remainder
requires a separately host-authorized intent with a new job ID. No queue,
tender, inventory, or entitlement policy is changed here. The simulated final
jam count assumes no later movement; real hardware would need independent
evidence for that guarantee. No real protocol, sensors, reconnect semantics,
or restart durability have been verified.

Run the contract tests from the repository root, without changing shared build
files:

```sh
(
  set -eu
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  cd sdk/sdk/hardware
  cc -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror \
    kwik_hardware.c kwik_dispenser_fixture.c test_dispenser_fixture.c \
    -o "$tmp/test_dispenser_fixture"
  "$tmp/test_dispenser_fixture"
)
```
