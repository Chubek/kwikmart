"""Durable acceptance evidence for the inter-store shipment workflow.

The host owns the physical stock at both stores: these tests observe the
manifest, command evidence and mass-balance totals recorded by the SDK. No
test expects ``dispatch`` or ``receive`` to write an inventory balance.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sdk.shipments import CapabilityError, Conflict, Coordinator
from sdk.storage.kwikmart_storage import MemoryAdapter, SQLiteAdapter


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)
SHIPMENT_ID = "ship-1001"
SOURCE = "store-a"
DESTINATION = "store-b"
LINES = [("milk", "lot-1", 10), ("yogurt", "lot-2", 6)]
UNITS = 16
READ = {"shipments.read"}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def create(api, **overrides):
    values = dict(shipment_id=SHIPMENT_ID, source=SOURCE, destination=DESTINATION,
                  lines=LINES, carrier_ref="carrier-7", created_at=at(0),
                  grants={"shipments.create"})
    values.update(overrides)
    return api.create(**values)


def dispatch(api, revision, *, command_id="cmd-dispatch", actor="driver-1",
             when=None, shipment_id=SHIPMENT_ID, **overrides):
    values = dict(shipment_id=shipment_id, source=SOURCE, command_id=command_id,
                  actor=actor, at=at(60) if when is None else when,
                  expected_revision=revision, grants={"shipments.dispatch"})
    values.update(overrides)
    return api.dispatch(**values)


def receive(api, revision, *, receipt_id="rcpt-1", command_id="cmd-rcpt-1",
            actor="receiver-1", when=None, accepted=None, damaged=None, lost=None,
            destination=DESTINATION, shipment_id=SHIPMENT_ID, **overrides):
    values = dict(shipment_id=shipment_id, source=SOURCE, destination=destination,
                  command_id=command_id, receipt_id=receipt_id, actor=actor,
                  at=at(120) if when is None else when,
                  expected_revision=revision, accepted=accepted, damaged=damaged,
                  lost=lost, grants={"shipments.receive"})
    values.update(overrides)
    return api.receive(**values)


def hold(api, revision, *, hold_ref="pallet-9", command_id="cmd-hold",
         kind="hold", shipment_id=SHIPMENT_ID, **overrides):
    values = dict(shipment_id=shipment_id, source=SOURCE, command_id=command_id,
                  actor="clerk-1", at=at(30), expected_revision=revision,
                  hold_ref=hold_ref, grants={"shipments.hold"})
    values.update(overrides)
    return getattr(api, kind)(**values)


def totals(api, *, shipment_id=SHIPMENT_ID):
    return api.reconcile(shipment_id=shipment_id, source=SOURCE, grants=READ)


def view(api, *, shipment_id=SHIPMENT_ID):
    return api.get(shipment_id=shipment_id, source=SOURCE, grants=READ)


class OperatorWorkflowTest(unittest.TestCase):
    """One observable SQLite-backed workflow: create, dispatch, receive, replay, restart."""

    def test_create_dispatch_partial_receipts_replay_and_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "shipments.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                api = Coordinator(adapter)

                # 1. Register a two-line manifest; nothing is shipped yet.
                created = create(api)
                self.assertEqual(created.status, "reserved")
                self.assertEqual(created.data["destination"], DESTINATION)
                self.assertEqual(created.data["manifest"]["lines"], [
                    {"sku": "milk", "lot": "lot-1", "units": 10},
                    {"sku": "yogurt", "lot": "lot-2", "units": 6},
                ])
                self.assertEqual(created.data["manifest"]["digest"][:3], "sh-")
                self.assertIsNone(created.data["dispatch"])
                self.assertEqual(created.data["receipts"], [])
                initial = totals(api)
                for field in ("shipped", "source_debited", "in_transit", "accepted",
                              "damaged", "lost", "cancelled", "destination_added",
                              "receipt_count"):
                    self.assertEqual(initial[field], 0, field)
                self.assertEqual(initial["status"], "reserved")
                self.assertFalse(initial["held"])
                self.assertIsNone(initial["hold_ref"])
                self.assertIsNone(initial["dispatch_at"])
                self.assertFalse(initial["expired_on_arrival"])
                self.assertTrue(initial["balanced"])
                self.assertEqual(initial["per_line"], {
                    "milk/lot-1": {"units": 10, "accepted": 0, "damaged": 0,
                                   "lost": 0, "in_transit": 0},
                    "yogurt/lot-2": {"units": 6, "accepted": 0, "damaged": 0,
                                     "lost": 0, "in_transit": 0},
                })

                # 2. Dispatch evidence, then replay the identical command.
                dispatched = dispatch(api, created.revision)
                self.assertEqual(dispatched.status, "in_transit")
                self.assertEqual(dispatched.data["dispatch"]["command_id"], "cmd-dispatch")
                self.assertEqual(len(dispatched.data["history"]), 1)
                self.assertEqual(set(dispatched.data["commands"]), {"cmd-dispatch"})
                after_dispatch = totals(api)
                self.assertEqual(after_dispatch["shipped"], UNITS)
                self.assertEqual(after_dispatch["source_debited"], UNITS)
                self.assertEqual(after_dispatch["in_transit"], UNITS)
                self.assertEqual(after_dispatch["destination_added"], 0)
                self.assertTrue(after_dispatch["balanced"])

                # A client retry reloads the current revision before resending.
                replayed = dispatch(api, dispatched.revision)
                self.assertEqual(replayed.revision, dispatched.revision)
                self.assertEqual(replayed.data, dispatched.data)
                self.assertEqual(replayed.data["receipts"], [])
                self.assertEqual(len(replayed.data["history"]), 1)
                self.assertEqual(set(replayed.data["commands"]), {"cmd-dispatch"})
                self.assertEqual(totals(api), after_dispatch)

                # 3. A partial receipt, then a second receipt closing the shipment.
                first = receive(api, dispatched.revision,
                                accepted={"milk/lot-1": 4}, damaged={"milk/lot-1": 2})
                self.assertEqual(first.status, "receiving")
                self.assertEqual(len(first.data["receipts"]), 1)
                self.assertEqual(len(first.data["history"]), 2)
                partial = totals(api)
                self.assertEqual(partial["shipped"], UNITS)
                self.assertEqual(partial["accepted"], 4)
                self.assertEqual(partial["damaged"], 2)
                self.assertEqual(partial["lost"], 0)
                self.assertEqual(partial["in_transit"], 10)
                self.assertEqual(partial["destination_added"], 4)
                self.assertEqual(partial["receipt_count"], 1)
                self.assertTrue(partial["balanced"])
                self.assertEqual(partial["shipped"], sum(
                    partial[field] for field in
                    ("accepted", "damaged", "lost", "in_transit")))

                second = receive(api, first.revision, receipt_id="rcpt-2",
                                 command_id="cmd-rcpt-2", actor="receiver-2", when=at(180),
                                 accepted={"milk/lot-1": 3, "yogurt/lot-2": 5},
                                 lost={"milk/lot-1": 1, "yogurt/lot-2": 1})
                self.assertEqual(second.status, "closed")
                self.assertEqual(len(second.data["receipts"]), 2)
                self.assertEqual(len(second.data["history"]), 3)
                self.assertEqual([row["receipt_id"] for row in second.data["receipts"]],
                                 ["rcpt-1", "rcpt-2"])
                final = totals(api)
                self.assertEqual(final["status"], "closed")
                self.assertEqual(final["shipped"], UNITS)
                self.assertEqual(final["source_debited"], UNITS)
                self.assertEqual(final["in_transit"], 0)
                self.assertEqual(final["accepted"], 12)
                self.assertEqual(final["damaged"], 2)
                self.assertEqual(final["lost"], 2)
                self.assertEqual(final["cancelled"], 0)
                self.assertEqual(final["destination_added"], 12)
                self.assertEqual(final["receipt_count"], 2)
                self.assertTrue(final["balanced"])
                self.assertEqual(final["shipped"], sum(
                    final[field] for field in
                    ("accepted", "damaged", "lost", "in_transit")))
                for line, row in final["per_line"].items():
                    self.assertEqual(row["units"], sum(
                        row[field] for field in
                        ("accepted", "damaged", "lost", "in_transit")), line)
                    self.assertEqual(row["in_transit"], 0, line)

                # 4. Receipt-ID replay under a new command ID must not double credit.
                receipt_replay = receive(api, second.revision, receipt_id="rcpt-2",
                                         command_id="cmd-rcpt-2-retry",
                                         actor="receiver-2", when=at(180),
                                         accepted={"milk/lot-1": 3, "yogurt/lot-2": 5},
                                         lost={"milk/lot-1": 1, "yogurt/lot-2": 1})
                self.assertEqual(receipt_replay.revision, second.revision)
                self.assertEqual(receipt_replay.data, second.data)
                self.assertEqual(len(receipt_replay.data["receipts"]), 2)
                self.assertEqual(len(receipt_replay.data["history"]), 3)
                self.assertEqual(set(receipt_replay.data["commands"]),
                                 {"cmd-dispatch", "cmd-rcpt-1", "cmd-rcpt-2"})
                self.assertEqual(totals(api), final)

                # A reused command ID with different content is a conflict.
                with self.assertRaises(Conflict):
                    dispatch(api, second.revision, actor="driver-2")
                with self.assertRaises(Conflict):
                    receive(api, second.revision, accepted={"milk/lot-1": 5},
                            damaged={"milk/lot-1": 2})
                self.assertEqual(view(api).revision, second.revision)
                self.assertEqual(totals(api), final)

                observed = view(api)
                self.assertEqual(observed.revision, second.revision)
                self.assertEqual(observed.status, "closed")
            finally:
                adapter.close()

            # 7. Close the adapter; a new Coordinator on the same path sees everything.
            adapter = SQLiteAdapter(path)
            try:
                reopened = Coordinator(adapter)
                loaded = view(reopened)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded.revision, observed.revision)
                self.assertEqual(loaded.status, "closed")
                self.assertEqual([row["receipt_id"] for row in loaded.data["receipts"]],
                                 ["rcpt-1", "rcpt-2"])
                self.assertEqual(loaded.data["receipts"][0]["accepted"], {"milk/lot-1": 4})
                self.assertEqual(loaded.data["receipts"][0]["damaged"], {"milk/lot-1": 2})
                self.assertEqual(loaded.data["receipts"][1]["lost"],
                                 {"milk/lot-1": 1, "yogurt/lot-2": 1})
                self.assertEqual(loaded.data["dispatch"]["command_id"], "cmd-dispatch")
                persisted = totals(reopened)
                self.assertEqual(persisted, final)
                self.assertEqual(persisted["shipped"], UNITS)
                self.assertEqual(persisted["accepted"], 12)
                self.assertEqual(persisted["destination_added"], 12)
                self.assertEqual(persisted["in_transit"], 0)
                self.assertEqual(persisted["receipt_count"], 2)
                self.assertTrue(persisted["balanced"])
            finally:
                adapter.close()

    def test_restart_preserves_receipt_identity_and_allows_the_closing_receipt(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "in-transit.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                api = Coordinator(adapter)
                created = create(api)
                dispatched = dispatch(api, created.revision)
                partial = receive(api, dispatched.revision,
                                  accepted={"milk/lot-1": 4},
                                  damaged={"milk/lot-1": 2})
                before = totals(api)
            finally:
                adapter.close()

            adapter = SQLiteAdapter(path)
            try:
                reopened = Coordinator(adapter)
                loaded = view(reopened)
                self.assertEqual(loaded.revision, partial.revision)
                self.assertEqual(loaded.status, "receiving")
                self.assertEqual(len(loaded.data["receipts"]), 1)
                self.assertEqual([row["receipt_id"] for row in loaded.data["receipts"]],
                                 ["rcpt-1"])
                self.assertEqual(totals(reopened), before)

                # The persisted receipt ID still suppresses a duplicate credit.
                replayed = receive(reopened, loaded.revision,
                                   command_id="cmd-rcpt-1-retry",
                                   accepted={"milk/lot-1": 4},
                                   damaged={"milk/lot-1": 2})
                self.assertEqual(replayed.revision, loaded.revision)
                self.assertEqual(totals(reopened), before)

                closed = receive(reopened, loaded.revision, receipt_id="rcpt-2",
                                 command_id="cmd-rcpt-2", actor="receiver-2", when=at(180),
                                 accepted={"milk/lot-1": 3, "yogurt/lot-2": 5},
                                 lost={"milk/lot-1": 1, "yogurt/lot-2": 1})
                self.assertEqual(closed.status, "closed")
                final = totals(reopened)
                self.assertEqual(final["shipped"], UNITS)
                self.assertEqual(final["in_transit"], 0)
                self.assertEqual(final["accepted"], 12)
                self.assertEqual(final["receipt_count"], 2)
                self.assertTrue(final["balanced"])
            finally:
                adapter.close()


class ShipmentNegativeTest(unittest.TestCase):
    def setUp(self):
        self.api = Coordinator(MemoryAdapter())
        self.created = create(self.api)

    def test_denied_capabilities_and_stale_revision(self):
        with self.assertRaises(CapabilityError):
            create(self.api, grants=set())
        with self.assertRaises(CapabilityError):
            dispatch(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            receive(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            hold(self.api, self.created.revision, grants=set())
        with self.assertRaises(Conflict):
            dispatch(self.api, self.created.revision + 1)
        with self.assertRaises(Conflict):
            receive(self.api, self.created.revision + 1)
        unchanged = view(self.api)
        self.assertEqual(unchanged.revision, self.created.revision)
        self.assertEqual(unchanged.status, "reserved")
        self.assertEqual(unchanged.data["history"], [])
        self.assertEqual(unchanged.data["commands"], {})
        self.assertEqual(totals(self.api)["shipped"], 0)

    def test_receive_destination_must_match_the_stored_destination(self):
        dispatched = dispatch(self.api, self.created.revision)
        with self.assertRaises(Conflict):
            receive(self.api, dispatched.revision, destination="store-c")
        unchanged = view(self.api)
        self.assertEqual(unchanged.revision, dispatched.revision)
        self.assertEqual(unchanged.status, "in_transit")
        self.assertEqual(unchanged.data["receipts"], [])
        self.assertEqual(totals(self.api)["shipped"], UNITS)

    def test_get_pending_and_reconcile_require_read(self):
        scope = dict(shipment_id=SHIPMENT_ID, source=SOURCE)
        with self.assertRaises(CapabilityError):
            self.api.get(**scope, grants=set())
        with self.assertRaises(CapabilityError):
            self.api.pending(source=SOURCE, grants=set())
        with self.assertRaises(CapabilityError):
            self.api.reconcile(**scope, grants=set())
        with self.assertRaises(CapabilityError):
            self.api.get(**scope)
        with self.assertRaises(CapabilityError):
            list(self.api.pending(source=SOURCE))
        with self.assertRaises(CapabilityError):
            self.api.reconcile(**scope)
        self.assertEqual(view(self.api).status, "reserved")
        self.assertEqual([row.data["shipment_id"] for row in
                          self.api.pending(source=SOURCE, grants=READ)], [SHIPMENT_ID])
        self.assertEqual(list(self.api.pending(source="store-b", grants=READ)), [])
        self.assertIsNone(self.api.get(shipment_id=SHIPMENT_ID, source="store-b", grants=READ))
        self.assertTrue(totals(self.api)["balanced"])

    def test_held_pallet_blocks_dispatch(self):
        held = hold(self.api, self.created.revision)
        self.assertEqual(held.status, "reserved")
        self.assertTrue(held.data["held"])
        self.assertEqual(held.data["hold_ref"], "pallet-9")
        evidence = totals(self.api)
        self.assertTrue(evidence["held"])
        self.assertEqual(evidence["hold_ref"], "pallet-9")
        self.assertEqual(evidence["shipped"], 0)
        self.assertTrue(evidence["balanced"])
        with self.assertRaises((ValueError, Conflict)):
            dispatch(self.api, held.revision)
        with self.assertRaises((ValueError, Conflict)):
            hold(self.api, held.revision, command_id="cmd-hold-2",
                 hold_ref="pallet-10")
        blocked = view(self.api)
        self.assertEqual(blocked.revision, held.revision)
        self.assertIsNone(blocked.data["dispatch"])
        self.assertEqual(len(blocked.data["history"]), 1)
        with self.assertRaises((ValueError, Conflict)):
            hold(self.api, held.revision, kind="release", command_id="cmd-release-bad",
                 hold_ref="pallet-10")
        released = hold(self.api, held.revision, kind="release",
                        command_id="cmd-release", hold_ref="pallet-9")
        self.assertFalse(released.data["held"])
        self.assertIsNone(released.data["hold_ref"])
        self.assertIsNone(totals(self.api)["hold_ref"])
        self.assertEqual(dispatch(self.api, released.revision).status, "in_transit")

    def test_held_pallet_blocks_receipt(self):
        dispatched = dispatch(self.api, self.created.revision)
        held = hold(self.api, dispatched.revision)
        self.assertEqual(held.status, "in_transit")
        with self.assertRaises((ValueError, Conflict)):
            receive(self.api, held.revision, accepted={"milk/lot-1": 4})
        blocked = view(self.api)
        self.assertEqual(blocked.revision, held.revision)
        self.assertEqual(blocked.data["receipts"], [])
        self.assertEqual(totals(self.api)["in_transit"], UNITS)
        self.assertTrue(totals(self.api)["balanced"])
        released = hold(self.api, held.revision, kind="release",
                        command_id="cmd-release", hold_ref="pallet-9")
        receipt = receive(self.api, released.revision,
                          accepted={"milk/lot-1": 4})
        self.assertEqual(receipt.status, "receiving")
        self.assertEqual(totals(self.api)["destination_added"], 4)
        self.assertEqual(totals(self.api)["accepted"], 4)
        self.assertEqual(totals(self.api)["in_transit"], 12)
        self.assertTrue(totals(self.api)["balanced"])

    def test_cancelled_reservation_records_reason_and_is_never_shipped(self):
        cancelled = self.api.cancel(
            shipment_id=SHIPMENT_ID, source=SOURCE, command_id="cmd-cancel",
            actor="clerk-1", at=at(45), expected_revision=self.created.revision,
            reason="carrier never arrived", grants={"shipments.cancel"},
        )
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.data["cancellation"]["reason"], "carrier never arrived")
        self.assertEqual(cancelled.data["cancellation"]["command_id"], "cmd-cancel")
        self.assertIsNone(cancelled.data["dispatch"])
        self.assertEqual(cancelled.data["receipts"], [])
        evidence = totals(self.api)
        self.assertEqual(evidence["status"], "cancelled")
        self.assertEqual(evidence["cancelled"], UNITS)
        self.assertEqual(evidence["shipped"], 0)
        self.assertEqual(evidence["source_debited"], 0)
        self.assertEqual(evidence["destination_added"], 0)
        self.assertEqual(evidence["in_transit"], 0)
        self.assertTrue(evidence["balanced"])
        self.assertEqual(list(self.api.pending(source=SOURCE, grants=READ)), [])
        with self.assertRaises((ValueError, Conflict)):
            dispatch(self.api, cancelled.revision)
        self.assertEqual(view(self.api).revision, cancelled.revision)
        self.assertEqual(totals(self.api), evidence)


if __name__ == "__main__":
    unittest.main()
