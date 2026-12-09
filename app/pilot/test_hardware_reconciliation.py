"""Training review through the pilot CLI, fake executor and real SQLite spool."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from . import checkout, database, hardware_reconciliation as review
from .hardware_execution import AdapterResult, AdapterStatus, HardwareExecutor, Observation, State


class HardwareReconciliationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite"
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO items VALUES ('shop', 'sku', 'gfr', 'each')")
        self.db.execute("INSERT INTO sales VALUES ('shop', 'sale', '{}', ?, 'prepared', 'time')",
                        ('{"due_cents":10,"bags":2}',))
        self.db.execute("INSERT INTO checkout_allocations VALUES "
                        "('shop', 'sale', 'sku', 'lot', 'shelf', 1, 'active')")
        self.sale = checkout.settle_sale(self.db, store="shop", sale_id="sale", actor="cashier",
                                         expected_cents=10, simulate="confirmed")

    def claim(self, kind, unit=1):
        job_id = next(j["job_id"] for j in self.sale["jobs"] if (j["kind"], j["unit"]) == (kind, unit))
        intent = checkout.DeviceIntent("shop", "lane", "device", job_id, kind,
                                       1 if kind == "bag-dispense" else b"SALE")
        checkout.bind_device_job(self.db, intent)
        return intent, checkout.claim_device_job(self.db, intent, actor="cashier")

    def snapshot(self):
        return {table: [tuple(row) for row in self.db.execute(f"SELECT * FROM {table}")]
                for table in ("sales", "tenders", "simulated_tenders", "checkout_allocations",
                              "movements", "fulfillment_jobs", "hardware_attempts", "simulated_device_effects")}

    def cli(self, command, key, *options, simulate=True):
        flags = ["--simulate"] if simulate else []
        return subprocess.run(
            [sys.executable, "-B", "-m", "app.pilot", "--db", str(self.path), command, *flags,
             "--store", key.store_id, "--lane", key.lane_id, "--device", key.device_id,
             "--job-id", key.job_id, "--attempt-id", key.attempt_id, *options],
            capture_output=True, text=True, timeout=5,
        )

    def output(self, command, key, *options):
        result = self.cli(command, key, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def record(self, key, **options):
        return review.record_review(self.db, key=key, simulate=True, **{
            "review_id": "review-1", "reviewer": "reviewer", "source": "training-inspection",
            "evidence_ref": "fixture-1", "finding": "uncertain", **options,
        })

    def authorize(self, key, **options):
        return review.authorize_followup(self.db, key=key, simulate=True, **{
            "review_id": "review-1", "authorization_id": "approval-1", "approver": "manager",
            "action": "bag-remainder", **options,
        })

    def show(self, key):
        return review.show_review(self.db, key=key, simulate=True)

    def test_lost_print_ack_review_and_reprint_through_cli(self):
        intent, key = self.claim("receipt")
        called = []

        def print_loses_ack(attempt):
            called.append(attempt.job_id)
            return AdapterResult(AdapterStatus.UNCERTAIN)

        executor = HardwareExecutor()
        self.addCleanup(executor.close, 5)
        executor.submit(key, print_loses_ack)
        evidence = executor.wait(key, 5)
        checkout.record_device_observation(self.db, evidence)
        executor.acknowledge(evidence)
        before = self.snapshot()
        fields = ("--review-id", "review-1", "--reviewer", "attendant", "--source", "training-inspection",
                  "--evidence-ref", "tray-1", "--finding", "uncertain")
        refused = self.cli("record-device-review", key, *fields, simulate=False)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--simulate", refused.stderr)
        recorded = self.output("record-device-review", key, *fields)
        self.assertEqual(recorded, self.output("record-device-review", key, *fields))
        approval = ("--review-id", "review-1", "--authorization-id", "approve-copy", "--approver", "manager",
                    "--action", "reprint")
        authorized = self.output("authorize-device-followup", key, *approval)
        self.assertEqual(authorized, self.output("authorize-device-followup", key, *approval))
        self.assertNotEqual(authorized["followup_id"], key.job_id)
        self.assertFalse(authorized["dispatchable"])
        status = self.output("show-device-review", key)
        self.assertEqual((status["spool_status"], status["assessment"]), ("unknown", "uncertain"))
        self.assertEqual(status["reviews"], [{field: recorded[field] for field in
                         ("review_id", "reviewer", "source", "evidence_ref", "finding", "recorded_at")}])
        self.assertEqual(status["followup"], authorized)
        self.assertNotIn("payload", status)
        self.assertIsNone(checkout.claim_device_job(self.db, intent, actor="cashier"))
        with self.assertRaises(ValueError):
            checkout.claim_device_job(self.db, replace(intent, job_id=authorized["followup_id"]), actor="cashier")
        self.assertEqual(called, [key.job_id])
        self.assertEqual(self.snapshot(), before)

    def test_partial_jam_needs_positive_readback_and_separate_bag_authorization(self):
        _, delivered = self.claim("bag-dispense", 1)
        jammed_intent, jammed = self.claim("bag-dispense", 2)
        checkout.record_device_observation(self.db, Observation(
            delivered, State.RETURNED, "sdk-result", True, AdapterResult(AdapterStatus.OK, 1)))
        checkout.record_device_observation(self.db, Observation(
            jammed, State.UNCERTAIN, "deadline", False))
        zero = dict(review_id="zero", source="simulated-readback", finding="not-delivered")
        with self.assertRaisesRegex(ValueError, "record final execution evidence"):
            self.record(jammed, **zero)
        self.assertIsNone(self.show(jammed)["confirmed_bags"])
        # The next ordinal jammed. SDK UNAVAILABLE/0 alone cannot distinguish jam from non-invocation.
        checkout.record_device_observation(self.db, Observation(
            jammed, State.RETURNED, "sdk-result", True, AdapterResult(AdapterStatus.UNAVAILABLE)))
        self.record(jammed)
        self.assertIsNone(self.show(jammed)["confirmed_bags"])
        with self.assertRaisesRegex(ValueError, "positive simulated"):
            self.authorize(jammed)
        self.record(jammed, **zero)
        before = self.snapshot()
        self.assertEqual(self.show(delivered)["confirmed_bags"], 1)
        self.assertEqual(self.show(jammed)["confirmed_bags"], 0)
        for options in (dict(review_id="zero", approver="reviewer"), dict(review_id="review-1")):
            with self.assertRaisesRegex(ValueError, "separate approver"):
                self.authorize(jammed, **options)
        authorized = self.authorize(jammed, review_id="zero")
        self.assertEqual((authorized["unit"], authorized["bag_quantity"]), (2, 1))
        self.assertEqual(authorized, self.authorize(jammed, review_id="zero"))
        with self.assertRaisesRegex(ValueError, "different training follow-up"):
            self.authorize(jammed, review_id="zero", authorization_id="try-again")
        self.assertIsNone(checkout.claim_device_job(self.db, jammed_intent, actor="cashier"))
        self.assertEqual(self.snapshot(), before)

    def test_late_evidence_preserves_audit_and_reports_conflict(self):
        _, key = self.claim("bag-dispense")
        waiting = Observation(key, State.UNCERTAIN, "deadline", False)
        checkout.record_device_observation(self.db, waiting)
        first = self.record(key)
        self.assertEqual(self.show(key)["assessment"], "uncertain")
        checkout.record_device_observation(self.db, Observation(
            key, State.RETURNED, "sdk-result", True, AdapterResult(AdapterStatus.OK, 1)))
        checkout.record_device_observation(self.db, waiting)
        self.assertEqual(first, self.record(key))
        self.assertEqual(self.show(key)["assessment"], "confirmed")
        self.record(key, review_id="zero", finding="not-delivered", source="simulated-readback")
        shown = self.show(key)
        self.assertEqual((shown["spool_status"], shown["assessment"], shown["confirmed_bags"]),
                         ("done", "conflict", 1))
        self.assertEqual(shown["executor_evidence"]["status"], "OK")
        self.assertEqual(len(shown["reviews"]), 2)
        with self.assertRaisesRegex(ValueError, "conflicting evidence"):
            self.authorize(key, review_id="zero")

    def test_late_print_ack_leaves_earlier_reprint_record_inert(self):
        _, key = self.claim("receipt")
        self.record(key)
        authorized = self.authorize(key, action="reprint")
        checkout.record_device_observation(self.db, Observation(
            key, State.RETURNED, "sdk-result", True, AdapterResult(AdapterStatus.OK)))
        shown = self.show(key)
        self.assertEqual((shown["spool_status"], shown["assessment"]), ("done", "confirmed"))
        self.assertEqual(shown["followup"], authorized)
        self.assertFalse(authorized["dispatchable"])
        self.assertEqual(authorized, self.authorize(key, action="reprint"))

    def test_scope_and_concurrent_identical_review_requests(self):
        _, key = self.claim("receipt")
        for field in ("store_id", "lane_id", "device_id", "job_id", "attempt_id"):
            changed = replace(key, **{field: "other"})
            for call in (self.show, self.record, self.authorize):
                with self.subTest(field=field, call=call.__name__), self.assertRaises(ValueError):
                    call(changed)
        starting = threading.Barrier(2, timeout=5)

        def record(_):
            with closing(database.connect(self.path)) as db:
                starting.wait()
                return review.record_review(db, key=key, simulate=True, review_id="review-1",
                                            reviewer="reviewer", source="training-inspection",
                                            evidence_ref="fixture-1", finding="uncertain")

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(record, range(2))
        self.assertEqual(first, second)
        with self.assertRaisesRegex(ValueError, "conflicting reuse"):
            self.record(key, evidence_ref="different")
        self.assertEqual(len(self.show(key)["reviews"]), 1)
        self.assertIsNone(self.show(key)["followup"])

    def test_v4_upgrade_leaves_original_claim_and_evidence_unchanged(self):
        _, key = self.claim("receipt")
        checkout.record_device_observation(self.db, Observation(key, State.UNCERTAIN, "deadline", False))
        before = self.snapshot()
        with database.write(self.db):
            self.db.execute("DROP TABLE hardware_training_followups")
            self.db.execute("DROP TABLE hardware_reviews")
            self.db.execute("PRAGMA user_version = 4")
        with closing(database.connect(self.path)) as upgraded:
            self.assertEqual(upgraded.execute("PRAGMA user_version").fetchone()[0], 5)
            self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
            shown = review.show_review(upgraded, key=key, simulate=True)
            self.assertEqual((shown["spool_status"], shown["assessment"], shown["reviews"]),
                             ("unknown", "uncertain", []))
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
