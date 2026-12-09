from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import unittest

from supply import (
    AllergenEvidence, LotAt, TraceEdge, draft_deposit_refund,
    plan_markdown_donation, plan_transfer, production_yield, receive,
    reconcile_shrink, review_pickup, review_substitution, screen_cold_chain,
    trace_recall,
)


class SupplyCases(unittest.TestCase):
    def test_documented_import_roots(self):
        repo_root = Path(__file__).resolve().parents[4]
        for import_root, module in (("sdk", "sdk.supply"),
                                    ("sdk/sdk", "supply")):
            with self.subTest(import_root=import_root):
                env = os.environ.copy()
                env["PYTHONPATH"] = str(repo_root / import_root)
                result = subprocess.run(
                    [sys.executable, "-B", "-c",
                     f"from {module} import receive; assert receive(1, 1, 1).accepted_units == 1"],
                    cwd=repo_root, env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_receiving_reference_fixture(self):
        r = receive(12, 10, 6, case_cost_cents=1450)
        self.assertEqual((r.accepted_units, r.short_cases, r.claim_cents, r.status),
                         (60, 2, 2900, "draft"))

    def test_receiving_rejections_and_overages(self):
        r = receive(10, 8, 6, rejected_cases=3, case_cost_cents=2000)
        self.assertEqual((r.short_cases, r.overage_cases, r.rejected_cases, r.claim_cents),
                         (0, 1, 3, 4000))
        with self.assertRaises(ValueError):
            receive(10, 8, 0)
        with self.assertRaises(ValueError):
            receive(True, 8, 5)

    def test_shrink(self):
        r = reconcile_shrink(100, 91, {"damaged": 4, "expired": 2}, unit_cost_cents=150)
        self.assertEqual((r.missing_units, r.unexplained_missing_units, r.unexplained_missing_cents),
                         (9, 3, 450))
        self.assertEqual(reconcile_shrink(4, 5, {}).gain_units, 1)
        with self.assertRaises(ValueError):
            reconcile_shrink(4, 3, {"damaged": 2})

    def test_transfer(self):
        self.assertEqual(plan_transfer("a", "b", "sku1", "lot1", 6, 8).stock_after_if_posted, 2)
        with self.assertRaises(ValueError):
            plan_transfer("a", "b", "sku1", "lot1", 12, 8)
        with self.assertRaises(ValueError):
            plan_transfer("a", "a", "sku1", "lot1", 6, 8)

    def test_lot_recall_across_locations_and_transform(self):
        a = LotAt("flour", "lot-2", "warehouse")
        b = LotAt("flour", "lot-2", "bakery")
        out = LotAt("buns", "batch-3", "bakery")
        unrelated = LotAt("flour", "lot-1", "warehouse")
        r = trace_recall([a], [TraceEdge(a, b, "ref-1"),
                              TraceEdge(b, out, "ref-2", "production"),
                              TraceEdge(b, a, "ref-3")])
        self.assertEqual(set(r.downstream), {b, out})
        self.assertNotIn(unrelated, r.downstream)
        self.assertEqual(r.event_references, ("ref-1", "ref-2", "ref-3"))
        with self.assertRaises(ValueError):
            TraceEdge(a, out, "ref-4")

    def test_cold_chain(self):
        start = datetime(2030, 1, 1, tzinfo=timezone.utc)
        bound = dict(min_tenths_c=20, max_tenths_c=40, max_gap_seconds=60,
                     start=start, end=start + timedelta(seconds=120))
        reading_at_90 = start + timedelta(seconds=90)
        r = screen_cold_chain([(start, 30), (reading_at_90, 48)], **bound)
        self.assertEqual(r.gaps, ((start, reading_at_90),))
        self.assertEqual(r.outside_limit, ((reading_at_90, 48),))
        self.assertEqual(r.disposition, "hold_for_review")
        self.assertEqual(screen_cold_chain([], **bound).disposition, "hold_for_review")
        self.assertEqual(
            screen_cold_chain([(start + timedelta(seconds=60), 29)], **bound).disposition,
            "within_configured_limits",
        )
        with self.assertRaises(ValueError):
            screen_cold_chain([(start.replace(tzinfo=None), 40)], **bound)

    def test_markdown_and_donation(self):
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        options = dict(regular_price_cents=399, as_of=now,
                       sell_until=now + timedelta(seconds=90),
                       markdown_tiers=[(120, 2500), (600, 1000)],
                       donate_until=now + timedelta(seconds=120))
        self.assertEqual(plan_markdown_donation(**options).markdown_price_cents, 299)
        self.assertFalse(plan_markdown_donation(**options).donation_recommended_for_review)
        self.assertTrue(plan_markdown_donation(**options, donation_eligible=True)
                        .donation_recommended_for_review)
        self.assertIsNone(plan_markdown_donation(**options, held=True).markdown_price_cents)
        options["sell_until"] = now
        self.assertIsNone(plan_markdown_donation(**options).markdown_price_cents)

    def test_production_yield(self):
        y = production_yield("b-1", {"l-flour": 700, "l-other": 300}, 875, 100)
        self.assertEqual((y.variance_grams, y.yield_basis_points), (25, 8750))
        with self.assertRaises(ValueError):
            production_yield("b-1", {"l-flour": 700}, 1100)

    def test_substitute_needs_affirmative_complete_data(self):
        safe = AllergenEvidence(frozenset(), frozenset({"soy"}), True)
        args = dict(ordered_sku="a", candidate_sku="b", allowed_skus=["b"],
                    available_units=1, requested_units=1,
                    avoidance_codes=frozenset({"milk"}), evidence=safe,
                    customer_opt_in=True)
        self.assertTrue(review_substitution(**args).can_propose)
        for override in [
            {"avoidance_codes": None}, {"evidence": None}, {"customer_opt_in": False},
            {"available_units": 0}, {"allowed_skus": []},
            {"evidence": AllergenEvidence(frozenset(), frozenset({"milk"}), True)},
            {"evidence": AllergenEvidence(frozenset({"MILK"}), frozenset(), True)},
            {"evidence": AllergenEvidence(frozenset(), frozenset(), False)},
        ]:
            self.assertFalse(review_substitution(**(args | override)).can_propose)

    def test_pickup_no_release_on_partial_unknown_or_unverified(self):
        order = {"line1": 2, "line2": 1}
        self.assertFalse(review_pickup(order, order).can_offer_handoff)
        report = review_pickup(order, {"line1": 1, "wrong": 2}, identity_verified=True)
        self.assertEqual(report.missing_by_line, (("line1", 1), ("line2", 1)))
        self.assertEqual(report.unexpected_by_line, (("wrong", 2),))
        self.assertFalse(report.can_offer_handoff)
        self.assertTrue(review_pickup(order, order, identity_verified=True).can_offer_handoff)
        with self.assertRaises(ValueError):
            review_pickup({}, {}, identity_verified=True)

    def test_deposit_receipt_rate_and_remaining_units(self):
        args = dict(originally_charged_units=4, previously_refunded_units=1,
                    original_deposit_cents=20)
        r = draft_deposit_refund("r7", "crate", inspected_acceptable_units=2, **args)
        self.assertEqual((r.refund_cents, r.remaining_eligible_units, r.status), (40, 1, "draft"))
        with self.assertRaises(ValueError):
            draft_deposit_refund("r7", "crate", inspected_acceptable_units=4, **args)


if __name__ == "__main__":
    unittest.main()
