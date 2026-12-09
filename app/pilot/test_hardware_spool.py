"""Durability tests for the existing checkout queue and the executor handoff."""

import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from . import checkout, database
from .hardware_execution import AdapterResult, AdapterStatus, HardwareExecutor, Observation, State


SALE = {"store": "shop", "sale_id": "sale-1"}
SCOPE = ("shop", "lane-1", "fixture")


def seed_sale(db, *, bags):
    # Start at the payment boundary, with a frozen synthetic quote.
    db.execute("INSERT INTO sales VALUES (?, ?, ?, ?, 'prepared', 'time')",
               ("shop", "sale-1", '{"actor":"cashier"}', f'{{"due_cents":10,"bags":{bags}}}'))
    return checkout.settle_sale(db, **SALE, actor="cashier", expected_cents=10, simulate="confirmed")


class HardwareSpoolTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite"
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.sale = seed_sale(self.db, bags=2)

    def intent(self, kind="receipt", unit=1):
        job = next(row for row in self.sale["jobs"] if (row["kind"], row["unit"]) == (kind, unit))
        return checkout.DeviceIntent(*SCOPE, job["job_id"], kind, 1 if kind == "bag-dispense" else b"SALE\r\n")

    def read_job(self, intent, db=None):
        return checkout.device_job(self.db if db is None else db, store_id=intent.store_id,
                                   lane_id=intent.lane_id, device_id=intent.device_id, job_id=intent.job_id)

    def claim(self, intent):
        checkout.bind_device_job(self.db, intent)
        return checkout.claim_device_job(self.db, intent, actor="cashier")

    def test_duplicate_submission_and_conflicting_reuse(self):
        ids = [row["job_id"] for row in self.sale["jobs"]]
        self.assertEqual(len(set(ids)), 5)
        self.assertEqual(self.sale, checkout.settle_sale(
            self.db, **SALE, actor="cashier", expected_cents=10, simulate="confirmed",
        ))
        intent = self.intent()
        bound = checkout.bind_device_job(self.db, intent)
        self.assertEqual(checkout.bind_device_job(self.db, replace(intent)), bound)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            self.db.execute("UPDATE fulfillment_jobs SET device_payload = X'41' WHERE job_id = ?",
                            (intent.job_id,))
        for changed in (replace(intent, payload=b"SALE\n"), replace(intent, lane_id="lane-2"),
                        replace(intent, device_id="other"), replace(intent, store_id="other"),
                        replace(intent, kind="bag-print")):
            with self.subTest(changed=changed):
                with self.assertRaises(ValueError):
                    checkout.bind_device_job(self.db, changed)
                with self.assertRaises(ValueError):
                    checkout.claim_device_job(self.db, changed, actor="cashier")
        with self.assertRaisesRegex(ValueError, "hardware-bound"):
            checkout.fulfill_sale(self.db, **SALE, actor="cashier", job="receipt", unit=1, simulate="done")
        self.assertEqual(checkout.claim_device_job(self.db, intent, actor="cashier"), self.read_job(intent).attempt)
        self.assertIsNone(checkout.claim_device_job(self.db, intent, actor="cashier"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM hardware_attempts").fetchone()[0], 1)

    def test_concurrent_claims_across_connections(self):
        intent = self.intent("bag-print")
        checkout.bind_device_job(self.db, intent)
        starting = threading.Barrier(2, timeout=5)

        def claim(actor):
            with closing(database.connect(self.path)) as db:
                starting.wait()
                return checkout.claim_device_job(db, intent, actor=actor)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, ("first", "second")))
        view = self.read_job(intent)
        self.assertEqual([attempt for attempt in results if attempt is not None], [view.attempt])
        self.assertEqual(view.claimed_by, ("first", "second")[results.index(view.attempt)])
        self.assertEqual(view.status, "unknown")
        self.assertIsNotNone(self.claim(self.intent("bag-dispense")))

    def test_binding_and_legacy_dispatch_cannot_both_win(self):
        intent = self.intent()
        starting = threading.Barrier(2, timeout=5)

        def run(action):
            with closing(database.connect(self.path)) as db:
                starting.wait()
                try:
                    return action(db)
                except ValueError:
                    return None

        def simulate(db):
            return checkout.fulfill_sale(db, **SALE, actor="cashier", job="receipt", unit=1, simulate="done")

        with ThreadPoolExecutor(2) as pool:
            bind, legacy = pool.map(run, (lambda db: checkout.bind_device_job(db, intent), simulate))
        self.assertNotEqual(bind is None, legacy is None)
        effects = self.db.execute("SELECT count(*) FROM simulated_device_effects").fetchone()[0]
        if bind is not None:
            self.assertEqual(effects, 0)
            self.assertEqual(self.read_job(intent).status, "pending")
        else:
            self.assertEqual(effects, 1)
            self.assertEqual(legacy["status"], "done")

    def test_restart_after_claim_does_not_rearm_job(self):
        intent = self.intent("bag-dispense")
        attempt = self.claim(intent)
        self.db.close()
        with closing(database.connect(self.path)) as restarted:
            current = self.read_job(intent, restarted)
            self.assertEqual(current.intent, intent)
            self.assertEqual(current.attempt, attempt)
            self.assertEqual(current.status, "unknown")
            self.assertIsNone(current.observation)
            self.assertIsNone(checkout.claim_device_job(restarted, intent, actor="cashier"))
            queue = checkout.checkout_queue(restarted, store="shop")
            self.assertEqual([sale["sale_id"] for sale in queue], ["sale-1"])
            self.assertEqual(checkout.bind_device_job(restarted, intent), current)

    def test_failed_outcome_write_keeps_evidence_in_executor_and_rolls_back(self):
        intent = self.intent("bag-dispense")
        attempt = self.claim(intent)
        executor = HardwareExecutor()
        self.addCleanup(executor.close, 5)
        called = []
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def invoke(key):
            # A different connection can take the write lock during the callback.
            with closing(database.connect(self.path)) as other, database.write(other):
                called.append(self.read_job(intent, other).attempt)
            started.set()
            if not release.wait(5):
                raise RuntimeError("test never released callback")
            return AdapterResult(AdapterStatus.OK, 1)

        executor.submit(attempt, invoke)
        self.assertTrue(started.wait(5))
        deadline = executor.wait(attempt, 0)
        self.assertEqual(deadline, Observation(attempt, State.UNCERTAIN, "deadline", False))
        checkout.record_device_observation(self.db, deadline)
        release.set()
        outcome = executor.wait(attempt, 5)
        self.assertEqual(called, [attempt])
        self.assertEqual(outcome.result, AdapterResult(AdapterStatus.OK, 1))
        # Fail after the evidence and status updates, not just before them.
        self.db.execute("""CREATE TRIGGER reject_outcome BEFORE INSERT ON checkout_events
            WHEN NEW.action = 'hardware-observation'
            BEGIN SELECT RAISE(ABORT, 'outcome write failed'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "outcome write failed"):
            checkout.record_device_observation(self.db, outcome)
        self.assertFalse(self.db.in_transaction)
        with closing(database.connect(self.path)) as other:
            view = self.read_job(intent, other)
            self.assertEqual(view.status, "unknown")
            self.assertEqual(view.observation, deadline)
            self.assertIsNone(checkout.claim_device_job(other, intent, actor="cashier"))
        self.assertIs(executor.wait(attempt, 0), outcome)
        self.db.execute("DROP TRIGGER reject_outcome")
        view = checkout.record_device_observation(self.db, outcome)
        executor.acknowledge(outcome)
        self.assertEqual(view.status, "done")
        self.assertEqual(view.observation, outcome)
        with closing(database.connect(self.path)) as other:
            self.assertEqual(self.read_job(intent, other), view)
        replay = checkout.record_device_observation(self.db, outcome)
        self.assertEqual(replay, view)
        audit = self.db.execute(
            "SELECT detail FROM checkout_events WHERE action = 'hardware-observation' ORDER BY seq",
        )
        self.assertEqual([json.loads(row["detail"])["final"] for row in audit], [False, True])

    def test_late_evidence_does_not_erase_final_or_confirmed_count(self):
        intent = self.intent("bag-dispense")
        attempt = self.claim(intent)
        waiting = Observation(attempt, State.UNCERTAIN, "deadline", False)
        self.assertEqual(checkout.record_device_observation(self.db, waiting).observation, waiting)
        confirmed = Observation(attempt, State.UNCERTAIN, "sdk-result", True,
                                AdapterResult(AdapterStatus.UNCERTAIN, 1))
        current = checkout.record_device_observation(self.db, confirmed)
        self.assertEqual(current.status, "unknown")
        self.assertEqual(current.observation, confirmed)
        self.assertEqual(current.evidence_source, "executor")
        self.assertEqual(checkout.record_device_observation(self.db, waiting), current)
        with self.assertRaisesRegex(ValueError, "conflicting final"):
            checkout.record_device_observation(self.db, replace(confirmed, result=AdapterResult(AdapterStatus.UNCERTAIN)))
        for key in (replace(attempt, attempt_id="other"), replace(attempt, device_id="other"),
                    replace(attempt, lane_id="other"), replace(attempt, store_id="other")):
            with self.assertRaises(ValueError):
                checkout.record_device_observation(self.db, replace(confirmed, key=key))
        self.assertEqual(self.read_job(intent), current)
        with self.assertRaises(ValueError):
            self.read_job(replace(intent, lane_id="other"))
        for view in (checkout.show_sale(self.db, **SALE), checkout.checkout_queue(self.db, store="shop")[0]):
            self.assertFalse(any(event["action"].startswith("hardware-") for event in view["events"]))

    def test_lost_print_ack_and_proven_non_dispatch_both_block_replay(self):
        print_job = self.intent()
        attempt = self.claim(print_job)
        lost = Observation(attempt, State.UNCERTAIN, "sdk-result", True, AdapterResult(AdapterStatus.UNCERTAIN))
        executor = HardwareExecutor()
        self.addCleanup(executor.close, 5)
        executor.submit(attempt, lambda _: lost.result)
        result = executor.wait(attempt, 5)
        self.assertEqual(result, lost)
        self.assertEqual(checkout.record_device_observation(self.db, result).status, "unknown")
        executor.acknowledge(result)
        self.assertIsNone(checkout.claim_device_job(self.db, print_job, actor="cashier"))
        bag_print = self.intent("bag-print")
        attempt = self.claim(bag_print)
        denied = Observation(attempt, State.NOT_DISPATCHED, "admission-rejected", True)
        current = checkout.record_device_observation(self.db, denied)
        self.assertEqual(current.status, "unknown")
        self.assertEqual(current.evidence_source, "host-admission")
        self.assertIsNone(checkout.claim_device_job(self.db, bag_print, actor="cashier"))

    def test_rejects_malformed_payload_and_result(self):
        with self.assertRaises(ValueError):
            checkout.bind_device_job(self.db, replace(self.intent(), payload=b"\x1b@"))
        for count in (True, 0, 2):
            with self.assertRaises(ValueError):
                checkout.bind_device_job(self.db, replace(self.intent("bag-dispense"), payload=count))
        bag = self.intent("bag-dispense")
        attempt = self.claim(bag)
        for result in (AdapterResult(AdapterStatus.OK), AdapterResult(AdapterStatus.PARTIAL, 1)):
            with self.assertRaisesRegex(ValueError, "immutable intent"):
                checkout.record_device_observation(self.db, Observation(attempt, State.RETURNED, "sdk-result", True, result))
        self.assertIsNone(self.read_job(bag).observation)
        self.assertEqual(self.read_job(bag).status, "unknown")


class SpoolMigrationTest(unittest.TestCase):
    def test_v3_upgrade_preserves_legacy_effects_and_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "v3.sqlite"
            with closing(sqlite3.connect(path)) as old, old:
                old.execute("PRAGMA foreign_keys = ON")
                old.execute(f"PRAGMA application_id = {database._APPLICATION_ID}")
                old.execute("PRAGMA user_version = 3")
                for ddl in database._SCHEMA + database._INVENTORY_SCHEMA + database._CHECKOUT_SCHEMA:
                    old.execute(ddl)
                old.execute("INSERT INTO sales VALUES ('shop', 'sale-1', '{}', '{}', 'committed', 'time')")
                old.executemany("INSERT INTO fulfillment_jobs VALUES ('shop', 'sale-1', ?, 1, ?)",
                                [("receipt", "unknown"), ("bag-print", "pending"), ("bag-dispense", "done")])
                old.execute("INSERT INTO simulated_device_effects VALUES ('shop', 'sale-1', 'receipt', 1)")
            with closing(database.connect(path)) as upgraded:
                self.assertEqual(upgraded.execute("PRAGMA user_version").fetchone()[0], 5)
                self.assertEqual(upgraded.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
                jobs = checkout.show_sale(upgraded, **SALE)["jobs"]
                self.assertEqual({row["kind"]: row["status"] for row in jobs},
                                 {"receipt": "unknown", "bag-print": "pending", "bag-dispense": "done"})
                self.assertEqual(len({row["job_id"] for row in jobs}), 3)
                self.assertEqual(upgraded.execute("SELECT count(*) FROM hardware_attempts").fetchone()[0], 0)
                receipt = next(row for row in jobs if row["kind"] == "receipt")
                with self.assertRaisesRegex(ValueError, "pending job"):
                    checkout.bind_device_job(upgraded, checkout.DeviceIntent(*SCOPE, receipt["job_id"],
                                                                            "receipt", b"SALE"))
                self.assertEqual(checkout.fulfill_sale(upgraded, **SALE, actor="cashier", job="receipt",
                                                       unit=1, simulate="reconcile")["status"], "done")
            with closing(database.connect(path)) as restarted:
                self.assertEqual([j["job_id"] for j in checkout.show_sale(restarted, **SALE)["jobs"]],
                                 [j["job_id"] for j in jobs])


if __name__ == "__main__":
    unittest.main()
