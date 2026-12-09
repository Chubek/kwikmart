from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sdk.shrink import CapabilityError, Conflict, Coordinator, reconcile
from sdk.storage.kwikmart_storage import Model, SQLiteAdapter, Store

T = datetime(2030, 1, 1, tzinfo=timezone.utc)


def event(event_id, kind, quantity, second, **extra):
    return dict(event_id=event_id, kind=kind, quantity=quantity,
                at=T + timedelta(seconds=second), **extra)


class ShrinkTests(unittest.TestCase):
    def test_timing_and_unresolved_evidence(self):
        result = reconcile(book_units=8, counted_units=7, counted_at=T,
                           cutoff=T + timedelta(seconds=10), events=[
                               event("sale", "sale", -2, 5),
                               event("waste", "waste", -1, -1, posted=False),
                               event("transfer", "transfer_out", -2, -2,
                                     posted=False, resolved=False),
                           ])
        self.assertEqual(result["expected_at_count"], 10)
        self.assertEqual(result["timing_units"], -2)
        self.assertEqual(result["explanation"], {"waste": -1})
        self.assertEqual(result["unexplained_units"], -2)
        self.assertIn("unresolved_transfer:transfer", result["data_quality"])

    def test_pack_mismatch_and_unresolved_item(self):
        result = reconcile(book_units=10, counted_units=4, counted_at=T, cutoff=T,
                           events=[event("pack", "damage", -2, -1, posted=False,
                                         pack_size=2)],
                           count_pack_size=2, expected_pack_size=1)
        self.assertEqual(result["explanation"], {})
        self.assertEqual(result["unexplained_units"], -6)
        self.assertEqual(result["data_quality"],
                         ["event_pack_size_mismatch:pack", "pack_size_mismatch"])

    def test_authorized_ledger_owner_and_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "evidence.sqlite")
            adapter = SQLiteAdapter(path)
            coordinator = Coordinator(adapter)
            scope = dict(store_id="s", session_id="c")
            count = coordinator.open_count(
                **scope, location="aisle", sku="milk", uom="unit", counter="clerk",
                counter_role="counter", counted_at=T, cutoff=T + timedelta(seconds=10),
                counted_quantity=7, book_units=8,
                events=[event("sale", "sale", -2, 5),
                        event("waste", "waste", -1, -1, posted=False)],
                grants=("shrink.count",))
            self.assertEqual(count.data["breakdown"]["explanation"], {"waste": -1})
            proposed = coordinator.propose(**scope, expected_revision=count.revision,
                                          proposal_id="p", proposed_by="clerk",
                                          reason="variance", evidence_ref="review",
                                          grants=("shrink.propose",))
            approved = coordinator.approve(**scope, expected_revision=proposed.revision,
                                           proposal_id="p", approver="lead",
                                           grants=("shrink.approve",))
            self.assertEqual(coordinator.approve(**scope, expected_revision=proposed.revision,
                                                proposal_id="p", approver="lead",
                                                grants=("shrink.approve",)).revision,
                             approved.revision)
            with self.assertRaises(Conflict):
                coordinator.approve(**scope, expected_revision=approved.revision,
                                    proposal_id="p", approver="other",
                                    grants=("shrink.approve",))
            # Fixture ledger owner independently applies the authorized correction.
            ledger = Store(adapter, Model.KV, "fixture.ledger")
            ledger.put("milk", {"balance": 8, "posted": {}}, expected=0)
            adjustment = approved.data["proposal"]["quantity"]
            current = ledger.get("milk")
            balance = current.value["balance"] + adjustment
            ledger.put("milk", {"balance": balance, "posted": {"p": adjustment}},
                       expected=current.revision)
            posted = coordinator.record_posting(
                **scope, expected_revision=approved.revision, proposal_id="p",
                ledger_reference="ledger-p", balance_after=balance,
                grants=("shrink.record_posting",))
            self.assertEqual(posted.data["posting"]["balance_after"], 6)
            self.assertEqual(posted.data["breakdown"]["book_units"], 8)
            adapter.close()
            adapter = SQLiteAdapter(path)
            try:
                restored = Coordinator(adapter).get(**scope, grants=("shrink.read",))
                persisted = Store(adapter, Model.KV, "fixture.ledger").get("milk")
                self.assertEqual(persisted.value["balance"], 6)
                self.assertEqual(restored.data["posting"]["balance_after"],
                                 persisted.value["balance"])
                with self.assertRaises(CapabilityError):
                    Coordinator(adapter).get(**scope)
            finally:
                adapter.close()

    def test_unresolved_transfer_blocks_proposal(self):
        from sdk.storage.kwikmart_storage import MemoryAdapter
        coordinator = Coordinator(MemoryAdapter())
        scope = dict(store_id="s", session_id="c")
        count = coordinator.open_count(
            **scope, location="a", sku="x", uom="unit", counter="c",
            counter_role="counter", counted_at=T, cutoff=T, counted_quantity=1,
            book_units=5, events=[event("t", "transfer_out", -1, -1,
                                      posted=False, resolved=False)],
            grants=("shrink.count",))
        with self.assertRaises(ValueError):
            coordinator.propose(**scope, expected_revision=count.revision, proposal_id="p",
                                proposed_by="c", reason="variance", evidence_ref="e",
                                grants=("shrink.propose",))


if __name__ == "__main__":
    unittest.main()
