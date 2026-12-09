"""Time-window evidence for a mapped cold-chain sensor, without stock writes."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re

from ..supply.fresh import screen_cold_chain
from ..supply.validate import integer, timestamp


_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


def identifier(value, label):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError(f"{label} must be a 1–64 character identifier")
    return value


def utc(value, label):
    return timestamp(value, label).astimezone(timezone.utc)


@dataclass(frozen=True)
class Policy:
    policy_id: str
    min_tenths_c: int
    max_tenths_c: int
    dwell_seconds: int
    max_gap_seconds: int
    future_skew_seconds: int = 0

    def __post_init__(self):
        identifier(self.policy_id, "policy ID")
        if (type(self.min_tenths_c) is not int or type(self.max_tenths_c) is not int
                or not -32768 <= self.min_tenths_c <= self.max_tenths_c <= 32767):
            raise ValueError("expected ordered limits in integer tenths of °C")
        integer(self.dwell_seconds, "dwell seconds")
        integer(self.max_gap_seconds, "gap seconds", floor=1)
        integer(self.future_skew_seconds, "clock skew seconds")


@dataclass(frozen=True)
class Reading:
    sample_id: str
    measured_at: datetime
    arrived_at: datetime
    tenths_c: int
    calibrated: bool | None

    def __post_init__(self):
        identifier(self.sample_id, "sample ID")
        object.__setattr__(self, "measured_at", utc(self.measured_at, "measurement time"))
        object.__setattr__(self, "arrived_at", utc(self.arrived_at, "arrival time"))
        if type(self.tenths_c) is not int or not -32768 <= self.tenths_c <= 32767:
            raise ValueError("expected a measurement in integer tenths of °C")
        if self.calibrated is not None and type(self.calibrated) is not bool:
            raise ValueError("calibrated must be true, false or unknown")


@dataclass(frozen=True)
class Occupancy:
    """When one SKU lot was present in the assessed zone."""

    sku: str
    lot: str
    entered_at: datetime
    left_at: datetime | None = None

    def __post_init__(self):
        identifier(self.sku, "SKU")
        identifier(self.lot, "lot ID")
        object.__setattr__(self, "entered_at", utc(self.entered_at, "entry time"))
        if self.left_at is not None:
            end = utc(self.left_at, "departure time")
            if end <= self.entered_at:
                raise ValueError("departure must follow entry")
            object.__setattr__(self, "left_at", end)


def _readings(readings, start, end, as_of):
    unique = {}
    for index, sample in enumerate(readings):
        if index >= 4096 or not isinstance(sample, Reading):
            raise ValueError("expected at most 4096 Reading objects")
        if not start <= sample.measured_at <= end or sample.arrived_at > as_of:
            raise ValueError("reading falls outside the closed observation or arrival window")
        previous = unique.get(sample.sample_id)
        if previous is not None:
            if (previous.measured_at, previous.tenths_c, previous.calibrated) != (
                sample.measured_at, sample.tenths_c, sample.calibrated,
            ):
                raise ValueError("conflicting telemetry under the same sample ID")
            if previous.arrived_at <= sample.arrived_at:
                continue
        unique[sample.sample_id] = sample
    if len(unique) > 1024:
        raise ValueError("expected at most 1024 distinct samples per observation")
    return sorted(unique.values(), key=lambda sample: (sample.measured_at, sample.sample_id))


def _lots(occupancy):
    lots = set()
    for index, visit in enumerate(occupancy):
        if index >= 1024 or not isinstance(visit, Occupancy):
            raise ValueError("expected at most 1024 Occupancy objects")
        lots.add(visit)
    return sorted(lots, key=lambda visit: (
        visit.sku, visit.lot, visit.entered_at,
        visit.left_at or datetime.max.replace(tzinfo=timezone.utc),
    ))


def _excursions(timeline, outside, policy):
    episodes = []
    current = []
    side = None
    for time in timeline:
        temp = outside.get(time)
        next_side = None if temp is None else ("low" if temp < policy.min_tenths_c else "high")
        if current and (next_side != side or
                        (time - current[-1]).total_seconds() > policy.max_gap_seconds):
            episodes.append((current[0], current[-1], side))
            current = []
        if next_side is not None:
            current.append(time)
        side = next_side
    if current:
        episodes.append((current[0], current[-1], side))
    return [(first, last, side) for first, last, side in episodes
            if (last - first).total_seconds() >= policy.dwell_seconds]


def assess(policy, *, readings, occupancy, start, end, as_of):
    """Build normalized evidence plus provisional holds for one closed window."""
    start, end, as_of = utc(start, "start"), utc(end, "end"), utc(as_of, "cutoff")
    if not start < end <= as_of:
        raise ValueError("require start < end <= cutoff")
    samples = _readings(readings, start, end, as_of)
    lots = _lots(occupancy)
    by_time = {}
    for sample in samples:
        by_time.setdefault(sample.measured_at, []).append(sample)

    trusted = []
    uncertainty = []
    for time, group in by_time.items():
        if any((time - sample.arrived_at).total_seconds() > policy.future_skew_seconds
               for sample in group):
            uncertainty.append((time, "clock_skew"))
        elif any(sample.calibrated is False for sample in group):
            uncertainty.append((time, "calibration_invalid"))
        elif any(sample.calibrated is None for sample in group):
            uncertainty.append((time, "calibration_unknown"))
        elif len({sample.tenths_c for sample in group}) != 1:
            uncertainty.append((time, "sample_disagreement"))
        else:
            trusted.append((time, group[0].tenths_c))

    screen = screen_cold_chain(
        trusted, min_tenths_c=policy.min_tenths_c, max_tenths_c=policy.max_tenths_c,
        max_gap_seconds=policy.max_gap_seconds, start=start, end=end,
    )
    episodes = _excursions(by_time, dict(screen.outside_limit), policy)
    # Uncertain or absent telemetry is not a measured excursion. Use the
    # window as the conservative review interval when the sensor is untrusted.
    risk = [(first, last, f"temperature_{side}") for first, last, side in episodes]
    risk += [(first, last, "telemetry_gap") for first, last in screen.gaps]
    if uncertainty:
        risk.extend((start, end, reason) for reason in sorted({reason for _, reason in uncertainty}))
    if not samples:
        risk.append((start, end, "no_signal"))

    candidates = {}
    for visit in lots:
        reasons = {reason for first, last, reason in risk
                   if visit.entered_at <= last and (visit.left_at is None or first < visit.left_at)}
        if reasons:
            candidates.setdefault((visit.sku, visit.lot), set()).update(reasons)

    evidence = {
        "start": start.isoformat(), "end": end.isoformat(), "cutoff": as_of.isoformat(),
        "readings": [[row.sample_id, row.measured_at.isoformat(), row.arrived_at.isoformat(),
                      row.tenths_c, row.calibrated] for row in samples],
        "occupancy": [[row.sku, row.lot, row.entered_at.isoformat(),
                       row.left_at.isoformat() if row.left_at is not None else None] for row in lots],
    }
    return evidence, {
        "status": "needs_review" if risk else "no_incident",
        "trusted_readings": len(trusted),
        "out_of_range": [[time.isoformat(), temp] for time, temp in screen.outside_limit],
        "uncertain_readings": [[time.isoformat(), reason] for time, reason in uncertainty],
        "intervals": [[first.isoformat(), last.isoformat(), reason] for first, last, reason in risk],
        "hold_candidates": [
            {"sku": sku, "lot": lot, "reasons": sorted(reasons)}
            for (sku, lot), reasons in sorted(candidates.items())
        ],
    }
