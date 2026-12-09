"""Conformance tests for the public transactional KV + outbox Journal."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest

from kwikmart_storage import CapabilityError, Conflict, Record, StorageError
from kwikmart_storage.journal import (
    CAPABILITY,
    Event,
    Journal,
    OperationConflict,
    Receipt,
    SQLiteJournalProvider,
)


MAX_REVISION = (1 << 63) - 1
TOPIC = "stock.changed"


class LoseFirstReply:
    """Delegate to SQLite; lose the reply only after a real commit returns."""

    def __init__(self, provider):
        self.provider = provider
        self.capabilities = provider.capabilities
        self.lost_receipt = None

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def commit(self, *args, **kwargs):
        receipt = self.provider.commit(*args, **kwargs)
        if self.lost_receipt is None:
            self.lost_receipt = receipt
            raise TimeoutError("simulated lost reply")
        return receipt


def snapshot(path):
    with closing(sqlite3.connect(path)) as conn:
        return (
            tuple(conn.iterdump()),
            conn.execute("PRAGMA user_version").fetchone(),
            conn.execute("PRAGMA application_id").fetchone(),
            conn.execute("PRAGMA schema_version").fetchone(),
        )


class JournalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "journal.sqlite"
        self.provider = self.open_provider()
        self.journal = Journal(self.provider, tenant="north")

    def open_provider(self):
        provider = SQLiteJournalProvider(str(self.path))
        self.addCleanup(provider.close)
        return provider

    @staticmethod
    def put(journal, operation_id, value, *, key="sku", expected=0):
        return journal.put(key, value, expected=expected, operation_id=operation_id,
                           topic=TOPIC, event={"new": value})

    def test_exact_capability_required(self):
        self.assertEqual(CAPABILITY, "kwikmart.storage.transactional-outbox.v1")
        self.assertIsInstance(self.provider.capabilities, frozenset)
        self.assertIn(CAPABILITY, self.provider.capabilities)
        for capabilities in (frozenset(), frozenset({CAPABILITY + ".extra"})):
            with self.subTest(capabilities=capabilities):
                with self.assertRaises(CapabilityError):
                    Journal(SimpleNamespace(capabilities=capabilities), tenant="north")

    def test_public_validation_and_boundaries(self):
        for bad in (None, "", "bad\0id", "é" * 513, "\ud800"):
            with self.subTest(identifier=bad):
                with self.assertRaises(ValueError):
                    Journal(self.provider, tenant=bad)
                with self.assertRaises(ValueError):
                    self.journal.get(bad)
                for field in ("key", "operation_id", "topic"):
                    with self.subTest(field=field):
                        args = dict(key="sku", value=None, expected=0, operation_id="op",
                                    topic=TOPIC, event=None)
                        args[field] = bad
                        with self.assertRaises(ValueError):
                            self.journal.put(**args)

        for bad in (None, True, False, -1, 0.0, MAX_REVISION + 1):
            with self.subTest(revision=bad):
                with self.assertRaises(ValueError):
                    self.put(self.journal, "op", None, expected=bad)
                with self.assertRaises(ValueError):
                    self.journal.events(after=bad)
        for bad in (True, False, 0, -1, 1.0, 1001):
            with self.subTest(limit=bad):
                with self.assertRaises(ValueError):
                    self.journal.events(limit=bad)
        for bad in ({1: None}, (1,), float("inf"), "x" * (1 << 20)):
            with self.subTest(payload_type=type(bad).__name__):
                for field in ("value", "event"):
                    args = dict(key="sku", value=None, expected=0, operation_id="op",
                                topic=TOPIC, event=None)
                    args[field] = bad
                    with self.assertRaises(ValueError):
                        self.journal.put(**args)

        with self.assertRaises(Conflict) as mismatch:
            self.put(self.journal, "op", None, expected=MAX_REVISION)
        self.assertEqual((mismatch.exception.expected, mismatch.exception.actual),
                         (MAX_REVISION, 0))
        self.assertIsNone(self.journal.get("sku"))
        self.assertEqual(self.journal.events(after=MAX_REVISION, limit=1000), ())
        self.assertEqual(self.journal.events(), ())
        receipt = self.put(self.journal, "op", None, key="é" * 512)
        self.assertEqual(self.journal.get("é" * 512), Record("é" * 512, receipt.revision, None))

    def test_record_event_and_receipt_agree_and_values_are_detached(self):
        value = {"counts": [3]}
        event = {"seen": [3]}
        receipt = self.journal.put("sku", value, expected=0, operation_id="create",
                                   topic=TOPIC, event=event)
        self.assertIsInstance(receipt, Receipt)
        self.assertGreater(receipt.revision, 0)
        self.assertEqual(receipt, Receipt("create", "sku", receipt.revision))
        value["counts"].append(4)
        event["seen"].append(4)
        record = self.journal.get("sku")
        events = self.journal.events()
        self.assertEqual(record, Record("sku", receipt.revision, {"counts": [3]}))
        self.assertEqual(events, (Event(receipt.revision, "create", "sku", TOPIC,
                                        {"seen": [3]}),))
        record.value["counts"].append(5)
        events[0].value["seen"].append(5)
        with self.assertRaises(Conflict) as mismatch:
            self.put(self.journal, "duplicate-create", None)
        self.assertEqual((mismatch.exception.expected, mismatch.exception.actual),
                         (0, receipt.revision))
        self.assertEqual(self.journal.get("sku"), Record("sku", receipt.revision, {"counts": [3]}))
        self.assertEqual(self.journal.events(), (Event(receipt.revision, "create", "sku", TOPIC,
                                                      {"seen": [3]}),))

    def test_large_json_integers_round_trip(self):
        value = 10 ** 5000
        receipt = self.put(self.journal, "large-integer", value)
        self.assertEqual(self.journal.get("sku").value, value)
        self.assertEqual(self.journal.events()[0].value, {"new": value})
        self.assertEqual(self.put(self.journal, "large-integer", value), receipt)

    def test_competing_writers_across_independent_connections(self):
        self.assert_one_winning_writer(Journal(self.open_provider(), tenant="north"))

    def test_competing_writers_sharing_one_connection(self):
        self.assert_one_winning_writer(Journal(self.provider, tenant="north"))

    def assert_one_winning_writer(self, other):
        initial = self.put(self.journal, "create", 0)
        gate = threading.Barrier(2)

        def compete(journal, n):
            gate.wait(timeout=5)
            try:
                return self.put(journal, f"write-{n}", n, expected=initial.revision)
            except Conflict as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(compete, journal, n)
                       for n, journal in enumerate((self.journal, other), start=1)]
            results = [future.result(timeout=15) for future in futures]

        winners = [(n, result) for n, result in enumerate(results, start=1)
                   if isinstance(result, Receipt)]
        losers = [result for result in results if isinstance(result, Conflict)]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 1, results)
        n, winner = winners[0]
        self.assertGreater(winner.revision, initial.revision)
        self.assertEqual((losers[0].expected, losers[0].actual),
                         (initial.revision, winner.revision))
        for journal in (self.journal, other):
            self.assertEqual(journal.get("sku"), Record("sku", winner.revision, n))
            self.assertEqual(journal.events(), (
                Event(initial.revision, "create", "sku", TOPIC, {"new": 0}),
                Event(winner.revision, f"write-{n}", "sku", TOPIC, {"new": n}),
            ))

    def test_tenant_scope_and_exclusive_pagination_across_gaps(self):
        north = self.journal
        south = Journal(self.provider, tenant="south")
        first = self.put(north, "op", "north")
        self.assertIsNone(south.get("sku"))
        self.assertEqual(south.events(), ())
        gap = self.put(south, "op", "south")  # same key and operation ID, different tenant
        second = self.put(north, "op-2", 2, expected=first.revision)
        third = self.put(north, "op-3", 3, expected=second.revision)
        self.assertGreater(gap.revision, first.revision)
        self.assertGreater(second.revision, gap.revision)
        self.assertGreater(third.revision, second.revision)
        self.assertEqual(south.get("sku"), Record("sku", gap.revision, "south"))
        self.assertEqual(south.events(), (Event(gap.revision, "op", "sku", TOPIC,
                                               {"new": "south"}),))
        self.assertEqual(north.get("sku"), Record("sku", third.revision, 3))
        page = north.events(limit=2)
        self.assertEqual(page, (Event(first.revision, "op", "sku", TOPIC, {"new": "north"}),
                                Event(second.revision, "op-2", "sku", TOPIC, {"new": 2})))
        tail = north.events(after=page[-1].sequence, limit=2)
        self.assertEqual(tail, (Event(third.revision, "op-3", "sku", TOPIC, {"new": 3}),))
        self.assertEqual(north.events(after=gap.revision, limit=1), page[1:])
        self.assertEqual(north.events(after=tail[-1].sequence), ())
        self.assertEqual(north.events(), page + tail)

    def test_default_event_page_stops_at_100(self):
        for n in range(101):
            self.put(self.journal, f"op-{n}", n, key=f"sku-{n}")
        page = self.journal.events()
        self.assertEqual(tuple(event.operation_id for event in page),
                         tuple(f"op-{n}" for n in range(100)))
        tail = self.journal.events(after=page[-1].sequence)
        self.assertEqual(tuple(event.operation_id for event in tail), ("op-100",))
        self.assertEqual(self.journal.events(limit=1000), page + tail)

    def test_lost_reply_replay_before_revision_check(self):
        delegate = LoseFirstReply(self.provider)
        client = Journal(delegate, tenant="north")
        command = dict(key="sku", value={"z": 1, "a": 2}, expected=0,
                       operation_id="lost", topic=TOPIC, event={"z": [1], "a": [2]})
        with self.assertRaisesRegex(TimeoutError, "simulated lost reply"):
            client.put(**command)
        original = delegate.lost_receipt
        self.assertEqual(self.journal.get("sku"), Record("sku", original.revision, command["value"]))
        advanced = self.put(self.journal, "advance", 3, expected=original.revision)
        replay = client.put(**dict(command, value={"a": 2, "z": 1}, event={"a": [2], "z": [1]}))
        self.assertEqual(replay, original)
        self.assertEqual(client.get("sku"), Record("sku", advanced.revision, 3))
        self.assertEqual(client.events(), (
            Event(original.revision, "lost", "sku", TOPIC, command["event"]),
            Event(advanced.revision, "advance", "sku", TOPIC, {"new": 3}),
        ))
        with self.assertRaises(Conflict):
            self.put(client, "new-operation", 4, expected=original.revision)

    def test_changed_operation_id_evidence_is_rejected(self):
        command = dict(key="sku", value=1, expected=0, operation_id="op",
                       topic=TOPIC, event={"new": 1})
        receipt = self.journal.put(**command)
        before = self.journal.events()
        self.assertTrue(issubclass(OperationConflict, StorageError))
        for field, changed in (("value", 2), ("event", {"new": 2}), ("topic", "other"),
                               ("expected", receipt.revision), ("key", "another-sku")):
            with self.subTest(field=field):
                with self.assertRaises(OperationConflict):
                    self.journal.put(**dict(command, **{field: changed}))
                self.assertEqual(self.journal.events(), before)
                self.assertEqual(self.journal.get("sku"), Record("sku", receipt.revision, 1))
                self.assertIsNone(self.journal.get("another-sku"))
        self.assertEqual(self.journal.put(**command), receipt)

    def test_sql_trigger_failure_rolls_back_record_event_and_operation(self):
        first = self.put(self.journal, "create", 1)
        before = self.journal.events()
        observer = Journal(self.open_provider(), tenant="north")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            # Install after both providers open. This SQLite-specific fixture
            # targets the record write; all outcomes are checked through Journal.
            # FAIL leaves the row change and any earlier statements in place
            # unless the provider explicitly rolls back the transaction.
            for action in ("INSERT", "UPDATE"):
                conn.execute(f"CREATE TRIGGER test_fail_{action} AFTER {action} "
                             "ON kwikmart_journal_records "
                             "BEGIN SELECT RAISE(FAIL, 'test journal failure'); END")

        with self.assertRaises((sqlite3.DatabaseError, StorageError)):
            self.put(self.journal, "retry", 2, expected=first.revision)
        for journal in (self.journal, observer):
            self.assertEqual(journal.get("sku"), Record("sku", first.revision, 1))
            self.assertEqual(journal.events(), before)

        with closing(sqlite3.connect(self.path)) as conn, conn:
            for action in ("INSERT", "UPDATE"):
                conn.execute(f"DROP TRIGGER test_fail_{action}")
        retry = self.put(self.journal, "retry", 2, expected=first.revision)
        self.assertGreater(retry.revision, first.revision)
        self.assertEqual(observer.get("sku"), Record("sku", retry.revision, 2))
        self.assertEqual(observer.events(), before + (
            Event(retry.revision, "retry", "sku", TOPIC, {"new": 2}),
        ))

    def test_restart_preserves_state_and_operation_evidence(self):
        first = self.put(self.journal, "create", 1)
        second = self.put(self.journal, "advance", 2, expected=first.revision)
        events = self.journal.events()
        self.provider.close()
        self.provider.close()
        with SQLiteJournalProvider(str(self.path)) as reopened:
            journal = Journal(reopened, tenant="north")
            self.assertEqual(journal.get("sku"), Record("sku", second.revision, 2))
            self.assertEqual(self.put(journal, "create", 1), first)
            self.assertEqual(journal.events(), events)
            third = self.put(journal, "after-reopen", 3, expected=second.revision)
            self.assertGreater(third.revision, second.revision)
        reopened.close()

    def test_recover_from_sqlite_backup_copy(self):
        saved = self.put(self.journal, "at-backup", 1)
        saved_events = self.journal.events()
        backup = self.path.with_name("backup.sqlite")
        with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(backup)) as dest:
            source.backup(dest)
        live = self.put(self.journal, "after-backup", 2, expected=saved.revision)
        self.provider.close()

        # Open the copy independently. This restores the saved database point,
        # not any consumer checkpoint or effects already delivered externally.
        with SQLiteJournalProvider(str(backup)) as restored:
            journal = Journal(restored, tenant="north")
            self.assertEqual(journal.get("sku"), Record("sku", saved.revision, 1))
            self.assertEqual(self.put(journal, "at-backup", 1), saved)
            self.assertEqual(journal.events(), saved_events)
            recovered = self.put(journal, "after-backup", 3, expected=saved.revision)
            self.assertGreater(recovered.revision, saved.revision)
            self.assertEqual(journal.get("sku"), Record("sku", recovered.revision, 3))
            self.assertEqual(journal.events(), saved_events + (
                Event(recovered.revision, "after-backup", "sku", TOPIC, {"new": 3}),
            ))
        source_journal = Journal(self.open_provider(), tenant="north")
        self.assertEqual(source_journal.get("sku"), Record("sku", live.revision, 2))

    def assert_refuses_unmodified(self, path):
        before = snapshot(path)
        # The contract specifies refusal but does not prescribe an exception type.
        with self.assertRaises(Exception):
            provider = SQLiteJournalProvider(str(path))
            self.addCleanup(provider.close)
        self.assertEqual(snapshot(path), before)

    def test_refuses_unrelated_nonempty_database(self):
        unrelated = self.path.with_name("unrelated.sqlite")
        with closing(sqlite3.connect(unrelated)) as conn, conn:
            conn.execute("CREATE TABLE unrelated(note TEXT NOT NULL)")
            conn.execute("INSERT INTO unrelated VALUES (?)", ("keep me",))
        self.assert_refuses_unmodified(unrelated)

    def test_refuses_unsupported_version_of_journal_schema(self):
        self.provider.close()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            # Change only the explicit version record in an otherwise valid schema.
            changed = conn.execute("UPDATE kwikmart_journal_meta SET version = ?", (999,))
            self.assertEqual(changed.rowcount, 1)
        self.assert_refuses_unmodified(self.path)


if __name__ == "__main__":
    unittest.main()
