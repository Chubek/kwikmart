---
name: kwikmart-cold-chain
description: "Implement cooler or freezer telemetry adapters, excursion detection, incident queues, and auditable stock holds."
---

# Cold-chain incident handling

- Track device identity, mapped zone, calibration/health, measurement unit, sample timestamp and arrival timestamp. Deduplicate and tolerate out-of-order signals; explicitly distinguish no signal or unknown calibration from in-range telemetry.
- Load store- and product-specific policy (units, thresholds, dwell time, freshness). Do not invent legal temperature limits or hard-code them as universal. Use sustained excursion logic and correlation instead of an incident per sample.
- Associate zones and lots by time intervals. Record a provisional hold and route uncertain items for qualified review; a return to normal telemetry does not authorize release. Log disposition and approvals separately.
- Test threshold jitter, stale sensors, clock skew, a lot moved mid-excursion, repeated delivery, and sensor recovery without implicit hold release. Use fake readings and a fake clock.
