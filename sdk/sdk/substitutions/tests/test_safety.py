"""Tests for the pure substitution allergen gate and advisory suggestion.

These tests exercise ``sdk.substitutions.safety.compare`` and
``sdk.substitutions.suggest.suggest`` against the integrator-owned contract in
``contract.py``.  Neither function writes storage, money, receipts or stock:
``compare`` is a deterministic evidence gate and ``suggest`` returns advisory
evidence for a host decision.

Every allergen-evidence value below is hand-built to match the documented
shape::

    {"contains": [str], "may_contain": [str], "complete": bool}

The codes come from one caller-controlled vocabulary; ``compare`` and
``suggest`` canonicalize them but never infer them from product names or free
text.  Neither function accepts a timestamp, so no timezone-aware datetimes
appear in this module.
"""
from __future__ import annotations

import unittest

from sdk.substitutions import safety, suggest


def evidence(contains=(), may_contain=(), complete=True):
    """Return a fresh hand-written allergen-evidence dict."""
    return {
        "contains": list(contains),
        "may_contain": list(may_contain),
        "complete": complete,
    }


def candidate(sku, available_units, price_cents):
    """Return a fresh candidate dict in the shape ``suggest`` consumes."""
    return {
        "sku": sku,
        "available_units": available_units,
        "price_cents": price_cents,
    }


