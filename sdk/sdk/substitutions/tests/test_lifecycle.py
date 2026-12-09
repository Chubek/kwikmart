"""Tests for the v1 substitution contract helpers and the pure lifecycle machine.

All expectations here come from ``sdk/sdk/substitutions/contract.py`` and the
lifecycle worker's documented semantics; no storage adapter or coordinator
fixture is used.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest

from sdk.substitutions import contract, lifecycle


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)

ORDERED_EVIDENCE = contract.evidence(["MILK"])
CANDIDATE_EVIDENCE = contract.evidence(["SOY"])
SAFE_SAFETY = {
    "proposable": True,
    "reasons": [],
    "differences": {"added": ["soy"], "removed": ["milk"], "changed": [],
                    "unknown": False},
}


def utc(hours=0):
    """A timezone-aware UTC datetime ``hours`` after the fixture epoch."""
    return T0 + timedelta(hours=hours)


def iso_at(hours=0):
    """Canonical UTC ISO text for a normalized command's ``at`` field."""
    return utc(hours).isoformat()


def command(kind, command_id, *, hours=1, actor="clerk", **fields):
    """Build a normalized command dict with ISO UTC ``at``."""
    cmd = {"command_id": command_id, "kind": kind, "at": iso_at(hours), "actor": actor}
    cmd.update(fields)
    return cmd


def candidate(sku="sku-b", units=3, price_cents=200, evidence=None):
    """A proposal candidate whose default evidence is already canonical."""
    if evidence is None:
        evidence = contract.evidence(["SOY"])
    return {"sku": sku, "units": units, "price_cents": price_cents,
            "evidence": evidence}


def propose(command_id="P1", *, sku="sku-b", units=3, price_cents=200,
            evidence=None, safety=SAFE_SAFETY, hours=1, actor="clerk"):
    return command("propose", command_id, hours=hours, actor=actor,
                   candidate=candidate(sku, units, price_cents, evidence),
                   safety=safety)


def record(**overrides):
    """Build a draft request via the lifecycle worker's ``create_data``."""
    kwargs = dict(
        store_id="S1", order_id="O1", line_id="L1",
        ordered_sku="sku-a", ordered_units=5,
        ordered_evidence=contract.evidence(["MILK"]),
        requested_units=3, opt_in=True,
        allowed_skus=["sku-b", "sku-a"],  # deliberately unsorted
        max_price_cents=None, created_at=utc(),
    )
    kwargs.update(overrides)
    return lifecycle.create_data(**kwargs)


def proposed(**overrides):
    """A draft with one successful propose command applied."""
    return lifecycle.apply(record(**overrides), propose("P1"))


def approved(**overrides):
    return lifecycle.apply(proposed(**overrides), command("approve", "A1", hours=2))


def picked(**overrides):
    return lifecycle.apply(approved(**overrides),
                           command("pick", "K1", hours=3, picked_units=3))


def charged(**overrides):
    return lifecycle.apply(picked(**overrides), command(
        "charge", "C1", hours=4, charged_cents=600, reference="REF-1"))


class SubstitutionTestCase(unittest.TestCase):
    def rejected(self):
        """Domain rejections may surface as either documented error class."""
        return self.assertRaises((ValueError, contract.Conflict))


