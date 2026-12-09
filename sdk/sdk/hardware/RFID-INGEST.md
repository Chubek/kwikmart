# Synthetic RFID ingestion

`kwik_rfid_ingest.h` adds a host-side reference module, not a reader driver
or a change to the hardware adapter ABI. It takes `km_hw_rfid_observation`
and returns a candidate for checkout staging, without modifying a POS cart.

## Host handoff (hardware-pos-wiring)

1. Keep one zero-initialized `km_rfid_basket` per active lane. Open it with
   the trusted store/lane, host clock, and a never-reused POS sale ID (also
   across restarts). On close, discard the state and staged candidates. Use
   a new ID at rollover. Serialize lifecycle changes, ingestion, and staging.
2. Use the current host grant for the incoming connection instance. Pass an
   opaque host-owned source token from the authenticated or explicitly
   configured transport, never an ID copied from a frame or converted into
   one. The grant binds that token to the exact store, lane, reader device,
   and `KM_HW_RFID` permission. Reconnects require a new connection token;
   revocations must be reflected before queued reads are processed. Use a
   distinct live token per connection, not reusable addresses while work is
   outstanding. Stamp the host's active sale ID at ingress, before queuing;
   a read captured with no active basket cannot be attached to a later one.
3. Pass the configured age and skew bounds, a trusted Unix-ms `now_ms`
   (`0` if clock health is unknown), and a resolver for that store's catalog.
   No lookup runs for invalid, unauthorized, stale, future, or wrong-basket
   reads. A reader clock ahead by up to the configured skew may make a read
   predate basket open; reads in that boundary interval are sent to review.
4. On `KM_RFID_ACCEPTED`, stage the owned result under its store/lane/sale/tag
   key. It is not a scan, purchase, or proof of wrongdoing. Recheck the
   active sale and resolve lot/location and any other required POS fields
   before a separately confirmed item goes through the existing POS path.
   The host must also reconcile manual scans and missing reads; SKU/price
   alone cannot identify a lot or establish basket contents.
5. On `KM_RFID_DUPLICATE`, do nothing. On `KM_RFID_ATTEND_*`, send to the
   host's attendant workflow. For a keyed catalog exception, suspend any
   staged candidate with that exact key; unkeyed exceptions must not use
   frame-supplied values to look up or suspend someone else's candidate.
   Missing, ambiguous, malformed, or conflicting catalog mappings stay in
   review for that tag until basket close; a later read cannot clear them.
   Resolve them through the host's independent confirmation/manual flow.

The module re-resolves repeats for accepted tags to detect changed SKU or
price. It tracks up to `KM_POS_MAX_TAGS` distinct tags per basket, including
those awaiting review; additional tags go to an attendant without catalog
lookup. Calls are synchronous. There is no durable delivery or automatic
retry: the host must handle lost staging, review retention, and restart
conservatively. The existing POS quote rules and line limits still apply.

## Offline check

From the repository root:

```sh
out=$(mktemp -d)
cc -std=c11 -Wall -Wextra -Wpedantic -Werror -O2 \
  sdk/sdk/hardware/test_rfid_ingest.c sdk/sdk/hardware/kwik_rfid_ingest.c \
  sdk/sdk/hardware/kwik_hardware.c -o "$out/test_rfid_ingest" && \
  "$out/test_rfid_ingest"
# Remove the temporary directory when done.
```

Production still needs an approved reader model and protocol, bounded frame
parsing, transport authentication/provisioning and revocation, timestamp and
replay guarantees, RF lane-isolation testing, and host staging/attendant
wiring. A valid reader can physically hear a neighboring lane's tag; IDs
and timestamps alone cannot locate a tag. Do not treat this synthetic slice
as evidence that lanes are physically isolated.
