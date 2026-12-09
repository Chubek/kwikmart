# Cold-Chain SDK

`sdk.coldchain` records temperature evidence for a cooler or freezer,
identifies lots that overlap an excursion or an uncertain period, and queues
the observation for review. It builds on the Supply SDK's temperature
screening and stores observations through the Storage SDK. Use
`MemoryAdapter` for fixtures or `SQLiteAdapter` for local persistence.

## Assess a telemetry window

With `PYTHONPATH=sdk`, this fixture records a sustained high-temperature
excursion and a review decision to keep the affected lot on hold:

```python
from datetime import datetime, timedelta, timezone

from sdk.coldchain import Monitor, Occupancy, Policy, Reading
from sdk.storage.kwikmart_storage import MemoryAdapter

start = datetime(2030, 1, 1, tzinfo=timezone.utc)
later = start + timedelta(minutes=2)
monitor = Monitor(MemoryAdapter())
scope = dict(store_id="store-a", zone_id="cooler-1", window_id="window-1")

incident = monitor.record(
    **scope, device_id="probe-1", collector="sensor-op",
    policy=Policy("fixture-policy", 0, 50, dwell_seconds=60, max_gap_seconds=180),
    start=start, end=later, as_of=later,
    readings=[
        Reading("sample-1", start, start, 80, calibrated=True),
        Reading("sample-2", later, later, 90, calibrated=True),
    ],
    occupancy=[Occupancy("milk", "lot-17", start)],
    grants={"coldchain.record"},
)
hold_id = incident.data["hold_candidates"][0]["hold_id"]
monitor.review(
    **scope, expected_revision=incident.revision, reviewer="quality-lead",
    evidence_ref="review-17", decisions={hold_id: "keep_held"},
    grants={"coldchain.review"},
)
```

### Policy and evidence

- The host maps a device to a store zone and supplies the applicable policy
  for the products being assessed. Limits are inclusive and use integer
  tenths of °C. The example uses fixture values; there are no built-in
  product or regulatory thresholds.
- A window covers one device and one policy. Supply timezone-aware measurement,
  arrival and occupancy timestamps. Measurements must fall between `start`
  and `end`, inclusive, and arrive by `as_of`. Arrival order is immaterial.
  Repeat deliveries of a sample retain the earliest arrival; a sample ID
  reused for different content is rejected.
- An excursion requires consecutive trusted measurements beyond the same
  limit, spanning at least `dwell_seconds`. An in-range or uncertain
  measurement, or a gap longer than `max_gap_seconds`, breaks the run.
  Gaps are also checked between the first or last trusted reading and the
  corresponding window boundary.
- Missing signal, excessive future clock skew, invalid or unknown calibration,
  and disagreement between samples for the same timestamp are evidence gaps.
  The SDK keeps them separate from measured excursions and uses the whole
  window for missing signal or untrusted readings. Hold candidates include
  only SKU lots whose occupancy overlaps a reported interval.

## Review and replay

`record` returns an `Observation` with a revision and a data snapshot.
`status` is `no_incident`, `needs_review`, or `reviewed`. A repeat call with the
same normalized evidence returns the stored observation, including any review.
Reusing a store, zone and window ID for different evidence raises `Conflict`.

Use `get` to reload a window and `pending(store_id=..., grants=...)` to
iterate that store's review queue. Both require `coldchain.read`. A qualified
reviewer other than the collector submits a review evidence reference and a
decision for every hold ID: `keep_held`, `request_removal`, or `request_release`.
An incident without affected lots takes an empty decision map. New reviews
require the current revision; a replay of an already stored identical review
returns the stored decision.

The host authenticates the actors and store, grants capabilities, supplies the
device mapping and lot history, and routes requests to the inventory authority.
Hold IDs are stable for a given window and SKU lot. The SDK stores evidence
and decisions; the host applies any stock hold, removal, or release through
its own authorized inventory workflow. In-range readings and later windows
never release an earlier hold. Live sensor adapters and inventory integration
are deployment responsibilities.

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/coldchain/tests -v
```
