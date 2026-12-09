"""Exercise durable receiving through the pilot CLI and native inventory SDK."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing


ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "items", "orders", "receipts", "movements",
    "discrepancies", "claims", "operations",
)


class ReceivingPilotTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "receiving.sqlite"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = os.pathsep.join(map(str, (ROOT, ROOT / "sdk")))

    def run_cli(self, command, **options):
        args = [
            sys.executable, "-B", "-m", "app.pilot", "--db", str(self.db),
            "--inventory-bridge", str(self.inventory_bridge),
            "--pos-bridge", str(self.pos_bridge), command,
        ]
        for key, value in options.items():
            flag = "--" + key.replace("_", "-")
            if key == "scan":
                for observation in value:
                    args.extend((flag, *map(str, observation)))
            elif value is True:
                args.append(flag)
            elif value is not False and value is not None:
                args.extend((flag, str(value)))
        return subprocess.run(
            args, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=15,
        )

    def success(self, completed):
        self.assertEqual(completed.returncode, 0, self.output(completed))
        return json.loads(completed.stdout)

    def failure(self, completed, message):
        self.assertNotEqual(completed.returncode, 0, self.output(completed))
        self.assertRegex(self.output(completed).lower(), message)

    @staticmethod
    def output(completed):
        return f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"

    def seed(self, **overrides):
        options = dict(
            store="test-store", po="po-12", sku="test-sku", kind="gfr", uom="case",
            expected_cases=12, units_per_case=6, case_cost_cents=1450,
        )
        options.update(overrides)
        seeded = self.run_cli("seed-order", **options)
        self.assertEqual(seeded.returncode, 0, self.output(seeded))

    def receive(self, **overrides):
        options = dict(
            store="test-store", operation_id="receive-1", po="po-12",
            sku="test-sku", uom="case", lot="lot-1", location="backroom",
            accepted_cases=10, rejected_cases=0, expected_revision=0,
            actor="receiver", close=True, reviewer="reviewer",
        )
        options.update(overrides)
        return self.run_cli("receive", **options)

    def show(self):
        return self.success(self.run_cli(
            "show-order", store="test-store", po="po-12", sku="test-sku",
        ))

    def records(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])
            return {
                table: [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in TABLES
            }

    def assert_fields(self, record, **expected):
        self.assertEqual({key: record[key] for key in expected}, expected)

    def assert_counts(self, records, **expected):
        self.assertEqual(
            {table: len(rows) for table, rows in records.items()},
            dict.fromkeys(TABLES, 0) | expected,
        )

    def assert_receipt_rows(
        self, records, result, *, operation_id, lot, accepted_cases, rejected_cases,
        short_cases, claim_cents, reviewer="reviewer",
    ):
        key = {"store": "test-store", "operation_id": operation_id}
        linked = {}
        for table in ("receipts", "movements", "discrepancies", "claims", "operations"):
            linked[table] = [
                row for row in records[table] if all(row[field] == value for field, value in key.items())
            ]

        receipt, = linked["receipts"]
        self.assertEqual(result["receipt_id"], receipt["operation_id"])
        self.assert_fields(
            receipt, po="po-12", sku="test-sku", lot=lot, location="backroom",
            accepted_cases=accepted_cases, rejected_cases=rejected_cases,
            accepted_units=result["accepted_units"], actor="receiver", reviewer=reviewer,
        )
        if result["accepted_units"]:
            movement, = linked["movements"]
            self.assertEqual(result["movement_id"], movement["operation_id"])
            self.assert_fields(
                movement, sku=receipt["sku"], lot=receipt["lot"],
                location=receipt["location"], quantity=result["accepted_units"],
            )
        else:
            self.assertEqual(linked["movements"], [])
            self.assertIsNone(result["movement_id"])
        if result["closed"] and (short_cases or rejected_cases):
            discrepancy, = linked["discrepancies"]
            self.assert_fields(
                discrepancy, short_cases=short_cases, rejected_cases=rejected_cases,
                overage_cases=0,
            )
        else:
            self.assertEqual(linked["discrepancies"], [])
        if claim_cents:
            claim, = linked["claims"]
            self.assert_fields(claim, claim_cents=claim_cents, status="draft")
        else:
            self.assertEqual(linked["claims"], [])
        operation, = linked["operations"]
        self.assertEqual(json.loads(operation["result"]), result)

    def test_r1_r2_r3_close_replay_and_payload_conflict(self):
        self.seed()
        receipt = self.success(self.receive())
        self.assert_fields(
            receipt, accepted_units=60, short_cases=2, outstanding_cases=0,
            claim_cents=2900, backroom_units=60, revision=1, closed=True,
        )
        committed = self.records()
        self.assert_counts(
            committed, items=1, orders=1, receipts=1, movements=1,
            discrepancies=1, claims=1, operations=1,
        )
        self.assert_receipt_rows(
            committed, receipt, operation_id="receive-1", lot="lot-1",
            accepted_cases=10, rejected_cases=0, short_cases=2, claim_cents=2900,
        )
        self.assert_fields(
            committed["orders"][0], store="test-store", po="po-12", sku="test-sku",
            expected_cases=12, units_per_case=6, case_cost_cents=1450,
            accepted_cases=10, rejected_cases=0, closed=1, revision=1,
        )

        # Every CLI call starts a new Python process.
        self.assert_fields(self.show(), backroom_units=60, revision=1, closed=True)
        self.assertEqual(self.success(self.receive()), receipt)
        self.assertEqual(self.records(), committed)

        for change in ({"accepted_cases": 9}, {"sku": "other-sku"}, {"uom": "each"}):
            with self.subTest(change=change):
                self.failure(self.receive(**change), "conflict")
                self.assertEqual(self.records(), committed)
        self.assert_fields(self.show(), backroom_units=60, revision=1, closed=True)

    def test_r4_open_backorder_then_close(self):
        self.seed()
        first = self.success(self.receive(close=False, reviewer=None))
        self.assert_fields(
            first, accepted_units=60, short_cases=0, outstanding_cases=2,
            claim_cents=0, backroom_units=60, revision=1, closed=False,
        )
        opened = self.records()
        self.assert_counts(opened, items=1, orders=1, receipts=1, movements=1, operations=1)
        self.assert_receipt_rows(
            opened, first, operation_id="receive-1", lot="lot-1", accepted_cases=10,
            rejected_cases=0, short_cases=0, claim_cents=0, reviewer=None,
        )

        final = self.success(self.receive(
            operation_id="receive-2", lot="lot-2", expected_revision=1,
            accepted_cases=1,
        ))
        self.assert_fields(
            final, accepted_units=6, short_cases=1, outstanding_cases=0,
            claim_cents=1450, backroom_units=66, revision=2, closed=True,
        )
        self.assertNotEqual(final["receipt_id"], first["receipt_id"])
        self.assertNotEqual(final["movement_id"], first["movement_id"])
        committed = self.records()
        self.assert_counts(
            committed, items=1, orders=1, receipts=2, movements=2,
            discrepancies=1, claims=1, operations=2,
        )
        self.assert_receipt_rows(
            committed, final, operation_id="receive-2", lot="lot-2", accepted_cases=1,
            rejected_cases=0, short_cases=1, claim_cents=1450,
        )
        self.assertEqual(committed["receipts"][0], opened["receipts"][0])
        self.assertEqual(committed["movements"][0], opened["movements"][0])
        self.assertEqual(self.success(self.receive(close=False, reviewer=None)), first)
        self.assert_fields(self.show(), backroom_units=66, revision=2, closed=True)
        self.assertEqual(self.records(), committed)

    def test_r5_rejected_cases_are_excluded_from_stock(self):
        self.seed(case_cost_cents=1800)
        receipt = self.success(self.receive(accepted_cases=9, rejected_cases=1))
        self.assert_fields(
            receipt, accepted_units=54, short_cases=2, outstanding_cases=0,
            claim_cents=5400, backroom_units=54, revision=1, closed=True,
        )
        committed = self.records()
        self.assert_counts(
            committed, items=1, orders=1, receipts=1, movements=1,
            discrepancies=1, claims=1, operations=1,
        )
        self.assert_receipt_rows(
            committed, receipt, operation_id="receive-1", lot="lot-1",
            accepted_cases=9, rejected_cases=1, short_cases=2, claim_cents=5400,
        )
        self.assert_fields(self.show(), backroom_units=54, revision=1, closed=True)

    def test_claim_insert_failure_rolls_back_receipt_and_can_retry(self):
        self.seed()
        before = self.records()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("""
                CREATE TRIGGER reject_claim BEFORE INSERT ON claims
                BEGIN
                    SELECT RAISE(ABORT, 'injected claim failure');
                END
            """)
        self.failure(self.receive(), "injected claim failure")
        self.assertEqual(self.records(), before)
        self.assert_fields(self.show(), backroom_units=0, revision=0, closed=False)

        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TRIGGER reject_claim")
        receipt = self.success(self.receive())
        self.assert_fields(receipt, backroom_units=60, claim_cents=2900, revision=1)
        self.assert_counts(
            self.records(), items=1, orders=1, receipts=1, movements=1,
            discrepancies=1, claims=1, operations=1,
        )

    def test_invalid_receipts_leave_order_unchanged(self):
        self.seed()
        before = self.records()
        cases = (
            ({"reviewer": None}, "reviewer"),
            ({"reviewer": "receiver"}, "reviewer"),
            ({"store": "other-store"}, "unknown purchase order"),
            ({"uom": "each"}, "uom"),
            ({"lot": "../invalid-lot"}, "lot"),
            ({"accepted_cases": -1}, "accepted_cases"),
            ({"accepted_cases": 1 << 63}, "accepted_cases"),
            ({"accepted_cases": 1 << 62}, "accepted units"),
        )
        for options, message in cases:
            with self.subTest(options=options):
                self.failure(self.receive(**options), message)
                self.assertEqual(self.records(), before)

    def test_zero_accepted_and_overage(self):
        self.seed()
        rejected = self.success(self.receive(
            close=False, reviewer=None, accepted_cases=0, rejected_cases=1,
        ))
        self.assert_fields(
            rejected, accepted_units=0, short_cases=0, outstanding_cases=11,
            claim_cents=0, backroom_units=0, revision=1, closed=False,
        )
        opened = self.records()
        self.assert_counts(opened, items=1, orders=1, receipts=1, operations=1)
        self.assert_receipt_rows(
            opened, rejected, operation_id="receive-1", lot="lot-1", accepted_cases=0,
            rejected_cases=1, short_cases=0, claim_cents=0, reviewer=None,
        )

        final = self.success(self.receive(
            operation_id="receive-2", lot="lot-2", expected_revision=1,
            accepted_cases=12,
        ))
        self.assert_fields(
            final, accepted_units=72, short_cases=0, outstanding_cases=0,
            claim_cents=0, backroom_units=72, revision=2, closed=True,
        )
        committed = self.records()
        self.assert_counts(
            committed, items=1, orders=1, receipts=2, movements=1,
            discrepancies=1, operations=2,
        )
        self.assert_fields(
            committed["discrepancies"][0], operation_id="receive-2",
            short_cases=0, rejected_cases=1, overage_cases=1,
        )
        self.assert_fields(self.show(), backroom_units=72, revision=2, closed=True)

    def test_competing_receivers_cannot_both_use_the_same_revision(self):
        self.seed()
        with ThreadPoolExecutor(max_workers=2) as writers:
            futures = [
                writers.submit(
                    self.receive, operation_id=f"competing-{number}", lot=f"lot-{number}",
                    close=False, reviewer=None, accepted_cases=2,
                )
                for number in (1, 2)
            ]
            completed = [future.result() for future in futures]
        winners = [result for result in completed if result.returncode == 0]
        self.assertEqual(len(winners), 1, "\n".join(map(self.output, completed)))
        loser = next(result for result in completed if result.returncode != 0)
        self.failure(loser, "revision")
        self.assert_fields(self.success(winners[0]), backroom_units=12, revision=1)
        self.assert_fields(self.show(), backroom_units=12, revision=1, closed=False)
        self.assert_counts(
            self.records(), items=1, orders=1, receipts=1, movements=1, operations=1,
        )

    def test_refuses_unsupported_database_without_modifying_it(self):
        self.seed()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA user_version = 99")
        before = self.db.read_bytes()

        self.failure(self.receive(), "unsupported.*schema version")

        self.assertEqual(self.db.read_bytes(), before)

    def stock_command(self, command, **options):
        return self.run_cli(command, store="test-store", sku="test-sku", **options)

    def test_refill_conserves_stock_and_revalidates_task(self):
        self.seed()
        self.success(self.receive(close=False, reviewer=None))
        route = dict(lot="lot-1", source="backroom", destination="aisle-1", target=8)
        planned = self.success(self.stock_command("plan-refill", **route))
        self.assert_fields(planned, quantity=8, expected_revision=1)
        before = self.success(self.stock_command("show-stock"))
        self.assertEqual(before["positions"][0]["on_hand"], 60)
        confirm = dict(**route, quantity=8, expected_revision=1,
                       actor="stocker", operation_id="refill-1")
        committed = self.success(self.stock_command("refill", **confirm))
        self.assertEqual(self.success(self.stock_command("refill", **confirm)), committed)
        self.failure(self.stock_command("refill", **(confirm | {"quantity": 7})), "conflict")
        self.failure(self.stock_command("refill", **(confirm | {"operation_id": "refill-2"})),
                     "revision")
        self.failure(self.stock_command(
            "refill", **(confirm | {"operation_id": "refill-3", "expected_revision": 2}),
        ), "target")
        after = self.success(self.stock_command("show-stock"))
        self.assertEqual([(row["area"], row["on_hand"]) for row in after["positions"]],
                         [("backroom", 52), ("shelf", 8)])
        self.assertEqual(self.show()["backroom_units"], 52)
        next_receipt = self.success(self.receive(
            operation_id="receive-2", expected_revision=1, accepted_cases=1,
        ))
        self.assertEqual(next_receipt["backroom_units"], 58)

    def test_overlapping_holds_invalidate_reservations_without_removing_stock(self):
        self.seed(units_per_case=1)
        self.success(self.receive(accepted_cases=8))
        reservation = dict(
            lot="lot-1", area="backroom", location="backroom", quantity=3,
            operation_id="pickup-1", actor="picker",
        )
        self.success(self.stock_command("reserve", **reservation))
        hold = dict(lot="lot-1", actor="reviewer", operation_id="hold-1", reason="recall")
        self.assertEqual(
            self.success(self.stock_command("place-hold", **hold))["reservations_in_review"], 1,
        )
        self.success(self.stock_command(
            "place-hold", **(hold | {"operation_id": "hold-2", "reason": "temperature"}),
        ))
        self.success(self.stock_command("release-hold", **(hold | {"operation_id": "release-1"})))
        self.failure(self.stock_command(
            "reserve", **(reservation | {"operation_id": "blocked"}),
        ), "insufficient eligible stock")
        held = self.success(self.stock_command("show-stock"))
        self.assert_fields(held["positions"][0], on_hand=8, available=0,
                           hold_reasons=["temperature"])
        self.assertEqual(held["reservations"][0]["status"], "review")
        self.success(self.stock_command(
            "release-reservation", operation_id="cancel-1", reservation_id="pickup-1", actor="picker",
        ))
        self.assertEqual(self.success(self.stock_command("show-stock"))["positions"][0]["available"], 0)
        self.success(self.stock_command(
            "release-hold", **(hold | {"operation_id": "release-2", "reason": "temperature"}),
        ))
        released = self.success(self.stock_command("show-stock"))
        self.assert_fields(released["positions"][0], on_hand=8, available=8, hold_reasons=[])
        self.assertEqual(released["reservations"][0]["status"], "released")

    def test_two_reservations_compete_for_last_unit_and_gnfr_is_ineligible(self):
        self.seed(units_per_case=1)
        self.success(self.receive(accepted_cases=1))
        params = dict(lot="lot-1", area="backroom", location="backroom", quantity=1, actor="till")
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(
                lambda operation_id: self.stock_command("reserve", operation_id=operation_id, **params),
                ("till-1", "till-2"),
            ))
        self.assertEqual(sorted(result.returncode for result in results), [0, 1])
        self.failure(next(result for result in results if result.returncode), "insufficient eligible")
        state = self.success(self.stock_command("show-stock"))
        self.assert_fields(state["positions"][0], on_hand=1, available=0, reserved=1)
        self.seed(po="supplies", sku="cleaning", kind="gnfr", units_per_case=1)
        self.success(self.receive(operation_id="receive-gnfr", po="supplies", sku="cleaning"))
        self.failure(self.run_cli(
            "reserve", store="test-store", sku="cleaning", operation_id="till-gnfr", **params,
        ), "only gfr")

    def test_upgrades_receipt_only_database_without_changing_receipts(self):
        self.seed()
        initial = self.success(self.receive())
        before = self.records()
        with closing(sqlite3.connect(self.db)) as db:
            for table in (
                "hardware_training_followups", "hardware_reviews", "hardware_attempts",
                "simulated_device_effects", "fulfillment_jobs", "simulated_refunds",
                "simulated_tenders", "tenders", "checkout_events",
                "checkout_allocations", "sales", "reservations", "lot_holds", "refills",
                "inventory_actions",
            ):
                db.execute(f"DROP TABLE {table}")
            db.execute("PRAGMA user_version = 1")
        upgraded = self.success(self.stock_command("show-stock"))
        self.assert_fields(upgraded["positions"][0], on_hand=60, lot="lot-1")
        self.assertEqual(self.success(self.receive()), initial)
        self.assertEqual(self.records(), before)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)

    def test_inventory_proposals_use_stock_snapshot_without_posting(self):
        self.seed(units_per_case=1)
        self.success(self.receive(accepted_cases=6))
        self.success(self.stock_command(
            "refill", operation_id="refill-4", actor="stock-lead", lot="lot-1",
            source="backroom", destination="shelf", target=4, quantity=4, expected_revision=1,
        ))
        before = self.success(self.stock_command("show-stock"))
        parameters = dict(demand=5, lead=2, review=2, safety=1, on_order=0, pack=6)
        reorder = self.success(self.stock_command("propose-reorder", **parameters))
        self.assert_fields(reorder, trigger=11, order_up_to=21, supplier_units=18,
                           revision=2, status="proposed")
        above_trigger = self.success(self.stock_command(
            "propose-reorder", **(parameters | {"on_order": 6}),
        ))
        self.assertEqual(above_trigger["supplier_units"], 0)
        category = self.success(self.stock_command("propose-category", description="apple pie"))
        self.assert_fields(category, department="bakery", matched_rule=True, status="proposed")
        self.assertEqual(self.success(self.stock_command("show-stock")), before)

    def shelf_stock(self):
        self.seed(po="opening", units_per_case=1, expected_cases=3)
        self.success(self.receive(
            operation_id="opening-3", lot="opening-lot", po="opening", accepted_cases=3,
        ))
        self.success(self.stock_command(
            "refill", operation_id="opening-shelf", actor="stock-lead", lot="opening-lot",
            source="backroom", destination="shelf", target=3, quantity=3, expected_revision=1,
        ))

    def sale_command(self, command, **options):
        if command in ("settle-sale", "reconcile-sale", "fulfill-sale", "cancel-sale"):
            options.setdefault("actor", "till")
        return self.run_cli(command, store="test-store", sale_id="S-77", **options)

    def prepare_sale(self, **options):
        observations = [
            ("tag-1", "test-sku", "opening-lot", "shelf", 185),
            ("tag-1", "test-sku", "opening-lot", "shelf", 185),
            ("tag-2", "test-sku", "opening-lot", "shelf", 185),
        ]
        return self.sale_command("prepare-sale", **({"actor": "till", "scan": observations} | options))

    def test_workbook_checkout_capstone_and_print_reconciliation(self):
        self.shelf_stock()
        self.seed(expected_cases=6, units_per_case=4)
        delivery = dict(operation_id="D-18", accepted_cases=5)
        received = self.success(self.receive(**delivery))
        self.assert_fields(received, accepted_units=20, short_cases=1, backroom_units=20)
        self.assertEqual(self.success(self.receive(**delivery)), received)
        self.failure(self.prepare_sale(scan=[
            ("tag", "test-sku", "opening-lot", "shelf", 185),
            ("tag", "test-sku", "different-lot", "shelf", 185),
        ]), "conflicting tag")
        quote = self.success(self.prepare_sale())
        self.assert_fields(quote["quote"], units=2, due_cents=370, bags=0)
        self.failure(self.sale_command("settle-sale", expected_cents=371), "frozen quote")
        pending = self.success(self.sale_command("settle-sale", expected_cents=370, simulate="lost"))
        self.assert_fields(pending, status="awaiting")
        self.assert_fields(pending["tender"], status="unknown", cents=370)
        sold = self.success(self.sale_command("reconcile-sale"))
        self.assert_fields(sold, status="committed")
        self.assert_fields(sold["tender"], status="confirmed", cents=370)
        self.assert_fields(sold["allocations"][0], status="sold", quantity=2)
        self.assertEqual(self.success(self.sale_command("settle-sale", expected_cents=370)), sold)
        self.assertEqual(self.success(self.sale_command(
            "fulfill-sale", job="receipt", simulate="timeout",
        ))["status"], "pending")
        self.assertEqual(self.success(self.sale_command(
            "fulfill-sale", job="receipt", simulate="lost",
        ))["status"], "unknown")
        self.assertEqual(self.success(self.sale_command(
            "fulfill-sale", job="receipt", simulate="done",
        ))["status"], "unknown")
        self.assertEqual(self.success(self.sale_command(
            "fulfill-sale", job="receipt", simulate="reconcile",
        ))["status"], "done")
        stock = self.success(self.stock_command("show-stock"))
        self.assertEqual({row["area"]: row["on_hand"] for row in stock["positions"]},
                         {"backroom": 20, "shelf": 1})
        traced = self.success(self.stock_command("trace-lot", lot="opening-lot"))
        self.assertEqual([row["operation_id"] for row in traced["receipts"]], ["opening-3"])
        self.assertEqual([row["operation_id"] for row in traced["refills"]], ["opening-shelf"])
        self.assert_fields(traced["sales"][0], sale_id="S-77", quantity=2, allocation="sold")
        self.assertEqual(self.success(self.stock_command("trace-lot", lot="lot-1"))["sales"], [])
        history = self.success(self.sale_command("show-sale"))["events"]
        self.assertEqual([event["action"] for event in history], [
            "prepare", "tender-intent", "tender-result", "tender-result", "commit-sale",
            "job-timeout", "job-dispatch", "job-confirmed",
        ])
        self.assertTrue(all(event["actor"] == "till" and event["recorded_at"] for event in history))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT cents FROM simulated_tenders").fetchall(), [(370,)])
            self.assertEqual(db.execute(
                "SELECT kind, unit FROM simulated_device_effects"
            ).fetchall(), [("receipt", 1)])
        snapshot = self.db.with_name("snapshot.sqlite")
        self.assert_fields(self.success(self.run_cli("backup", output=snapshot)), schema_version=5)
        self.failure(self.run_cli("backup", output=snapshot), "file exists")
        self.db = snapshot
        self.assertEqual(self.success(self.stock_command("show-stock")), stock)
        self.assertEqual(self.success(self.sale_command("show-sale"))["events"], history)
        self.assertEqual(self.success(self.sale_command(
            "fulfill-sale", job="receipt",
        ))["status"], "done")
        with closing(sqlite3.connect(snapshot)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM simulated_device_effects").fetchone(),
                             (1,))

    def test_paid_sale_with_late_hold_is_blocked_and_keeps_stock(self):
        self.shelf_stock()
        self.success(self.prepare_sale())
        self.success(self.sale_command("settle-sale", expected_cents=370, simulate="lost"))
        hold = dict(lot="opening-lot", reason="recall", actor="safety")
        self.success(self.stock_command("place-hold", operation_id="hold-1", **hold))
        self.success(self.stock_command("release-hold", operation_id="release-1", **hold))
        exception = self.success(self.sale_command("reconcile-sale"))
        self.assert_fields(exception, status="reconcile", jobs=[])
        self.assert_fields(exception["tender"], status="confirmed", cents=370)
        self.assert_fields(exception["allocations"][0], status="review", quantity=2)
        row = self.success(self.stock_command("show-stock"))["positions"][0]
        self.assert_fields(row, on_hand=3, available=1, reserved=2)
        queue = self.success(self.run_cli("checkout-queue", store="test-store"))
        self.assertEqual([sale["sale_id"] for sale in queue], ["S-77"])
        self.failure(self.sale_command("refund-blocked-sale", reviewer="till", reason="recall"),
                     "separate reviewer")
        refund = self.success(self.sale_command(
            "refund-blocked-sale", reviewer="lead", reason="recall",
        ))
        self.assert_fields(refund, status="refunded", jobs=[])
        self.assert_fields(refund["refund"], cents=370, reviewer="lead")
        self.assertEqual(self.success(self.sale_command(
            "refund-blocked-sale", reviewer="lead", reason="recall",
        )), refund)
        row = self.success(self.stock_command("show-stock"))["positions"][0]
        self.assert_fields(row, on_hand=3, available=3, reserved=0)

    def test_bag_jam_retries_only_the_incomplete_unit(self):
        self.shelf_stock()
        quote = self.success(self.prepare_sale(bags=2, bag_fee_cents=15, discount_cents=30))
        self.assert_fields(quote["quote"], due_cents=370, bags=2, bag_cents=30)
        self.success(self.sale_command("settle-sale", expected_cents=370))
        self.success(self.sale_command("fulfill-sale", job="bag-dispense"))
        self.success(self.sale_command("fulfill-sale", job="bag-dispense", unit=2, simulate="timeout"))
        self.success(self.sale_command("fulfill-sale", job="receipt"))
        self.success(self.sale_command("fulfill-sale", job="bag-dispense"))
        mid = self.success(self.sale_command("show-sale"))
        self.assertEqual([(job["unit"], job["status"]) for job in mid["jobs"]
                          if job["kind"] == "bag-dispense"], [(1, "done"), (2, "pending")])
        self.success(self.sale_command("fulfill-sale", job="bag-dispense", unit=2))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute(
                """SELECT unit FROM simulated_device_effects
                   WHERE kind = 'bag-dispense' ORDER BY unit"""
            ).fetchall(), [(1,), (2,)])

    def test_unavailable_payment_keeps_stock_until_confirmed_decline(self):
        self.shelf_stock()
        self.success(self.prepare_sale())
        pending = self.success(self.sale_command(
            "settle-sale", expected_cents=370, simulate="unavailable",
        ))
        self.assert_fields(pending, status="awaiting")
        self.assertEqual(self.success(self.sale_command("reconcile-sale"))["tender"]["status"],
                         "unknown")
        self.failure(self.sale_command("cancel-sale"), "cannot cancel")
        self.assert_fields(self.success(self.stock_command("show-stock"))["positions"][0],
                           on_hand=3, reserved=2, available=1)
        declined = self.success(self.sale_command(
            "settle-sale", expected_cents=370, simulate="declined",
        ))
        self.assert_fields(declined, status="declined", jobs=[])
        self.assert_fields(self.success(self.stock_command("show-stock"))["positions"][0],
                           on_hand=3, reserved=0, available=3)

    def test_hold_cancels_awaiting_sale_only_when_simulator_proves_no_effect(self):
        self.shelf_stock()
        self.success(self.prepare_sale())
        self.success(self.sale_command("settle-sale", expected_cents=370, simulate="unavailable"))
        self.success(self.stock_command(
            "place-hold", operation_id="hold", actor="safety", lot="opening-lot", reason="recall",
        ))
        still_pending = self.success(self.sale_command(
            "settle-sale", expected_cents=370, simulate="unavailable",
        ))
        self.assert_fields(still_pending, status="awaiting")
        cancelled = self.success(self.sale_command("reconcile-sale"))
        self.assert_fields(cancelled, status="cancelled", jobs=[])
        self.assert_fields(cancelled["tender"], status="cancelled")
        self.assert_fields(self.success(self.stock_command("show-stock"))["positions"][0],
                           on_hand=3, reserved=0, available=0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM simulated_tenders").fetchone(), (0,))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(f"usage: {sys.argv[0]} INVENTORY_BRIDGE POS_BRIDGE [unittest arguments]")
    ReceivingPilotTest.inventory_bridge = Path(sys.argv.pop(1)).resolve()
    ReceivingPilotTest.pos_bridge = Path(sys.argv.pop(1)).resolve()
    unittest.main()