class ContractHelpers(SubstitutionTestCase):
    def test_evidence_sorts_and_deduplicates_codes(self):
        self.assertEqual(
            contract.evidence(contains=["PEANUT", "milk", "Peanut"],
                              may_contain=["SOY", "soy"]),
            {"contains": ["milk", "peanut"], "may_contain": ["soy"],
             "complete": True},
        )

    def test_evidence_rejects_contains_may_contain_overlap(self):
        with self.assertRaises(ValueError):
            contract.evidence(["MILK"], ["milk"])

    def test_evidence_rejects_non_boolean_complete(self):
        for complete in (None, 1, 0, "yes", [], {}):
            with self.subTest(complete=complete), self.assertRaises(ValueError):
                contract.evidence([], [], complete=complete)

    def test_identifier_accepts_plain_value(self):
        self.assertEqual(contract.identifier("S-1", "store ID"), "S-1")

    def test_identifier_rejects_slashes_nul_whitespace_and_non_strings(self):
        for value in ("", " ", " S1", "S1 ", "S/1", "S\0", None, 7, b"S1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.identifier(value, "store ID")

    def test_iso_rejects_naive_or_non_datetime(self):
        for value in (datetime(2030, 1, 1), "2030-01-01T00:00:00+00:00", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.iso(value, "at")

    def test_iso_normalizes_any_offset_to_utc(self):
        when = utc(1).astimezone(timezone(timedelta(hours=-5)))
        self.assertEqual(contract.iso(when, "at"), iso_at(1))

    def test_digest_shape_and_key_order_stability(self):
        self.assertRegex(contract.digest({"a": 1, "b": 2}), r"^su-[0-9a-f]{32}$")
        self.assertEqual(contract.digest({"a": 1, "b": 2}),
                         contract.digest({"b": 2, "a": 1}))

    def test_digest_matches_sha256_prefix_of_canonical_json(self):
        value = {"a": 1, "b": 2}
        expected = "su-" + hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
        ).hexdigest()[:32]
        self.assertEqual(contract.digest(value), expected)

    def test_digest_changes_when_content_changes(self):
        self.assertNotEqual(contract.digest({"a": 1}), contract.digest({"a": 2}))

    def test_request_key_and_store_prefix(self):
        self.assertEqual(contract.request_key("S1", "O1", "L1"), "S1/O1/L1")
        self.assertEqual(contract.store_prefix("S1"), "S1/")


class Creation(SubstitutionTestCase):
    def test_create_data_starts_draft_with_no_evidence(self):
        data = record()
        self.assertEqual(data["status"], "draft")
        self.assertEqual((data["candidate"], data["safety"], data["approval"],
                          data["pick"], data["charge"], data["rejection"],
                          data["unavailable"]),
                         (None, None, None, None, None, None, None))
        self.assertEqual((data["history"], data["commands"]), ([], {}))

    def test_create_data_records_identifiers_and_ordered(self):
        data = record()
        self.assertEqual((data["store_id"], data["order_id"], data["line_id"]),
                         ("S1", "O1", "L1"))
        self.assertEqual(data["ordered"], {
            "sku": "sku-a", "units": 5, "evidence": ORDERED_EVIDENCE,
        })

    def test_create_data_canonicalizes_request(self):
        data = record(avoidance_codes=["peanut", "MILK", "Peanut"])
        self.assertEqual(data["request"], {
            "requested_units": 3, "opt_in": True,
            "avoidance_codes": ["milk", "peanut"],
            "allowed_skus": ["sku-a", "sku-b"],
            "max_price_cents": None,
            "created_at": iso_at(0),
        })

    def test_create_data_sorts_and_deduplicates_allowed_skus(self):
        self.assertEqual(record(allowed_skus=["sku-b", "sku-b", "sku-a"])["request"]["allowed_skus"],
                         ["sku-a", "sku-b"])

    def test_create_data_rejects_empty_allowed_skus(self):
        for allowed in ([], (), None):
            with self.subTest(allowed=allowed), self.assertRaises(ValueError):
                record(allowed_skus=allowed)

    def test_create_data_rejects_invalid_allowed_skus(self):
        for allowed in (["sku/a"], [" sku-a"], ["sku-a", 7], ["sku-a", ""]):
            with self.subTest(allowed=allowed), self.assertRaises(ValueError):
                record(allowed_skus=allowed)

    def test_create_data_rejects_requested_units_out_of_range(self):
        for requested in (0, -1, 6):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                record(requested_units=requested)

    def test_create_data_rejects_non_integer_requested_units(self):
        for requested in (True, 1.5, "3", None):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                record(requested_units=requested)

    def test_create_data_rejects_non_boolean_opt_in(self):
        for opt_in in (1, 0, "yes", None, []):
            with self.subTest(opt_in=opt_in), self.assertRaises(ValueError):
                record(opt_in=opt_in)

    def test_create_data_rejects_invalid_max_price_cents(self):
        for price in (-1, 1.5, "100"):
            with self.subTest(price=price), self.assertRaises(ValueError):
                record(max_price_cents=price)

    def test_create_data_rejects_naive_or_non_datetime_created_at(self):
        for created_at in (datetime(2030, 1, 1), "2030-01-01T00:00:00+00:00", None):
            with self.subTest(created_at=created_at), self.assertRaises(ValueError):
                record(created_at=created_at)


class Replay(SubstitutionTestCase):
    def test_replay_with_same_id_returns_same_object(self):
        data = proposed()
        self.assertIs(lifecycle.apply(data, propose("P1")), data)

    def test_replay_of_older_command_after_later_commands(self):
        data = lifecycle.apply(proposed(), command("approve", "A1", hours=2))
        self.assertIs(lifecycle.apply(data, propose("P1")), data)

    def test_reused_command_id_with_different_kind_raises_conflict(self):
        data = proposed()
        with self.assertRaises(contract.Conflict):
            lifecycle.apply(data, command("approve", "P1", hours=2))

    def test_reused_command_id_with_different_actor_raises_conflict(self):
        data = proposed()
        with self.assertRaises(contract.Conflict):
            lifecycle.apply(data, propose("P1", actor="manager"))


class LegalTransitions(SubstitutionTestCase):
    def test_propose_records_candidate_and_safety(self):
        data = proposed()
        self.assertEqual(data["status"], "proposed")
        self.assertEqual(data["candidate"], {
            "sku": "sku-b", "units": 3, "price_cents": 200,
            "evidence": CANDIDATE_EVIDENCE,
        })
        self.assertEqual(data["safety"], SAFE_SAFETY)

    def test_approve_records_approval(self):
        data = approved()
        self.assertEqual(data["status"], "approved")
        self.assertEqual(data["approval"],
                         {"command_id": "A1", "at": iso_at(2), "actor": "clerk"})

    def test_pick_records_pick(self):
        data = picked()
        self.assertEqual(data["status"], "picked")
        self.assertEqual(data["pick"],
                         {"command_id": "K1", "at": iso_at(3), "actor": "clerk",
                          "picked_units": 3})

    def test_charge_records_charge_and_is_terminal(self):
        data = charged()
        self.assertEqual(data["status"], "charged")
        self.assertEqual(data["charge"],
                         {"command_id": "C1", "at": iso_at(4), "actor": "clerk",
                          "charged_cents": 600, "reference": "REF-1"})

    def test_full_path_records_history_and_commands(self):
        data = charged()
        self.assertEqual(data["history"], [
            {"command_id": "P1", "kind": "propose", "at": iso_at(1), "actor": "clerk"},
            {"command_id": "A1", "kind": "approve", "at": iso_at(2), "actor": "clerk"},
            {"command_id": "K1", "kind": "pick", "at": iso_at(3), "actor": "clerk"},
            {"command_id": "C1", "kind": "charge", "at": iso_at(4), "actor": "clerk"},
        ])
        self.assertEqual(data["commands"]["P1"], propose("P1"))
        self.assertEqual(data["commands"]["A1"], command("approve", "A1", hours=2))
        self.assertEqual(data["commands"]["K1"],
                         command("pick", "K1", hours=3, picked_units=3))

    def test_reject_from_proposed_records_reason(self):
        data = lifecycle.apply(proposed(),
                               command("reject", "R1", hours=2, reason="declined"))
        self.assertEqual(data["status"], "rejected")
        self.assertEqual(data["rejection"],
                         {"command_id": "R1", "at": iso_at(2), "actor": "clerk",
                          "reason": "declined"})

    def test_unavailable_from_draft_records_reason(self):
        data = lifecycle.apply(record(),
                               command("unavailable", "U1", reason="out of stock"))
        self.assertEqual(data["status"], "unavailable")
        self.assertEqual(data["unavailable"],
                         {"command_id": "U1", "at": iso_at(1), "actor": "clerk",
                          "reason": "out of stock"})

    def test_successful_transition_returns_a_new_object(self):
        data = record()
        self.assertIsNot(lifecycle.apply(data, propose("P1")), data)


class IllegalTransitions(SubstitutionTestCase):
    def test_propose_twice_rejected(self):
        with self.rejected():
            lifecycle.apply(proposed(), propose("P2", hours=2))

    def test_approve_before_propose_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), command("approve", "A1"))

    def test_pick_before_approve_rejected(self):
        with self.rejected():
            lifecycle.apply(proposed(), command("pick", "K1", picked_units=3))

    def test_charge_before_pick_rejected(self):
        with self.rejected():
            lifecycle.apply(approved(),
                            command("charge", "C1", charged_cents=600,
                                    reference="REF-1"))

    def test_reject_after_approval_rejected(self):
        with self.rejected():
            lifecycle.apply(approved(),
                            command("reject", "R1", reason="declined"))

    def test_reject_before_propose_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), command("reject", "R1", reason="declined"))

    def test_unavailable_after_propose_rejected(self):
        with self.rejected():
            lifecycle.apply(proposed(),
                            command("unavailable", "U1", reason="out of stock"))

    def test_approve_on_rejected_record_rejected(self):
        data = lifecycle.apply(proposed(),
                               command("reject", "R1", reason="declined"))
        with self.rejected():
            lifecycle.apply(data, command("approve", "A2"))

    def test_any_command_on_a_terminal_state_rejected(self):
        terminals = {
            "charged": charged(),
            "rejected": lifecycle.apply(proposed(),
                                        command("reject", "R1", reason="declined")),
            "unavailable": lifecycle.apply(record(),
                                           command("unavailable", "U1",
                                                   reason="out of stock")),
        }
        for state, data in terminals.items():
            for cmd in (propose("X1"), command("approve", "X1"),
                        command("pick", "X1", picked_units=3),
                        command("charge", "X1", charged_cents=600, reference="R"),
                        command("reject", "X1", reason="nope"),
                        command("unavailable", "X1", reason="nope")):
                with self.subTest(state=state, kind=cmd["kind"]):
                    with self.rejected():
                        lifecycle.apply(data, cmd)


