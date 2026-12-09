"""Deterministic Coordinator races through the real Storage Adapter CAS."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Barrier, BrokenBarrierError, Lock
import unittest

from sdk.returns import Conflict, Coordinator, Observation, entitlement
from sdk.storage.kwikmart_storage import Conflict as StorageConflict
from sdk.storage.kwikmart_storage import MemoryAdapter


SCOPE = {"store_id": "store-1", "sale_id": "sale-1"}
LINE = "line-1"
SOLD_AT = datetime(2030, 1, 1, tzinfo=timezone.utc)
REQUESTED_AT = datetime(2030, 1, 2, tzinfo=timezone.utc)
TIMEOUT = 5


class GatedMemoryAdapter(MemoryAdapter):
    """Pause two prepared writes before either can enter MemoryAdapter's CAS."""

    def __init__(self):
        super().__init__()
        self._trace_lock = Lock()
        self._gates = []
        self.write_expectations = []
        self.cas_conflicts = 0

    @contextmanager
    def gate_next_two_writes(self):
        gate = Barrier(2, timeout=TIMEOUT)
        with self._trace_lock:
            self._gates = [gate, gate]
        try:
            yield
        finally:
            gate.abort()
            with self._trace_lock:
                self._gates.clear()

    def write(self, space, key, payload, expected):
        with self._trace_lock:
            self.write_expectations.append(expected)
            gate = self._gates.pop() if self._gates else None
        if gate is not None:
            try:
                gate.wait()
            except BrokenBarrierError as error:
                raise AssertionError("both writers must reach the pre-CAS barrier") from error
        try:
            return super().write(space, key, payload, expected)
        except StorageConflict:
            with self._trace_lock:
                self.cas_conflicts += 1
            raise


def register(api, receipt_id="receipt-1"):
    return api.register(
        **SCOPE, receipt_id=receipt_id, tender_id="tender-1", currency="CAD",
        captured_minor=900, sold_at=SOLD_AT, grants={"returns.register"},
        lines=[{"line_id": LINE, "sku": "drink", "kind": "merchandise",
                "sold_units": 3, "prior_refunded_units": 1, "unit_refund_minor": 300}],
    )


def request(api, revision, return_id, *, units=1):
    return api.command(
        "request", **SCOPE, return_id=return_id, command_id=f"request-{return_id}",
        actor="clerk-1", at=REQUESTED_AT, expected_revision=revision,
        line_id=LINE, requested_units=units, grants={"returns.request"},
    )


class ReturnsConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.adapter = GatedMemoryAdapter()
        self.addCleanup(self.adapter.close)
        self.first = Coordinator(self.adapter)
        self.second = Coordinator(self.adapter)

    def current(self):
        return self.second.get(**SCOPE, grants={"returns.read"})

    def race(self, first, second, *, expected_revision):
        def run(call):
            try:
                return call()
            except Conflict as error:
                return error

        writes_before = len(self.adapter.write_expectations)
        conflicts_before = self.adapter.cas_conflicts
        # Abort the barrier before the executor joins workers on any failure.
        with ThreadPoolExecutor(max_workers=2) as pool, self.adapter.gate_next_two_writes():
            futures = [pool.submit(run, call) for call in (first, second)]
            results = [future.result(timeout=2 * TIMEOUT) for future in futures]
        self.assertEqual(self.adapter.write_expectations[writes_before:], [expected_revision] * 2)
        self.assertEqual(self.adapter.cas_conflicts - conflicts_before, 1)
        return results

    def winner_index(self, results):
        winners = [i for i, result in enumerate(results) if isinstance(result, Observation)]
        self.assertEqual(len(winners), 1, results)
        winner = winners[0]
        self.assertIsInstance(results[1 - winner], Conflict)
        return winner

    def assert_only_request(self, observed, return_id, units):
        command_id = f"request-{return_id}"
        self.assertEqual(observed.data["history"], [command_id])
        self.assertEqual(set(observed.data["commands"]), {command_id})
        self.assertEqual(observed.data["commands"][command_id]["return_id"], return_id)
        self.assertEqual(observed.data["cases"], {
            return_id: {"line_id": LINE, "requested_units": units, "status": "requested",
                        "inspection": None, "intent": None, "resolution": None,
                        "cancellation": None},
        })

    def test_distinct_writers_compete_for_last_units_at_same_revision(self):
        initial = register(self.first)
        rev = initial.revision
        self.assertEqual(entitlement.remaining_units(initial.data, LINE), 2)
        results = self.race(
            lambda: request(self.first, rev, "return-a", units=2),
            lambda: request(self.second, rev, "return-b", units=2),
            expected_revision=rev,
        )
        winner = self.winner_index(results)
        stored = self.current()
        self.assertEqual(stored, results[winner])
        self.assertGreater(stored.revision, rev)
        self.assertEqual(stored.data["sale"], initial.data["sale"])
        self.assert_only_request(stored, ("return-a", "return-b")[winner], 2)
        self.assertEqual(entitlement.remaining_units(stored.data, LINE), 0)

    def test_identical_concurrent_command_replays_after_cas_conflict(self):
        rev = register(self.first).revision
        results = self.race(
            lambda: request(self.first, rev, "return-a"),
            lambda: request(self.second, rev, "return-a"),
            expected_revision=rev,
        )
        stored = self.current()
        self.assertIsInstance(stored, Observation)
        self.assertEqual(results, [stored, stored])
        self.assertGreater(stored.revision, rev)
        self.assert_only_request(stored, "return-a", 1)
        self.assertEqual(entitlement.remaining_units(stored.data, LINE), 1)

        # A stale replay must return even later evidence without attempting a write.
        advanced = request(self.first, stored.revision, "return-b")
        writes_before = len(self.adapter.write_expectations)
        self.assertEqual(request(self.second, rev, "return-a"), advanced)
        self.assertEqual(self.current(), advanced)
        self.assertEqual(len(self.adapter.write_expectations), writes_before)

    def test_same_seed_concurrent_registration_returns_one_record(self):
        results = self.race(
            lambda: register(self.first), lambda: register(self.second), expected_revision=0,
        )
        stored = self.current()
        self.assertIsInstance(stored, Observation)
        self.assertEqual(results, [stored, stored])
        self.assertEqual(stored.data["sale"]["receipt_id"], "receipt-1")
        self.assertEqual(stored.data["history"], [])

    def test_different_seeds_racing_to_register_cannot_overwrite_winner(self):
        receipts = ("receipt-a", "receipt-b")
        results = self.race(
            lambda: register(self.first, receipts[0]),
            lambda: register(self.second, receipts[1]),
            expected_revision=0,
        )
        winner = self.winner_index(results)
        stored = self.current()
        self.assertEqual(stored, results[winner])
        self.assertEqual(stored.data["sale"]["receipt_id"], receipts[winner])
        self.assertEqual(stored.data["history"], [])

    def test_stale_distinct_command_conflicts_without_new_evidence(self):
        rev = register(self.first).revision
        accepted = request(self.first, rev, "return-a")
        writes_before = len(self.adapter.write_expectations)
        with self.assertRaises(Conflict):
            request(self.second, rev, "return-b")
        self.assertEqual(self.current(), accepted)
        self.assertEqual(len(self.adapter.write_expectations), writes_before)

        # The distinct command was otherwise valid and did not consume its ID.
        retried = request(self.second, accepted.revision, "return-b")
        self.assertGreater(retried.revision, accepted.revision)
        self.assertEqual(retried.data["history"], ["request-return-a", "request-return-b"])


if __name__ == "__main__":
    unittest.main()
