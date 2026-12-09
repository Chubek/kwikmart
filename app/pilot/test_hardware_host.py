"""Cross-module offline host tests with on-disk checkout and fake hardware."""

import os
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from . import checkout, database, hardware_reconciliation, stock
from .hardware_execution import AdapterResult, AdapterStatus, AdmissionError, HardwareExecutor, State
from .hardware_fixture import NativeFixture
from .hardware_host import OfflineHardwareHost
from .test_hardware_spool import SALE, seed_sale


class HardwareHostTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite"
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.sale = seed_sale(self.db, bags=2)
        self.intents = self.routes(self.sale)
        self.calls = []

    @staticmethod
    def routes(sale):
        return {(job["kind"], job["unit"]): checkout.DeviceIntent(
            sale["store"], "lane-1", "dispenser" if job["kind"] == "bag-dispense" else "printer",
            job["job_id"], job["kind"], 1 if job["kind"] == "bag-dispense" else b"SALE 10\n",
        ) for job in sale["jobs"]}

    @staticmethod
    def scope(intent):
        return intent.store_id, intent.lane_id, intent.device_id

    def host(self, invoke=None, *, grants=None, routes=None, db=None):
        routes = list(self.intents.values()) if routes is None else routes
        if grants is None:
            grants = {(*self.scope(intent), intent.kind) for intent in routes}
        host = OfflineHardwareHost(
            self.db if db is None else db, routes=routes, grants=grants,
            fixtures={self.scope(intent): invoke or self.ok for intent in routes},
        )
        self.addCleanup(host.close, 5)
        return host

    def ok(self, intent):
        self.calls.append(intent)
        return AdapterResult(AdapterStatus.OK, int(intent.kind == "bag-dispense"))

    def dispatch(self, host, kind="receipt", unit=1, timeout=5):
        return host.dispatch(job_id=self.intents[kind, unit].job_id, actor="cashier", timeout=timeout)

    def test_denies_missing_route_binding_and_cross_scope_before_claim(self):
        intent = self.intents["receipt", 1]
        grant = (*self.scope(intent), intent.kind)
        for changed in (None, ("other", *grant[1:]), (grant[0], "lane-2", *grant[2:]),
                        (*grant[:2], "other-printer", grant[3]), (*grant[:3], "bag-print")):
            with self.subTest(grant=changed), self.assertRaises(PermissionError):
                self.dispatch(self.host(grants=() if changed is None else [changed]))
        with self.assertRaises(PermissionError):
            self.dispatch(self.host(routes=[]))
        with self.assertRaises(PermissionError):
            self.dispatch(OfflineHardwareHost(self.db, routes=[intent], grants=[grant], fixtures={}))
        changed = replace(intent, store_id="other-shop")
        with self.assertRaises(ValueError):
            self.dispatch(self.host(routes=[changed]))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM hardware_attempts").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(lane_id) FROM fulfillment_jobs").fetchone()[0], 0)
        first = self.dispatch(self.host())
        for changed in (replace(intent, lane_id="lane-2"), replace(intent, device_id="other"),
                        replace(intent, kind="bag-print"), replace(intent, payload=b"different")):
            with self.assertRaises(ValueError):
                self.dispatch(self.host(routes=[changed]))
        self.assertEqual(self.calls, [first.intent])

    def test_timeout_and_write_failure_preserve_late_evidence(self):
        entered, release = threading.Event(), threading.Event()

        def invoke(intent):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("fixture not released")
            return self.ok(intent)

        host = self.host(invoke)
        wait = HardwareExecutor.wait

        def expire_after_start(worker, key, _timeout):
            self.assertTrue(entered.wait(5))
            return wait(worker, key, 0)

        try:
            # Keep the first evidence write from clearing the attempt. Expire
            # the wait only once the fixture is known to be running.
            with (patch.object(HardwareExecutor, "wait", expire_after_start),
                  patch.object(checkout, "record_device_observation", side_effect=OSError("failed write"))):
                with self.assertRaises(OSError):
                    self.dispatch(host)
            key, = host.pending_evidence()
            waiting = host.poll(key, timeout=0)
            self.assertEqual((waiting.status, waiting.observation.state, waiting.observation.final),
                             ("unknown", State.UNCERTAIN, False))
            with self.assertRaises(AdmissionError):
                self.dispatch(host, "bag-print")
        finally:
            release.set()
        final = host.poll(key, timeout=5)
        self.assertEqual((final.status, final.observation.result.status), ("done", AdapterStatus.OK))
        self.assertEqual(self.dispatch(host), final)
        self.assertEqual(self.calls, [final.intent])

    def test_restart_does_not_dispatch_claim_without_result(self):
        intent = self.intents["bag-dispense", 1]
        checkout.bind_device_job(self.db, intent)
        key = checkout.claim_device_job(self.db, intent, actor="before-crash")
        with closing(database.connect(self.path)) as db:
            current = self.dispatch(self.host(db=db), "bag-dispense")
            self.assertEqual((current.status, current.attempt, current.observation), ("unknown", key, None))
        self.assertEqual(self.calls, [])

    def test_receipt_only_copy_with_distinct_grant_and_durable_retry(self):
        def lost_first(intent):
            if intent == self.intents["receipt", 1]:
                self.calls.append(intent)
                return AdapterResult(AdapterStatus.UNCERTAIN)
            return self.ok(intent)

        host = self.host(lost_first)
        original = self.dispatch(host)
        key = original.attempt
        options = dict(original=key, approval_id="offline-copy-1", actor="manager", timeout=5)
        with self.assertRaises(PermissionError):
            host.reprint_receipt(**options)
        hardware_reconciliation.record_review(self.db, key=key, simulate=True, review_id="review",
                                               reviewer="cashier", source="training-inspection",
                                               evidence_ref="tray", finding="uncertain")
        training = hardware_reconciliation.authorize_followup(
            self.db, key=key, simulate=True, review_id="review", authorization_id="training-approval",
            approver="manager", action="reprint",
        )
        grant = (*self.scope(original.intent), "receipt-reprint")
        copier = self.host(grants=[grant])
        with self.assertRaises(PermissionError):
            copier.dispatch(job_id=training["followup_id"], actor="manager", timeout=5)
        with self.assertRaises(ValueError):
            copier.reprint_receipt(**{**options, "approval_id": training["followup_id"]})
        with self.assertRaises(ValueError):
            copier.reprint_receipt(**{**options, "original": replace(key, lane_id="lane-2")})
        copy = copier.reprint_receipt(**options)
        self.assertEqual((copy.status, copy.unit, copy.intent.kind, copy.intent.payload),
                         ("done", 2, "receipt", b"COPY\nSALE 10\n"))
        self.assertNotEqual(copy.intent.job_id, original.intent.job_id)
        with self.assertRaises(ValueError):
            copier.reprint_receipt(**{**options, "approval_id": "different"})
        with closing(database.connect(self.path)) as db:
            self.assertEqual(self.host(grants=[grant], db=db).reprint_receipt(**options), copy)
        bypass = self.host(routes=[copy.intent])
        with self.assertRaises(PermissionError):
            bypass.dispatch(job_id=copy.intent.job_id, actor="manager", timeout=5)
        with self.assertRaisesRegex(ValueError, "hardware-bound"):
            checkout.fulfill_sale(self.db, **SALE, actor="cashier", job="receipt", unit=2, simulate="done")
        self.assertEqual(self.dispatch(host), original)
        self.assertEqual(self.calls, [original.intent, copy.intent])
        self.assertEqual(self.db.execute("SELECT count(*) FROM simulated_tenders").fetchone()[0], 1)
        self.assertFalse(hardware_reconciliation.show_review(self.db, key=key, simulate=True)
                         ["followup"]["dispatchable"])

    @unittest.skipUnless(os.getenv("KWIK_TEST_POS") and os.getenv("KWIK_TEST_HARDWARE"),
                         "requires CMake-built POS and hardware fixture bridges")
    def test_native_pos_commit_print_and_partial_bag_fulfillment(self):
        key = {"store": "native-shop", "sale_id": "native-sale"}
        # Imported synthetic stock: receive three, then move them to the shelf.
        self.db.executescript("""
            INSERT INTO items VALUES ('native-shop', 'sku', 'gfr', 'each');
            INSERT INTO orders (store, po, sku, expected_cases, units_per_case,
                                case_cost_cents, accepted_cases)
            VALUES ('native-shop', 'po', 'sku', 1, 3, 10, 1);
            INSERT INTO receipts VALUES ('native-shop', 'receive', 'po', 'sku', 'lot', 'back',
                                         1, 0, 3, 'receiver', NULL, 'time');
            INSERT INTO movements (store, operation_id, sku, lot, location, quantity)
            VALUES ('native-shop', 'receive', 'sku', 'lot', 'back', 3);
            INSERT INTO inventory_actions VALUES ('native-shop', 'fill', 'sku', '{}', '{}', 'time');
            INSERT INTO refills VALUES ('native-shop', 'fill', 'sku', 'lot', 'back', 'shelf', 3);
        """)
        bridge = os.environ["KWIK_TEST_POS"]
        row = ("tag-1", "sku", "lot", "shelf", 10)
        prepared = checkout.prepare_sale(self.db, bridge, **key, actor="cashier", scans=[row, row], bags=2)
        self.assertEqual((prepared["status"], prepared["quote"]["units"], prepared["jobs"]), ("prepared", 1, []))
        settle = dict(**key, actor="cashier", expected_cents=10)
        self.assertEqual(checkout.settle_sale(self.db, **settle, simulate="lost")["jobs"], [])
        sale = checkout.reconcile_sale(self.db, **key, actor="cashier")
        self.assertEqual(sale["status"], "committed")
        self.intents = self.routes(sale)
        receipt, last_bag = (self.intents["receipt", 1], self.intents["bag-dispense", 2])
        broken = self.intents["bag-print", 1]
        native = NativeFixture(os.environ["KWIK_TEST_HARDWARE"], modes={
            receipt.job_id: "lost", last_bag.job_id: "jam", broken.job_id: "invalid-fixture-mode",
        })
        host = self.host(native, grants={(*self.scope(intent), intent.kind) for intent in self.intents.values()}
                         | {(*self.scope(receipt), "receipt-reprint")})
        original = self.dispatch(host)
        self.assertEqual((original.status, original.observation.result.status), ("unknown", AdapterStatus.UNCERTAIN))
        printed = self.dispatch(host, "bag-print", 2)
        delivered = self.dispatch(host, "bag-dispense", 1)
        jammed = self.dispatch(host, "bag-dispense", 2)
        self.assertEqual((printed.status, delivered.status, jammed.status), ("done", "done", "unknown"))
        failed = self.dispatch(host, "bag-print", 1)
        self.assertEqual((failed.status, failed.observation.state, failed.observation.final,
                          failed.observation.result), ("unknown", State.UNCERTAIN, True, None))
        self.assertEqual(self.dispatch(host, "bag-print", 1), failed)
        self.assertEqual(delivered.observation.result, AdapterResult(AdapterStatus.OK, 1))
        self.assertEqual(jammed.observation.result, AdapterResult(AdapterStatus.UNAVAILABLE, 0))
        self.assertIsNone(hardware_reconciliation.show_review(self.db, key=jammed.attempt,
                                                               simulate=True)["confirmed_bags"])
        copy = host.reprint_receipt(original=original.attempt, approval_id="native-copy", actor="manager", timeout=5)
        self.assertEqual(copy.status, "done")
        retry = checkout.settle_sale(self.db, **settle, simulate="confirmed")
        self.assertEqual(retry["tender"], sale["tender"])
        self.assertEqual(retry["allocations"], sale["allocations"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM simulated_tenders WHERE store = ?",
                                         (key["store"],)).fetchone()[0], 1)
        shelf, = [p for p in stock.show_stock(self.db, store=key["store"], sku="sku")["positions"]
                  if p["area"] == "shelf"]
        self.assertEqual((shelf["on_hand"], shelf["reserved"]), (2, 0))
        self.assertEqual(self.db.execute("SELECT count(*) FROM simulated_device_effects").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM hardware_attempts").fetchone()[0], 6)
