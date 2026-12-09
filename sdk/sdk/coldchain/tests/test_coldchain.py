from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sdk.coldchain import (
    CapabilityError, Conflict, Monitor, Occupancy, Policy, Reading,
)
from sdk.coldchain.telemetry import assess
from sdk.storage.kwikmart_storage import MemoryAdapter, SQLiteAdapter


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


POLICY = Policy(
    policy_id="frozen-a", min_tenths_c=-100, max_tenths_c=0,
    dwell_seconds=60, max_gap_seconds=600, future_skew_seconds=30,
)


def reading(sample_id, seconds, tenths_c, *, arrived=None, calibrated=True):
    return Reading(sample_id, at(seconds), at(seconds if arrived is None else arrived),
                   tenths_c, calibrated)


def lot(sku, entered, left=None):
    return Occupancy(sku, sku + "-lot", at(entered), None if left is None else at(left))


def run(readings, occupancy=(), *, start=0, end=600, as_of=700, policy=POLICY):
    return assess(policy, readings=readings, occupancy=occupancy,
                  start=at(start), end=at(end), as_of=at(as_of))


class TelemetryTest(unittest.TestCase):
    def test_sustained_excursion_is_not_threshold_jitter(self):
        jitter = [reading("j0", 0, -10), reading("j1", 60, 5), reading("j2", 120, -10),
                  reading("j3", 180, 5), reading("j4", 240, -10)]
        _, result = run(jitter, [lot("milk", -10)])
        self.assertEqual(result["status"], "no_incident")
        self.assertEqual(result["hold_candidates"], [])
        self.assertEqual(len(result["out_of_range"]), 2)

        sustained = [reading("s0", 0, -10), reading("s1", 60, 5), reading("s2", 120, 5),
                     reading("s3", 180, 5), reading("s4", 240, -10)]
        _, result = run(sustained, [lot("milk", -10)])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["intervals"],
                         [[at(60).isoformat(), at(180).isoformat(), "temperature_high"]])
        self.assertEqual(result["hold_candidates"],
                         [{"sku": "milk", "lot": "milk-lot", "reasons": ["temperature_high"]}])

    def test_dwell_requires_sustained_duration(self):
        brief = [reading("b0", 0, -10), reading("b1", 30, 5), reading("b2", 60, -10)]
        _, result = run(brief, [lot("milk", -10)])
        self.assertEqual(result["status"], "no_incident")

        sustained = [reading("d0", 0, -10), reading("d1", 30, 5), reading("d2", 90, 5),
                     reading("d3", 150, -10)]
        _, result = run(sustained, [lot("milk", -10)])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["intervals"],
                         [[at(30).isoformat(), at(90).isoformat(), "temperature_high"]])

    def test_clock_skew_and_stale_signal_are_uncertainty(self):
        skewed = [reading("k0", 300, 5, arrived=100)]
        _, result = run(skewed, [lot("milk", -10)])
        self.assertEqual(result["uncertain_readings"],
                         [[at(300).isoformat(), "clock_skew"]])
        self.assertEqual(result["trusted_readings"], 0)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["hold_candidates"][0]["reasons"], ["clock_skew"])

        stale = [reading("g0", 100, -10)]
        _, result = run(stale, [lot("milk", -10)], end=1200, as_of=1300)
        self.assertEqual(result["intervals"],
                         [[at(100).isoformat(), at(1200).isoformat(), "telemetry_gap"]])
        self.assertEqual(result["hold_candidates"][0]["reasons"], ["telemetry_gap"])

    def test_conflicting_duplicate_sample_ids_are_rejected(self):
        conflict = [reading("dup", 100, 5), reading("dup", 100, -10)]
        with self.assertRaises(ValueError):
            run(conflict)
        with self.assertRaises(ValueError):
            run([reading("late", 800, -10)])
        with self.assertRaises(ValueError):
            run([reading("future", 100, -10, arrived=800)])

    def test_uncalibrated_and_unknown_calibration_need_review(self):
        readings = [reading("u0", 0, 30, calibrated=False),
                    reading("u1", 300, 30, calibrated=None)]
        _, result = run(readings, [lot("milk", -10)])
        self.assertEqual(result["trusted_readings"], 0)
        self.assertEqual(result["out_of_range"], [])
        self.assertEqual(result["uncertain_readings"], [
            [at(0).isoformat(), "calibration_invalid"],
            [at(300).isoformat(), "calibration_unknown"],
        ])
        self.assertEqual(result["hold_candidates"][0]["reasons"],
                         ["calibration_invalid", "calibration_unknown"])

    def test_no_signal_is_not_a_measured_excursion(self):
        _, result = run([], [lot("milk", -10)])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["intervals"],
                         [[at(0).isoformat(), at(600).isoformat(), "no_signal"]])
        self.assertEqual(result["hold_candidates"][0]["reasons"], ["no_signal"])
        _, result = run([])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["hold_candidates"], [])

    def test_out_of_order_and_repeated_delivery_are_normalized(self):
        evidence, result = run([
            reading("r2", 120, -10),
            reading("r1", 60, -10, arrived=200),
            reading("r1", 60, -10, arrived=300),
            reading("r0", 0, -10),
        ])
        self.assertEqual([row[0] for row in evidence["readings"]], ["r0", "r1", "r2"])
        self.assertEqual(evidence["readings"][1][2], at(200).isoformat())
        self.assertEqual(result["trusted_readings"], 3)

    def test_occupancy_overlap_includes_lot_moved_mid_excursion(self):
        readings = [reading("e0", 100, 5), reading("e1", 200, 5), reading("e2", 300, 5)]
        _, result = run(readings, [
            lot("a", 100, 200),
            lot("b", 200),
            lot("c", 350),
            lot("d", 0, 100),
        ])
        self.assertEqual([row["sku"] for row in result["hold_candidates"]], ["a", "b"])

    def test_recovery_does_not_release_a_hold(self):
        readings = [reading("x0", 60, 5), reading("x1", 120, 5), reading("x2", 180, -10)]
        _, result = run(readings, [lot("milk", -10)])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["hold_candidates"][0]["reasons"], ["temperature_high"])


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor(MemoryAdapter())
        self.scope = dict(store_id="store-a", zone_id="freezer-1", window_id="window-1")
        self.excursion = [reading("m0", 60, 5), reading("m1", 120, 5),
                          reading("m2", 180, 5)]

    def record(self, **overrides):
        values = dict(
            **self.scope, device_id="probe-1", collector="sensor-op", policy=POLICY,
            start=at(0), end=at(600), as_of=at(700),
            readings=self.excursion, occupancy=[lot("milk", -10)],
            grants=("coldchain.record",),
        )
        values.update(overrides)
        return self.monitor.record(**values)

    def test_record_replay_is_idempotent_and_conflicts_are_reported(self):
        first = self.record()
        second = self.record()
        self.assertEqual(first.revision, second.revision)
        self.assertEqual(first.status, "needs_review")
        with self.assertRaises(Conflict):
            self.record(readings=[reading("m0", 60, -10)])

    def test_review_requires_a_different_reviewer_and_current_revision(self):
        observation = self.record()
        hold_id = observation.data["hold_candidates"][0]["hold_id"]
        base = dict(**self.scope, reviewer="lead", evidence_ref="incident-7",
                    decisions={hold_id: "request_release"},
                    grants=("coldchain.review",))
        with self.assertRaises(CapabilityError):
            self.monitor.review(expected_revision=1, **(base | {"reviewer": "sensor-op"}))
        with self.assertRaises(Conflict):
            self.monitor.review(expected_revision=2, **base)
        with self.assertRaises(ValueError):
            self.monitor.review(expected_revision=1, **(base | {"decisions": {}}))

        reviewed = self.monitor.review(expected_revision=1, **base)
        self.assertEqual(reviewed.status, "reviewed")
        self.assertEqual(reviewed.data["review"]["decisions"], {hold_id: "request_release"})
        self.assertEqual(self.monitor.review(expected_revision=1, **base).revision,
                         reviewed.revision)
        with self.assertRaises(Conflict):
            self.monitor.review(expected_revision=1, **(base | {
                "decisions": {hold_id: "keep_held"}}))

    def test_no_incident_window_cannot_be_reviewed(self):
        observation = self.record(readings=[reading("n0", 0, -10)])
        self.assertEqual(observation.status, "no_incident")
        with self.assertRaises(ValueError):
            self.monitor.review(**self.scope, expected_revision=1, reviewer="lead",
                                evidence_ref="incident-8", decisions={},
                                grants=("coldchain.review",))

    def test_store_isolation_and_capability_grants(self):
        self.record()
        self.assertEqual(len(list(self.monitor.pending(
            store_id="store-a", grants=("coldchain.read",)))), 1)
        self.assertEqual(list(self.monitor.pending(
            store_id="store-b", grants=("coldchain.read",))), [])
        self.assertIsNone(self.monitor.get(
            store_id="store-b", zone_id="freezer-1", window_id="window-1",
            grants=("coldchain.read",)))
        with self.assertRaises(CapabilityError):
            self.record(grants=())
        with self.assertRaises(CapabilityError):
            self.monitor.pending(store_id="store-a")

    def test_sqlite_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "coldchain.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                Monitor(adapter).record(
                    **self.scope, device_id="probe-1", collector="sensor-op",
                    policy=POLICY, start=at(0), end=at(600), as_of=at(700),
                    readings=self.excursion, occupancy=[lot("milk", -10)],
                    grants=("coldchain.record",))
            finally:
                adapter.close()
            adapter = SQLiteAdapter(path)
            try:
                observation = Monitor(adapter).get(
                    **self.scope, grants=("coldchain.read",))
            finally:
                adapter.close()
            self.assertEqual(observation.status, "needs_review")


if __name__ == "__main__":
    unittest.main()
