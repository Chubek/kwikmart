"""Exercise the planogram public API against temporary, file-backed SQLite."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sdk.planogram import CapabilityError, Conflict, Coordinator, Observation, labels
from sdk.storage.kwikmart_storage import SQLiteAdapter


SCOPE = {"store_id": "store-1", "fixture_id": "aisle-2"}
BASELINE_AT = datetime(2030, 5, 1, tzinfo=timezone.utc)
STARTED_AT = BASELINE_AT + timedelta(days=1)
CONFIRMED_AT = STARTED_AT + timedelta(hours=1)


def slot(slot_id, start_mm):
    return {"slot_id": slot_id, "sku": f"sku-{slot_id}", "start_mm": start_mm,
            "unit_width_mm": 100, "facings": 1}


def plan(version, *slots):
    return {"version": version, "width_mm": 600, "blocked": [[500, 600]],
            "effective_at": BASELINE_AT if version == 1 else STARTED_AT,
            "slots": list(slots)}


def price(slot_id, revision, amount_minor, effective_at):
    return {"sku": f"sku-{slot_id}", "revision": revision, "amount_minor": amount_minor,
            "currency": "CAD", "approved": True, "effective_at": effective_at}


def evidence(version, task_id, command_id, revision):
    return {"version": version, "task_id": task_id, "command_id": command_id,
            "actor": "operator-1", "at": CONFIRMED_AT, "expected_revision": revision}


class PlanogramSQLiteTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "planogram.sqlite")
        self.reopen()

    def connect(self):
        adapter = SQLiteAdapter(self.path)
        self.addCleanup(adapter.close)
        return adapter

    def reopen(self):
        if hasattr(self, "adapter"):
            self.adapter.close()
        self.adapter = self.connect()
        self.api = Coordinator(self.adapter)

    def read(self):
        return self.api.get(**SCOPE, grants={"planogram.read"})

    def register(self, baseline):
        return self.api.register(**SCOPE, plan=baseline, grants={"planogram.register"})

    def start(self, target, revision):
        return self.api.start(**SCOPE, plan=target, at=STARTED_AT,
                              expected_revision=revision, grants={"planogram.start"})

    def confirm(self, command, **changes):
        return self.api.confirm(**SCOPE, **(command | changes), grants={"planogram.confirm"})

    def test_start_rejects_reset_without_room_for_all_confirmations(self):
        seeded = self.register(plan(1))
        slots = [slot(f"slot-{n}", n * 100) for n in range(1800)]
        target = dict(plan(2, *slots), width_mm=180000, blocked=[])
        with self.assertRaisesRegex(ValueError, "completion evidence"):
            self.start(target, seeded.revision)
        self.assertEqual(self.read(), seeded)
        self.assertEqual(self.start(plan(2, slot("small", 0)), seeded.revision)
                         .data["active_version"], 2)

    def test_partial_reset_survives_restart_and_only_fresh_label_completes_it(self):
        baseline = plan(1, slot("keep", 0), slot("move", 100))
        target = plan(2, slot("move", 200), slot("keep", 0))
        seeded = self.register(baseline)
        started = self.start(target, seeded.revision)
        tasks = started.data["resets"]["2"]["tasks"]
        remove, place, keep_label, move_label = tasks
        self.assertEqual([(t["task_id"], t["slot"]["start_mm"]) for t in tasks], [
            ("2:remove:move", 100), ("2:place:move", 200),
            ("2:label:keep", 0), ("2:label:move", 200),
        ])
        self.assertEqual(started.data["active_version"], 2)

        with self.assertRaises(Conflict):
            self.confirm(evidence(2, place["task_id"], "placed", started.revision))
        self.assertEqual(self.read(), started)
        partial = self.confirm(evidence(2, remove["task_id"], "removed", started.revision))
        self.assertEqual(partial.data["resets"]["2"]["status"], "in_progress")
        self.assertEqual(partial.data["resets"]["2"]["completed"], ["removed"])

        self.reopen()
        self.assertEqual(self.read(), partial)
        with self.assertRaises(Conflict):
            self.start(plan(3), partial.revision)
        with self.assertRaises(Conflict):
            self.confirm(evidence(2, remove["task_id"], "removed-again", partial.revision))
        self.assertEqual(self.read(), partial)
        placed = self.confirm(evidence(2, place["task_id"], "placed", partial.revision))
        keep_price = price("keep", 1, 299, STARTED_AT)
        labeled = self.confirm(
            evidence(2, keep_label["task_id"], "labeled-keep", placed.revision),
            label=labels.draft(keep_label, keep_price, at=CONFIRMED_AT), current_price=keep_price,
        )

        old_price = price("move", 1, 399, STARTED_AT)
        new_price = price("move", 2, 349, CONFIRMED_AT)
        old_label = labels.draft(move_label, old_price, at=STARTED_AT)
        fresh_label = labels.draft(move_label, new_price, at=CONFIRMED_AT)
        command = evidence(2, move_label["task_id"], "labeled-move", labeled.revision)
        for rejected in (old_label, fresh_label | {"amount_minor": 349.0}):
            with self.subTest(label=rejected):
                with self.assertRaises(Conflict):
                    self.confirm(command, label=rejected, current_price=new_price)
                self.assertEqual(self.read(), labeled)

        complete = self.confirm(command, label=fresh_label, current_price=new_price)
        self.assertGreater(complete.revision, labeled.revision)
        self.reopen()
        self.assertEqual(self.read(), complete)
        self.assertEqual(complete.data["resets"]["2"], {
            "status": "complete", "started_at": STARTED_AT.isoformat(), "tasks": tasks,
            "completed": ["removed", "placed", "labeled-keep", "labeled-move"],
        })
        self.assertEqual(complete.data["plans"]["1"], seeded.data["plans"]["1"])
        self.assertEqual(complete.data["commands"]["labeled-move"], {
            "version": 2, "task_id": "2:label:move", "actor": "operator-1",
            "at": CONFIRMED_AT.isoformat(), "label": {
                "task_id": "2:label:move", "sku": "sku-move", "price_revision": 2,
                "amount_minor": 349, "currency": "CAD", "effective_at": CONFIRMED_AT.isoformat(),
            },
        })

    def test_old_command_replays_without_price_but_changed_evidence_and_stale_tasks_conflict(self):
        seed = self.register(plan(1, slot("item", 0)))
        started = self.start(plan(2, slot("item", 0)), seed.revision)
        label_task, = started.data["resets"]["2"]["tasks"]
        snapshot = price("item", 1, 250, STARTED_AT)
        draft = labels.draft(label_task, snapshot, at=CONFIRMED_AT)
        command = evidence(2, "2:label:item", "label-once", started.revision)
        completed = self.confirm(command, label=draft, current_price=snapshot)
        later = self.start(plan(3, slot("item", 0)), completed.revision)
        self.reopen()

        offset = timezone(timedelta(hours=-4))
        self.assertEqual(self.confirm(command, label=draft, at=CONFIRMED_AT.astimezone(offset)), later)
        # Use the current revision so stale CAS cannot explain any rejection.
        for change in ({"actor": "operator-2"}, {"task_id": "3:label:item"},
                       {"version": 3}, {"at": CONFIRMED_AT + timedelta(seconds=1)},
                       {"label": draft | {"amount_minor": 250.0}}):
            with self.subTest(change=change):
                with self.assertRaises(Conflict):
                    self.confirm(command | {"label": draft, "expected_revision": later.revision}, **change)
                self.assertEqual(self.read(), later)
        current_task, = later.data["resets"]["3"]["tasks"]
        for task, payload in ((label_task, draft),
                              (current_task, labels.draft(current_task, snapshot, at=CONFIRMED_AT))):
            with self.subTest(stale_version=2, task=task["task_id"]):
                stale = evidence(2, task["task_id"], "fresh-id-for-stale-version", later.revision)
                with self.assertRaises(Conflict):
                    self.confirm(stale, label=payload, current_price=snapshot)
                self.assertEqual(self.read(), later)

    def test_registration_and_start_retries_preserve_history(self):
        self.assertIsNone(self.read())
        baseline = plan(1)
        seeded = self.register(baseline)
        self.assertIsInstance(seeded, Observation)
        with self.assertRaises(Conflict):
            self.start(baseline, seeded.revision)
        empty_reset = self.start(plan(2), seeded.revision)
        self.assertEqual(empty_reset.data["resets"]["2"]["status"], "complete")
        self.assertEqual(empty_reset.data["resets"]["2"]["tasks"], [])
        with self.assertRaises(Conflict):
            self.start(plan(3), seeded.revision)
        newer = self.start(plan(3), empty_reset.revision)
        self.assertEqual(self.register(baseline), newer)
        self.assertEqual(self.start(plan(2), seeded.revision), newer)
        with self.assertRaises(Conflict):
            self.register(plan(1, slot("changed", 0)))
        with self.assertRaises(Conflict):
            self.start(plan(2, slot("changed", 0)), newer.revision)
        self.assertEqual(self.read(), newer)

    def test_sqlite_cas_rejects_loser_after_both_writers_read_same_revision(self):
        seed = self.register(plan(1))
        started = self.start(plan(2, slot("item", 0)), seed.revision)
        loser = evidence(2, "2:place:item", "loser", started.revision)
        winner = loser | {"command_id": "winner", "actor": "operator-2"}
        other = Coordinator(self.connect())
        write = self.adapter.write
        accepted = []

        def interleave(space, key, payload, expected):
            # Commit through a second connection after the first read, before its real CAS.
            self.assertEqual(expected, started.revision)
            accepted.append(other.confirm(**SCOPE, **winner, grants={"planogram.confirm"}))
            return write(space, key, payload, expected)

        with patch.object(self.adapter, "write", side_effect=interleave) as attempted:
            with self.assertRaises(Conflict):
                self.confirm(loser)
        attempted.assert_called_once()
        committed, = accepted
        self.assertGreater(committed.revision, started.revision)
        self.assertEqual(committed.data["resets"]["2"]["completed"], ["winner"])
        self.assertEqual(set(committed.data["commands"]), {"winner"})
        self.assertEqual(self.read(), committed)

        label_task = committed.data["resets"]["2"]["tasks"][1]
        snapshot = price("item", 1, 200, STARTED_AT)
        draft = labels.draft(label_task, snapshot, at=CONFIRMED_AT)
        stale = evidence(2, label_task["task_id"], "label-item", started.revision)
        with self.assertRaises(Conflict):
            self.confirm(stale, label=draft, current_price=snapshot)
        self.assertEqual(self.read(), committed)
        complete = self.confirm(stale, label=draft, current_price=snapshot,
                                expected_revision=committed.revision)
        self.assertEqual(complete.data["resets"]["2"]["completed"], ["winner", "label-item"])

    def test_denied_operations_do_not_access_storage(self):
        seeded = self.register(plan(1))
        started = self.start(plan(2, slot("item", 0)), seeded.revision)
        command = evidence(2, "2:place:item", "place-item", started.revision)
        operations = (
            (self.api.get, {}, "read"),
            (self.api.register, {"plan": plan(1)}, "register"),
            (self.api.start, {"plan": plan(2, slot("item", 0)), "at": STARTED_AT,
                              "expected_revision": started.revision}, "start"),
            (self.api.confirm, command, "confirm"),
        )
        capabilities = {f"planogram.{capability}" for _, _, capability in operations}
        for operation, arguments, capability in operations:
            other_grants = capabilities - {f"planogram.{capability}"}
            for grants in ((), other_grants | {"planogram.*"}, f"planogram.{capability}"):
                with self.subTest(operation=operation.__name__, grants=grants):
                    with (
                        patch.object(self.adapter, "read", wraps=self.adapter.read) as read,
                        patch.object(self.adapter, "write", wraps=self.adapter.write) as write,
                    ):
                        with self.assertRaises(CapabilityError):
                            operation(**SCOPE, **arguments, grants=grants)
                        read.assert_not_called()
                        write.assert_not_called()
        self.assertEqual(self.read(), started)

    def test_oversized_slot_cannot_seed_fixture(self):
        with self.assertRaises(ValueError):
            self.register(plan(1, slot("too-wide", 550)) | {"blocked": []})
        self.assertIsNone(self.read())


if __name__ == "__main__":
    unittest.main()