class SafetyCompareTests(unittest.TestCase):
    """``safety.compare``: fail-closed allergen evidence gate."""

    def test_complete_evidence_without_conflict_is_proposable(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"], ["milk"]),
            candidate_evidence=evidence(["egg"], ["milk"]),
            avoidance_codes=["peanut"],
        )
        self.assertTrue(result["proposable"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(
            result["differences"],
            {"added": [], "removed": [], "changed": [], "unknown": False},
        )

    def test_empty_complete_evidence_is_proposable(self):
        result = safety.compare(
            ordered_evidence=evidence(),
            candidate_evidence=evidence(),
            avoidance_codes=(),
        )
        self.assertTrue(result["proposable"])
        self.assertEqual(result["differences"]["unknown"], False)

    def test_incomplete_ordered_evidence_fails_closed(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"], complete=False),
            candidate_evidence=evidence(["egg"]),
            avoidance_codes=(),
        )
        self.assertFalse(result["proposable"])
        self.assertIn("incomplete_allergen_evidence", result["reasons"])
        self.assertTrue(result["differences"]["unknown"])

    def test_incomplete_candidate_evidence_fails_closed(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"]),
            candidate_evidence=evidence(["egg"], complete=False),
            avoidance_codes=(),
        )
        self.assertFalse(result["proposable"])
        self.assertIn("incomplete_allergen_evidence", result["reasons"])
        self.assertTrue(result["differences"]["unknown"])

    def test_avoidance_in_candidate_contains_conflicts(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"]),
            candidate_evidence=evidence(["peanut"]),
            avoidance_codes=["peanut"],
        )
        self.assertFalse(result["proposable"])
        self.assertEqual(result["reasons"], ["conflicting_allergen_evidence"])
        self.assertFalse(result["differences"]["unknown"])

    def test_avoidance_in_candidate_may_contain_conflicts(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"]),
            candidate_evidence=evidence([], ["peanut"]),
            avoidance_codes=["peanut"],
        )
        self.assertFalse(result["proposable"])
        self.assertEqual(result["reasons"], ["conflicting_allergen_evidence"])

    def test_avoidance_is_casefolded(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"]),
            candidate_evidence=evidence(["peanut"]),
            avoidance_codes=["Peanut"],
        )
        self.assertFalse(result["proposable"])
        self.assertIn("conflicting_allergen_evidence", result["reasons"])

    def test_ordered_side_avoidance_does_not_conflict(self):
        # The customer ordered the avoided code; only the candidate must not
        # newly introduce it.
        result = safety.compare(
            ordered_evidence=evidence(["peanut"]),
            candidate_evidence=evidence(["egg"]),
            avoidance_codes=["peanut"],
        )
        self.assertTrue(result["proposable"])
        self.assertEqual(result["reasons"], [])

    def test_added_removed_changed_and_unknown(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg", "milk"], ["soy"]),
            candidate_evidence=evidence(["wheat", "almond"], ["milk"]),
            avoidance_codes=(),
        )
        self.assertTrue(result["proposable"])
        self.assertEqual(
            result["differences"],
            {
                "added": ["almond", "wheat"],
                "removed": ["egg", "soy"],
                "changed": ["milk"],
                "unknown": False,
            },
        )

    def test_severity_move_is_reported_as_changed(self):
        result = safety.compare(
            ordered_evidence=evidence(["egg"]),
            candidate_evidence=evidence([], ["egg"]),
            avoidance_codes=(),
        )
        self.assertTrue(result["proposable"])
        self.assertEqual(result["differences"]["changed"], ["egg"])
        self.assertEqual(result["differences"]["added"], [])
        self.assertEqual(result["differences"]["removed"], [])

    def test_differences_are_sorted_and_deterministic(self):
        result = safety.compare(
            ordered_evidence=evidence(["z", "a"]),
            candidate_evidence=evidence(["m", "b"]),
            avoidance_codes=(),
        )
        self.assertEqual(result["differences"]["added"], ["b", "m"])
        self.assertEqual(result["differences"]["removed"], ["a", "z"])

    def test_input_is_not_mutated(self):
        ordered = evidence(["egg"], ["milk"])
        candidate = evidence(["wheat"], [])
        avoidance_codes = ["Peanut"]
        ordered_before = {
            "contains": list(ordered["contains"]),
            "may_contain": list(ordered["may_contain"]),
        }
        candidate_before = {
            "contains": list(candidate["contains"]),
            "may_contain": list(candidate["may_contain"]),
        }

        safety.compare(
            ordered_evidence=ordered,
            candidate_evidence=candidate,
            avoidance_codes=avoidance_codes,
        )

        self.assertEqual(ordered["contains"], ordered_before["contains"])
        self.assertEqual(ordered["may_contain"], ordered_before["may_contain"])
        self.assertEqual(candidate["contains"], candidate_before["contains"])
        self.assertEqual(candidate["may_contain"], candidate_before["may_contain"])
        self.assertEqual(avoidance_codes, ["Peanut"])

    def test_missing_complete_flag_is_malformed(self):
        with self.assertRaises(ValueError):
            safety.compare(
                ordered_evidence={"contains": ["egg"], "may_contain": []},
                candidate_evidence=evidence(["egg"]),
            )

    def test_avoidance_codes_string_is_rejected(self):
        with self.assertRaises(ValueError):
            safety.compare(
                ordered_evidence=evidence(["egg"]),
                candidate_evidence=evidence(["egg"]),
                avoidance_codes="peanut",
            )


class SuggestTests(unittest.TestCase):
    """``suggest.suggest``: pure, advisory candidate selection."""

    def _suggest(self, **overrides):
        params = {
            "ordered_sku": "ORDERED-1",
            "candidates": [candidate("CAND-1", 5, 150)],
            "allowed_skus": ["CAND-1"],
            "requested_units": 2,
            "avoidance_codes": (),
            "evidence_by_sku": {"CAND-1": evidence(["egg"])},
            "customer_opt_in": True,
            "ordered_evidence": evidence(["egg"]),
            "max_price_cents": None,
        }
        params.update(overrides)
        return suggest.suggest(**params)

    def test_customer_opt_in_false_returns_none(self):
        self.assertIsNone(self._suggest(customer_opt_in=False))

    def test_non_true_opt_in_returns_none(self):
        self.assertIsNone(self._suggest(customer_opt_in=1))

    def test_available_below_requested_units_is_skipped(self):
        result = self._suggest(candidates=[candidate("CAND-1", 1, 150)])
        self.assertIsNone(result)

    def test_price_above_cap_is_skipped(self):
        result = self._suggest(
            candidates=[candidate("CAND-1", 5, 151)],
            max_price_cents=150,
        )
        self.assertIsNone(result)

    def test_price_at_cap_is_allowed(self):
        result = self._suggest(max_price_cents=150)
        self.assertIsNotNone(result)
        self.assertEqual(result["candidate"]["sku"], "CAND-1")

    def test_not_in_allowed_skus_is_skipped(self):
        result = self._suggest(allowed_skus=["OTHER-1"])
        self.assertIsNone(result)

    def test_ordered_sku_is_skipped(self):
        result = self._suggest(
            candidates=[candidate("ORDERED-1", 5, 150)],
            allowed_skus=["ORDERED-1"],
            evidence_by_sku={"ORDERED-1": evidence(["egg"])},
        )
        self.assertIsNone(result)

    def test_conflicting_avoidance_code_removes_candidate(self):
        result = self._suggest(
            avoidance_codes=["peanut"],
            evidence_by_sku={"CAND-1": evidence(["peanut"])},
        )
        self.assertIsNone(result)

    def test_candidate_sku_missing_from_evidence_by_sku_is_skipped(self):
        result = self._suggest(evidence_by_sku={})
        self.assertIsNone(result)

    def test_status_and_proposed_units(self):
        result = self._suggest()
        self.assertEqual(result["status"], "suggestion")
        self.assertEqual(result["proposed_units"], 2)
        self.assertEqual(result["reason"], "exact_allergen_match")
        self.assertTrue(result["safety"]["proposable"])

    def test_candidate_value_is_the_original_dict(self):
        cand = candidate("CAND-1", 5, 150)
        result = self._suggest(candidates=[cand])
        self.assertIs(result["candidate"], cand)

    def test_no_conflicting_declared_allergen_reason(self):
        result = self._suggest(
            evidence_by_sku={"CAND-1": evidence(["soy"])},
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["reason"], "no_conflicting_declared_allergen")
        self.assertEqual(result["safety"]["differences"]["added"], ["soy"])

    def test_ranking_prefers_exact_match_then_lower_price(self):
        cheap_diff = candidate("CHEAP-DIFF", 5, 100)
        expensive_exact = candidate("EXPENSIVE-EXACT", 5, 300)
        cheaper_exact = candidate("CHEAPER-EXACT", 5, 200)
        result = self._suggest(
            candidates=[cheap_diff, expensive_exact, cheaper_exact],
            allowed_skus=["CHEAP-DIFF", "EXPENSIVE-EXACT", "CHEAPER-EXACT"],
            evidence_by_sku={
                "CHEAP-DIFF": evidence(["soy"]),
                "EXPENSIVE-EXACT": evidence(["egg"]),
                "CHEAPER-EXACT": evidence(["egg"]),
            },
        )
        # A lower price must not beat an exact allergen match.
        self.assertEqual(result["candidate"]["sku"], "CHEAPER-EXACT")
        self.assertEqual(result["reason"], "exact_allergen_match")

    def test_ranking_tie_breaks_by_price_then_sku(self):
        b = candidate("B", 5, 100)
        a = candidate("A", 5, 100)
        result = self._suggest(
            candidates=[b, a],
            allowed_skus=["A", "B"],
            evidence_by_sku={"A": evidence(["egg"]), "B": evidence(["egg"])},
        )
        self.assertEqual(result["candidate"]["sku"], "A")

    def test_none_when_no_candidate_is_eligible(self):
        result = self._suggest(
            candidates=[
                candidate("CAND-1", 1, 150),  # below requested units
                candidate("CAND-2", 5, 999),  # above price cap
            ],
            allowed_skus=["CAND-1", "CAND-2"],
            evidence_by_sku={
                "CAND-1": evidence(["egg"]),
                "CAND-2": evidence(["egg"]),
            },
            max_price_cents=500,
        )
        self.assertIsNone(result)

    def test_malformed_candidate_missing_field_raises(self):
        with self.assertRaises(ValueError):
            self._suggest(
                candidates=[{"sku": "CAND-1", "available_units": 5}],
            )

    def test_non_dict_candidate_raises(self):
        with self.assertRaises(ValueError):
            self._suggest(candidates=[["CAND-1", 5, 150]])

    def test_empty_candidates_raise(self):
        with self.assertRaises(ValueError):
            self._suggest(candidates=[])

    def test_empty_allowed_skus_raise(self):
        with self.assertRaises(ValueError):
            self._suggest(allowed_skus=[])

    def test_none_evidence_by_sku_raises(self):
        with self.assertRaises(ValueError):
            self._suggest(evidence_by_sku=None)

    def test_malformed_evidence_by_sku_entry_raises(self):
        with self.assertRaises(ValueError):
            self._suggest(
                evidence_by_sku={
                    "CAND-1": {"contains": "egg", "may_contain": [], "complete": True},
                },
            )

    def test_invalid_requested_units_raise(self):
        with self.assertRaises(ValueError):
            self._suggest(requested_units=0)

    def test_suggest_does_not_mutate_inputs(self):
        cand = candidate("CAND-1", 5, 150)
        allowed = ["CAND-1"]
        evidence_map = {"CAND-1": evidence(["egg"])}
        self._suggest(
            candidates=[cand],
            allowed_skus=allowed,
            evidence_by_sku=evidence_map,
        )
        self.assertEqual(cand, {"sku": "CAND-1", "available_units": 5, "price_cents": 150})
        self.assertEqual(allowed, ["CAND-1"])
        self.assertEqual(evidence_map["CAND-1"], {"contains": ["egg"], "may_contain": [], "complete": True})


if __name__ == "__main__":
    unittest.main()
