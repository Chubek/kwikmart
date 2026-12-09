from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sdk.fresh import CapabilityError, Conflict, Coordinator, Policy
from sdk.fresh.disposition import markdown_suggestion
from sdk.storage.kwikmart_storage import MemoryAdapter, SQLiteAdapter


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


POLICY = Policy("fresh-a", [(600, 1000), (120, 2500)])


def suggestion(**overrides):
    values = dict(regular_price_cents=1450, as_of=at(200), sell_until=at(600),
                  donate_until=None, donation_eligible=False, held=False)
    values.update(overrides)
    return markdown_suggestion(POLICY, **values)


class PureHelperTest(unittest.TestCase):
    def test_closest_tier_wins_and_sale_cutoff_is_exclusive(self):
        first = suggestion(as_of=at(200))
        self.assertEqual(first["triggered_rule"], "closest_tier")
        self.assertEqual(first["triggered_tier"], [600, 1000])
        self.assertEqual(first["markdown_price_cents"], 1305)
        self.assertFalse(first["donation_candidate"])

        closer = suggestion(as_of=at(500))
        self.assertEqual(closer["triggered_tier"], [120, 2500])
        self.assertEqual(closer["markdown_price_cents"], 1088)

        cutoff = suggestion(as_of=at(600))
        self.assertIsNone(cutoff["markdown_price_cents"])
        self.assertEqual(cutoff["triggered_rule"], "no_active_tier")
        self.assertIn("sale_cutoff_reached", cutoff["reasons"])

    def test_held_item_explains_no_suggestion(self):
        held = suggestion(held=True, donate_until=at(500), donation_eligible=True)
        self.assertIsNone(held["markdown_price_cents"])
        self.assertFalse(held["donation_candidate"])
        self.assertEqual(held["reasons"], ["stock_held"])

    def test_timezone_normalization_and_donation_window_boundary(self):
        shifted = at(200).astimezone(timezone(timedelta(hours=3, minutes=30)))
        local = suggestion(as_of=shifted)
        self.assertEqual(local["as_of"], at(200).isoformat())

        before = suggestion(as_of=at(499), donate_until=at(500), donation_eligible=True)
        self.assertTrue(before["donation_candidate"])
        boundary = suggestion(as_of=at(500), donate_until=at(500), donation_eligible=True)
        self.assertFalse(boundary["donation_candidate"])
        self.assertIn("no_active_donation_window", boundary["reasons"])