class ProposalValidation(SubstitutionTestCase):
    def test_not_allowed_sku_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), propose("P1", sku="sku-c"))

    def test_identical_sku_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), propose("P1", sku="sku-a"))

    def test_non_proposable_safety_rejected(self):
        unsafe = {"proposable": False,
                  "reasons": ["conflicting_allergen_evidence"],
                  "differences": {"added": ["soy"], "removed": [], "changed": [],
                                  "unknown": False}}
        with self.rejected():
            lifecycle.apply(record(), propose("P1", safety=unsafe))

    def test_opt_out_rejected(self):
        with self.rejected():
            lifecycle.apply(record(opt_in=False), propose("P1"))

    def test_price_above_cap_rejected(self):
        with self.rejected():
            lifecycle.apply(record(max_price_cents=100),
                            propose("P1", price_cents=200))

    def test_price_at_cap_allowed(self):
        self.assertEqual(lifecycle.apply(record(max_price_cents=200),
                                         propose("P1", price_cents=200))["status"],
                         "proposed")

    def test_candidate_units_must_equal_requested_units(self):
        with self.rejected():
            lifecycle.apply(record(), propose("P1", units=2))


class PickAndChargeValidation(SubstitutionTestCase):
    def test_pick_with_wrong_unit_count_rejected(self):
        with self.rejected():
            lifecycle.apply(approved(),
                            command("pick", "K1", picked_units=2))

    def test_charge_with_wrong_amount_rejected(self):
        with self.rejected():
            lifecycle.apply(picked(),
                            command("charge", "C1", charged_cents=599,
                                    reference="REF-1"))

    def test_charge_with_empty_reference_rejected(self):
        for reference in ("", " ", None):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                lifecycle.apply(picked(),
                                command("charge", "C1", charged_cents=600,
                                        reference=reference))

    def test_pick_without_picked_units_is_malformed(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(approved(), command("pick", "K1"))


class Immutability(SubstitutionTestCase):
    def test_apply_does_not_mutate_input_record(self):
        data = record()
        before = copy.deepcopy(data)
        lifecycle.apply(data, propose("P1"))
        self.assertEqual(data, before)

    def test_apply_does_not_mutate_input_command(self):
        cmd = propose("P1")
        before = copy.deepcopy(cmd)
        lifecycle.apply(record(), cmd)
        self.assertEqual(cmd, before)

    def test_rejected_apply_does_not_mutate_input_record(self):
        data = proposed()
        before = copy.deepcopy(data)
        with self.rejected():
            lifecycle.apply(data, propose("P2", hours=2))
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