class CoordinatorTest(unittest.TestCase):
    def setUp(self):
        self.coordinator = Coordinator(MemoryAdapter())
        self.scope = dict(store_id="store-a", sku="milk", lot="lot-1")

    def open_lot(self, **overrides):
        values = dict(**self.scope, location="shelf-1", quantity=10, price_cents=1450,
                      policy=POLICY, sell_until=at(600), donate_until=at(500),
                      donation_eligible=True, grants=("fresh.open",))
        values.update(overrides)
        return self.coordinator.open_lot(**values)

    def suggest(self, **overrides):
        values = dict(**self.scope, suggester="clerk", as_of=at(200),
                      expected_revision=1, grants=("fresh.suggest",))
        values.update(overrides)
        return self.coordinator.suggest(**values)

    def disposition(self, **overrides):
        values = dict(**self.scope, kind="donate", quantity=4, reason_text="surplus",
                      handover_ref="charity-1", operation_id="op-1",
                      expected_revision=2, as_of=at(250), grants=("fresh.disposition",))
        values.update(overrides)
        return self.coordinator.record_disposition(**values)

    def test_suggestion_is_not_price_publication(self):
        opened = self.open_lot(donate_until=None)
        self.assertEqual(opened.status, "sellable")
        observed = self.suggest()
        self.assertEqual(observed.status, "markdown_eligible")
        self.assertIsNone(observed.data["price_publication"])
        tip = observed.data["suggestion"]
        self.assertEqual(tip["triggered_rule"], "closest_tier")
        self.assertEqual(tip["markdown_price_cents"], 1305)
        self.assertEqual(tip["suggester"], "clerk")

        published = self.coordinator.publish_price(
            **self.scope, approver="lead", suggestion_id=tip["suggestion_id"],
            effective_from=at(300), effective_until=at(600), expected_revision=2,
            grants=("fresh.publish",))
        self.assertEqual(published.status, "sellable")
        snap = published.data["price_publication"]
        self.assertEqual(snap["price_cents"], 1305)
        self.assertEqual(snap["approver"], "lead")
        self.assertEqual(snap["effective_from"], at(300).isoformat())
        self.assertEqual(snap["effective_until"], at(600).isoformat())
        self.assertEqual(snap["suggestion_id"], tip["suggestion_id"])

    def test_status_model_and_held_items_get_no_suggestion(self):
        self.open_lot()
        review = self.suggest()
        self.assertEqual(review.status, "donation_review")
        self.assertTrue(review.data["suggestion"]["donation_candidate"])

        held = self.coordinator.set_hold(
            **self.scope, held=True, hold_ref="recall-9", expected_revision=2,
            grants=("fresh.hold",))
        self.assertTrue(held.data["held"])
        self.assertEqual(held.status, "donation_review")
        muted = self.suggest(expected_revision=3)
        self.assertIsNone(muted.data["suggestion"]["markdown_price_cents"])
        self.assertFalse(muted.data["suggestion"]["donation_candidate"])
        self.assertEqual(muted.status, "donation_review")
        with self.assertRaises(ValueError):
            self.coordinator.publish_price(
                **self.scope, approver="lead",
                suggestion_id=muted.data["suggestion"]["suggestion_id"],
                effective_from=at(300), effective_until=at(600), expected_revision=4,
                grants=("fresh.publish",))

        cleared = self.coordinator.set_hold(
            **self.scope, held=False, hold_ref=None, expected_revision=4,
            grants=("fresh.hold",))
        self.assertFalse(cleared.data["held"])
        self.assertIsNone(cleared.data["hold_ref"])

    def test_non_eligible_item_is_not_suggested_for_donation(self):
        self.open_lot(donation_eligible=False)
        observed = self.suggest()
        self.assertFalse(observed.data["suggestion"]["donation_candidate"])
        self.assertIn("donation_eligibility_not_confirmed",
                      observed.data["suggestion"]["reasons"])
        self.assertEqual(observed.status, "markdown_eligible")

    def test_stale_and_unauthorized_approval_are_rejected(self):
        self.open_lot(donate_until=None)
        tip = self.suggest().data["suggestion"]
        base = dict(**self.scope, effective_from=at(300), effective_until=at(600),
                    grants=("fresh.publish",))
        with self.assertRaises(Conflict):
            self.coordinator.publish_price(approver="lead", suggestion_id="fd-wrong",
                                           expected_revision=2, **base)
        with self.assertRaises(CapabilityError):
            self.coordinator.publish_price(approver="clerk",
                                           suggestion_id=tip["suggestion_id"],
                                           expected_revision=2, **base)
        with self.assertRaises(ValueError):
            self.coordinator.publish_price(approver="lead",
                                           suggestion_id=tip["suggestion_id"],
                                           expected_revision=2,
                                           **(base | {"effective_from": at(100)}))
        with self.assertRaises(Conflict):
            self.coordinator.publish_price(approver="lead",
                                           suggestion_id=tip["suggestion_id"],
                                           expected_revision=1, **base)

    def test_recall_after_suggestion_blocks_handoff(self):
        self.open_lot()
        blocked_at = self.suggest()
        self.assertEqual(blocked_at.status, "donation_review")
        recalled = self.coordinator.set_hold(
            **self.scope, held=True, hold_ref="recall-9", expected_revision=2,
            grants=("fresh.hold",))
        self.assertIsNotNone(recalled.data["suggestion"])
        with self.assertRaises(ValueError):
            self.disposition(expected_revision=3)
        cleared = self.coordinator.set_hold(
            **self.scope, held=False, hold_ref=None, expected_revision=3,
            grants=("fresh.hold",))
        self.assertEqual(cleared.data["remaining"], 10)
        completed = self.disposition(expected_revision=4)
        self.assertEqual(completed.data["remaining"], 6)

    def test_disposition_is_separate_idempotent_movement(self):
        self.open_lot()
        self.suggest()
        first = self.disposition()
        self.assertEqual(first.data["remaining"], 6)
        self.assertEqual(len(first.data["movements"]), 1)
        row = first.data["movements"][0]
        self.assertEqual((row["kind"], row["quantity"], row["reason"], row["handover_ref"]),
                         ("donate", 4, "surplus", "charity-1"))

        replay = self.disposition(expected_revision=2)
        self.assertEqual(replay.revision, first.revision)
        self.assertEqual(replay.data["remaining"], 6)
        self.assertEqual(len(replay.data["movements"]), 1)
        with self.assertRaises(Conflict):
            self.disposition(expected_revision=2, quantity=5)
        with self.assertRaises(ValueError):
            self.disposition(expected_revision=3, operation_id="op-2", quantity=7)
        with self.assertRaises(Conflict):
            self.disposition(expected_revision=1, operation_id="op-2", quantity=1)

    def test_partial_lots_and_final_status(self):
        self.open_lot()
        self.suggest()
        partial = self.disposition()
        self.assertEqual(partial.status, "donation_review")
        disposed = self.disposition(kind="dispose", quantity=6, reason_text="recalled",
                                    handover_ref="waste-1", operation_id="op-2",
                                    expected_revision=3)
        self.assertEqual(disposed.data["remaining"], 0)
        self.assertEqual(disposed.status, "disposed")
        self.assertEqual(len(disposed.data["movements"]), 2)

    def test_production_yield_is_idempotent_evidence(self):
        args = dict(store_id="store-a", batch_id="b-1", inputs={"flour": 700, "water": 300},
                    finished_grams=875, scrap_grams=100, operation_id="op-1",
                    grants=("fresh.production",))
        report = self.coordinator.record_batch(**args)["report"]
        self.assertEqual((report["ingredients_grams"], report["finished_grams"],
                          report["variance_grams"], report["yield_basis_points"]),
                         (1000, 875, 25, 8750))
        self.assertEqual(self.coordinator.record_batch(**args), {"report": report,
                                                                 "operation_id": "op-1"})
        with self.assertRaises(Conflict):
            self.coordinator.record_batch(**(args | {"finished_grams": 800}))
        with self.assertRaises(CapabilityError):
            self.coordinator.record_batch(**(args | {"grants": ()}))

    def test_capability_grants_and_store_isolation(self):
        with self.assertRaises(CapabilityError):
            self.open_lot(grants=())
        self.open_lot()
        read = dict(sku="milk", lot="lot-1", grants=("fresh.read",))
        self.assertIsNone(self.coordinator.get(store_id="store-b", **read))
        with self.assertRaises(CapabilityError):
            self.coordinator.get(store_id="store-a", sku="milk", lot="lot-1")
        with self.assertRaises(Conflict):
            self.open_lot(price_cents=9999)
        with self.assertRaises(CapabilityError):
            self.suggest(grants=())

    def test_sqlite_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "fresh.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                coordinator = Coordinator(adapter)
                coordinator.open_lot(**self.scope, location="shelf-1", quantity=10,
                                     price_cents=1450, policy=POLICY, sell_until=at(600),
                                     donate_until=None, donation_eligible=False,
                                     grants=("fresh.open",))
                coordinator.suggest(**self.scope, suggester="clerk", as_of=at(200),
                                    expected_revision=1, grants=("fresh.suggest",))
            finally:
                adapter.close()
            adapter = SQLiteAdapter(path)
            try:
                observed = Coordinator(adapter).get(**self.scope, grants=("fresh.read",))
            finally:
                adapter.close()
            self.assertEqual(observed.status, "markdown_eligible")
            self.assertEqual(observed.data["suggestion"]["markdown_price_cents"], 1305)


if __name__ == "__main__":
    unittest.main()
