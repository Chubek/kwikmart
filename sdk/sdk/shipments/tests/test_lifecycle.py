"""Tests for the v1 shipment contract helpers and the pure lifecycle machine.

All expectations here come from ``sdk/sdk/shipments/contract.py`` and from
running ``sdk.shipments.lifecycle``; no storage or coordinator fixture is used.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest

from sdk.shipments import contract, lifecycle


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)
LINES = [("sku-b", "L2", 3), ("sku-a", "L1", 5)]  # deliberately unsorted


def utc(hours=0):
    """A timezone-aware UTC datetime ``hours`` after the fixture epoch."""
    return T0 + timedelta(hours=hours)


def iso_at(hours=0):
    """Canonical UTC ISO text for a normalized command's ``at`` field."""
    return utc(hours).isoformat()


def command(kind, command_id, *, hours=1, actor="clerk", **fields):
    cmd = {"command_id": command_id, "kind": kind, "at": iso_at(hours), "actor": actor}
    cmd.update(fields)
    return cmd


def receipt(command_id, receipt_id, *, hours=2, accepted=None, damaged=None, lost=None):
    return command(
        "receive", command_id, hours=hours, receipt_id=receipt_id,
        accepted={} if accepted is None else accepted,
        damaged={} if damaged is None else damaged,
        lost={} if lost is None else lost,
    )


def record(**overrides):
    kwargs = dict(shipment_id="S1", source="A", destination="B", lines=LINES,
                  carrier_ref="CR-1", created_at=utc(), sell_by=None)
    kwargs.update(overrides)
    return lifecycle.create_data(**kwargs)


def dispatched(**overrides):
    return lifecycle.apply(record(**overrides), command("dispatch", "D1"))


def full_receipt(data, command_id="R1", *, hours=2):
    """Resolve every manifest line in one receipt (accepted, by default)."""
    accepted = {contract.line_key(row["sku"], row["lot"]): row["units"]
                for row in data["manifest"]["lines"]}
    return lifecycle.apply(data, receipt(command_id, "RC-" + command_id,
                                         hours=hours, accepted=accepted))


class ShipmentTestCase(unittest.TestCase):
    def rejected(self):
        """Evidence rejections may surface as either documented error class."""
        return self.assertRaises((ValueError, contract.Conflict))


class ContractHelpers(ShipmentTestCase):
    def test_normalize_lines_sorts_and_canonicalizes(self):
        self.assertEqual(
            contract.normalize_lines([("sku-b", "L2", 3),
                                      {"sku": "sku-a", "lot": "L2", "units": 1},
                                      ["sku-a", "L1", 2]]),
            [{"sku": "sku-a", "lot": "L1", "units": 2},
             {"sku": "sku-a", "lot": "L2", "units": 1},
             {"sku": "sku-b", "lot": "L2", "units": 3}],
        )

    def test_normalize_lines_rejects_duplicate_sku_lot(self):
        with self.assertRaises(ValueError):
            contract.normalize_lines([("sku-a", "L1", 2),
                                      {"sku": "sku-a", "lot": "L1", "units": 3}])

    def test_normalize_lines_rejects_empty_lines(self):
        for lines in (None, [], (), {}):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                contract.normalize_lines(lines)

    def test_normalize_lines_rejects_invalid_lines(self):
        bad = [["sku-a"], [("sku-a", "L1")], [("sku-a", "L1", 1, 2)],
               [("sku-a", "L1", 0)], [("sku-a", "L1", -1)],
               [("sku-a", "L1", True)], [("sku-a", "L1", 1.5)],
               [("sku-a", "L1", "5")], [{"sku": "sku-a", "lot": "L1"}],
               [("sku/a", "L1", 1)], [(" sku-a", "L1", 1)]]
        for lines in bad:
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                contract.normalize_lines(lines)

    def test_manifest_digest_is_stable_under_line_order(self):
        a = contract.manifest(shipment_id="S1", source="A", destination="B",
                              lines=LINES, carrier_ref="CR-1", created_at=utc())
        b = contract.manifest(shipment_id="S1", source="A", destination="B",
                              lines=list(reversed(LINES)), carrier_ref="CR-1",
                              created_at=utc())
        self.assertEqual(a["digest"], b["digest"])

    def test_manifest_digest_is_canonical_sha256_prefix(self):
        content = contract.manifest(shipment_id="S1", source="A", destination="B",
                                    lines=LINES, carrier_ref="CR-1", created_at=utc())
        payload = {k: v for k, v in content.items() if k != "digest"}
        expected = "sh-" + hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
        ).hexdigest()[:32]
        self.assertEqual(content["digest"], expected)

    def test_digest_has_stable_shape_and_ignores_key_order(self):
        self.assertRegex(contract.digest({"a": 1, "b": 2}), r"^sh-[0-9a-f]{32}$")
        self.assertEqual(contract.digest({"a": 1, "b": 2}),
                         contract.digest({"b": 2, "a": 1}))

    def test_digest_changes_when_content_changes(self):
        self.assertNotEqual(contract.digest({"a": 1}), contract.digest({"a": 2}))

    def test_identifier_accepts_plain_value(self):
        self.assertEqual(contract.identifier("S-1", "shipment ID"), "S-1")

    def test_identifier_rejects_slashes_nul_whitespace_and_non_strings(self):
        for value in ("", " ", " S1", "S1 ", "S/1", "S\0", None, 7, b"S1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.identifier(value, "shipment ID")

    def test_line_key_rejects_slashed_components(self):
        for sku, lot in (("sku/a", "L1"), ("sku-a", "L/1"), ("", "L1")):
            with self.subTest(sku=sku, lot=lot), self.assertRaises(ValueError):
                contract.line_key(sku, lot)

    def test_line_key_format(self):
        self.assertEqual(contract.line_key("sku-a", "L1"), "sku-a/L1")

    def test_iso_rejects_naive_or_non_datetime(self):
        for value in (datetime(2030, 1, 1), "2030-01-01T00:00:00+00:00", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.iso(value, "at")

    def test_iso_preserves_the_instant(self):
        when = utc(1).astimezone(timezone(timedelta(hours=-5)))
        self.assertEqual(datetime.fromisoformat(contract.iso(when, "at")), utc(1))

    def test_manifest_rejects_naive_timestamps(self):
        for field, value in (("created_at", datetime(2030, 1, 1)),
                             ("sell_by", datetime(2030, 1, 2))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                kwargs = dict(shipment_id="S1", source="A", destination="B",
                              lines=LINES, carrier_ref="CR-1", created_at=utc())
                kwargs[field] = value
                contract.manifest(**kwargs)

    def test_manifest_rejects_empty_lines(self):
        with self.assertRaises(ValueError):
            contract.manifest(shipment_id="S1", source="A", destination="B",
                              lines=[], carrier_ref="CR-1", created_at=utc())

    def test_manifest_rejects_same_source_and_destination(self):
        with self.assertRaises(ValueError):
            contract.manifest(shipment_id="S1", source="A", destination="A",
                              lines=LINES, carrier_ref="CR-1", created_at=utc())

    def test_manifest_rejects_invalid_identifiers(self):
        for field, value in (("shipment_id", "S/1"), ("source", ""),
                             ("carrier_ref", " CR-1 ")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                kwargs = dict(shipment_id="S1", source="A", destination="B",
                              lines=LINES, carrier_ref="CR-1", created_at=utc())
                kwargs[field] = value
                contract.manifest(**kwargs)

    def test_shipment_key(self):
        self.assertEqual(contract.shipment_key("S1", "A"), "A/S1")

    def test_store_prefix(self):
        self.assertEqual(contract.store_prefix("A"), "A/")

    def test_require_checks_capability_grants(self):
        with self.assertRaises(contract.CapabilityError):
            contract.require(("shipments.read",), "shipments.dispatch")
        with self.assertRaises(contract.CapabilityError):
            contract.require("shipments.read", "shipments.read")
        self.assertIsNone(contract.require(("shipments.read",), "shipments.read"))


class Creation(ShipmentTestCase):
    def test_create_data_starts_reserved(self):
        data = record()
        self.assertEqual((data["status"], data["held"], data["hold_ref"]),
                         ("reserved", False, None))

    def test_create_data_has_no_evidence(self):
        data = record()
        self.assertEqual((data["dispatch"], data["receipts"],
                          data["cancellation"], data["history"], data["commands"]),
                         (None, [], None, [], {}))

    def test_create_data_manifest_lines_are_sorted(self):
        self.assertEqual(record()["manifest"]["lines"],
                         [{"sku": "sku-a", "lot": "L1", "units": 5},
                          {"sku": "sku-b", "lot": "L2", "units": 3}])

    def test_create_data_manifest_digest_shape(self):
        self.assertRegex(record()["manifest"]["digest"], r"^sh-[0-9a-f]{32}$")

    def test_create_data_rejects_empty_or_duplicate_lines(self):
        for lines in ([], [("sku-a", "L1", 1), ("sku-a", "L1", 2)]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                record(lines=lines)

    def test_create_data_rejects_naive_created_at(self):
        with self.assertRaises(ValueError):
            record(created_at=datetime(2030, 1, 1))


class Replay(ShipmentTestCase):
    def test_replay_with_same_id_returns_same_object(self):
        data = dispatched()
        self.assertIs(lifecycle.apply(data, command("dispatch", "D1")), data)

    def test_replay_of_older_command_after_later_commands(self):
        data = lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                     accepted={"sku-a/L1": 5}))
        self.assertIs(lifecycle.apply(data, command("dispatch", "D1")), data)

    def test_reused_command_id_with_different_content_raises_conflict(self):
        data = dispatched()
        with self.assertRaises(contract.Conflict):
            lifecycle.apply(data, command("cancel", "D1", reason="overstock"))

    def test_reused_command_id_with_different_actor_raises_conflict(self):
        data = dispatched()
        with self.assertRaises(contract.Conflict):
            lifecycle.apply(data, command("dispatch", "D1", actor="manager"))


class LegalTransitions(ShipmentTestCase):
    def test_dispatch_records_evidence(self):
        data = lifecycle.apply(record(), command("dispatch", "D1"))
        self.assertEqual(data["dispatch"],
                         {"command_id": "D1", "at": iso_at(1), "actor": "clerk"})

    def test_dispatch_enters_in_transit(self):
        self.assertEqual(dispatched()["status"], "in_transit")

    def test_dispatch_records_history_and_command(self):
        data = dispatched()
        self.assertEqual(data["history"],
                         [{"command_id": "D1", "kind": "dispatch",
                           "at": iso_at(1), "actor": "clerk"}])

    def test_dispatch_stores_normalized_command(self):
        self.assertEqual(dispatched()["commands"]["D1"], command("dispatch", "D1"))

    def test_hold_sets_reference(self):
        data = lifecycle.apply(record(), command("hold", "H1", hold_ref="HOLD-7"))
        self.assertEqual((data["held"], data["hold_ref"]), (True, "HOLD-7"))

    def test_release_clears_hold(self):
        data = lifecycle.apply(record(), command("hold", "H1", hold_ref="HOLD-7"))
        out = lifecycle.apply(data, command("release", "REL1", hours=2,
                                            hold_ref="HOLD-7"))
        self.assertEqual((out["held"], out["hold_ref"]), (False, None))

    def test_partial_receipt_enters_receiving(self):
        out = lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                    accepted={"sku-a/L1": 5}))
        self.assertEqual(out["status"], "receiving")

    def test_partial_receipt_records_resolutions(self):
        out = lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                    accepted={"sku-a/L1": 5}))
        self.assertEqual(out["receipts"],
                         [{"command_id": "R1", "receipt_id": "RC1",
                           "at": iso_at(2), "actor": "clerk",
                           "accepted": {"sku-a/L1": 5},
                           "damaged": {}, "lost": {}}])

    def test_full_resolution_closes_shipment(self):
        self.assertEqual(full_receipt(dispatched())["status"], "closed")

    def test_hold_release_dispatch_receive_closes(self):
        held = lifecycle.apply(record(lines=[("sku-a", "L1", 2)]),
                               command("hold", "H1", hold_ref="HOLD-7"))
        free = lifecycle.apply(held, command("release", "REL1", hours=2,
                                             hold_ref="HOLD-7"))
        moving = lifecycle.apply(free, command("dispatch", "D1", hours=3))
        out = lifecycle.apply(moving, receipt("R1", "RC1", hours=4,
                                              accepted={"sku-a/L1": 2}))
        self.assertEqual(out["status"], "closed")

    def test_cancel_reserved_records_cancellation(self):
        out = lifecycle.apply(record(), command("cancel", "C1", reason="overstock"))
        self.assertEqual(out["cancellation"],
                         {"command_id": "C1", "at": iso_at(1), "actor": "clerk",
                          "reason": "overstock"})

    def test_cancel_enters_cancelled(self):
        out = lifecycle.apply(record(), command("cancel", "C1", reason="overstock"))
        self.assertEqual(out["status"], "cancelled")

    def test_successful_transition_returns_a_new_object(self):
        data = record()
        self.assertIsNot(lifecycle.apply(data, command("dispatch", "D1")), data)

    def test_dispatch_and_arrival_at_sell_by_are_allowed(self):
        data = lifecycle.apply(record(lines=[("sku-a", "L1", 2)], sell_by=utc(3)),
                               command("dispatch", "D1", hours=3))
        out = lifecycle.apply(data, receipt("R1", "RC1", hours=3,
                                            accepted={"sku-a/L1": 2}))
        self.assertEqual(out["status"], "closed")

    def test_sell_by_compares_instants_not_offset_text(self):
        data = record(lines=[("sku-a", "L1", 2)], sell_by=utc(2))
        # 15:00 at UTC+14 is 01:00Z, i.e. before the 02:00Z deadline.
        out = lifecycle.apply(data, command("dispatch", "D1",
                                            **{"at": "2030-01-01T15:00:00+14:00"}))
        self.assertEqual(out["status"], "in_transit")


class IllegalTransitions(ShipmentTestCase):
    def test_dispatch_twice_rejected(self):
        with self.rejected():
            lifecycle.apply(dispatched(), command("dispatch", "D2", hours=2))

    def test_receive_before_dispatch_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), receipt("R1", "RC1",
                                             accepted={"sku-a/L1": 1}))

    def test_receive_after_closed_rejected(self):
        data = full_receipt(dispatched(lines=[("sku-a", "L1", 2)]))
        with self.rejected():
            lifecycle.apply(data, receipt("R2", "RC2", hours=3,
                                         accepted={"sku-a/L1": 1}))

    def test_cancel_after_dispatch_rejected(self):
        with self.rejected():
            lifecycle.apply(dispatched(), command("cancel", "C1", hours=2,
                                                  reason="overstock"))

    def test_hold_then_dispatch_denied(self):
        data = lifecycle.apply(record(), command("hold", "H1", hold_ref="HOLD-7"))
        with self.rejected():
            lifecycle.apply(data, command("dispatch", "D1", hours=2))

    def test_release_with_wrong_hold_reference_rejected(self):
        data = lifecycle.apply(record(), command("hold", "H1", hold_ref="HOLD-7"))
        with self.rejected():
            lifecycle.apply(data, command("release", "REL1", hours=2,
                                          hold_ref="HOLD-8"))

    def test_release_without_hold_rejected(self):
        with self.rejected():
            lifecycle.apply(record(), command("release", "REL1", hold_ref="HOLD-7"))

    def test_hold_twice_rejected(self):
        data = lifecycle.apply(record(), command("hold", "H1", hold_ref="HOLD-7"))
        with self.rejected():
            lifecycle.apply(data, command("hold", "H2", hours=2,
                                          hold_ref="HOLD-8"))

    def test_receipt_on_held_pallet_rejected(self):
        data = lifecycle.apply(dispatched(), command("hold", "H1", hours=2,
                                                     hold_ref="HOLD-8"))
        with self.rejected():
            lifecycle.apply(data, receipt("R1", "RC1", hours=3,
                                          accepted={"sku-a/L1": 5}))

    def test_cancel_after_closed_rejected(self):
        data = full_receipt(dispatched(lines=[("sku-a", "L1", 2)]))
        with self.rejected():
            lifecycle.apply(data, command("cancel", "C1", hours=3, reason="no"))


class ResolutionValidation(ShipmentTestCase):
    def test_over_resolution_of_a_line_rejected(self):
        with self.rejected():
            lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                 accepted={"sku-a/L1": 6}))

    def test_over_resolution_accepted_damaged_and_lost_rejected(self):
        with self.rejected():
            lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                 accepted={"sku-a/L1": 3},
                                                 damaged={"sku-a/L1": 2},
                                                 lost={"sku-a/L1": 1}))

    def test_over_resolution_of_remaining_units_rejected(self):
        data = lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                     accepted={"sku-a/L1": 4}))
        with self.rejected():
            lifecycle.apply(data, receipt("R2", "RC2", hours=3,
                                         accepted={"sku-a/L1": 2}))

    def test_unknown_line_key_rejected(self):
        for field in ("accepted", "damaged", "lost"):
            with self.subTest(field=field), self.rejected():
                lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                     **{field: {"nope/L9": 1}}))

    def test_invalid_line_key_rejected(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                 accepted={"sku-a": 1}))

    def test_non_integer_resolution_rejected(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(dispatched(), receipt("R1", "RC1",
                                                 accepted={"sku-a/L1": True}))


class TimestampValidation(ShipmentTestCase):
    def test_dispatch_before_manifest_creation_rejected(self):
        with self.rejected():
            lifecycle.apply(record(created_at=utc(2)),
                            command("dispatch", "D1", hours=1))

    def test_receipt_before_dispatch_rejected(self):
        data = lifecycle.apply(record(), command("dispatch", "D1", hours=2))
        with self.rejected():
            lifecycle.apply(data, receipt("R1", "RC1", hours=1,
                                          accepted={"sku-a/L1": 5}))

    def test_dispatch_after_sell_by_rejected(self):
        with self.rejected():
            lifecycle.apply(record(sell_by=utc(3)),
                            command("dispatch", "D1", hours=4))

    def test_arrival_after_sell_by_rejected(self):
        data = lifecycle.apply(record(sell_by=utc(3)),
                               command("dispatch", "D1", hours=2))
        with self.rejected():
            lifecycle.apply(data, receipt("R1", "RC1", hours=4,
                                          accepted={"sku-a/L1": 5}))

    def test_arrival_after_sell_by_in_non_utc_offset_rejected(self):
        data = lifecycle.apply(record(sell_by=utc(2)),
                               command("dispatch", "D1", hours=1))
        # 16:30 at UTC+14 is 02:30Z, i.e. after the 02:00Z deadline.
        with self.rejected():
            lifecycle.apply(data, command("receive", "R1", receipt_id="RC1",
                                          at="2030-01-01T16:30:00+14:00",
                                          accepted={"sku-a/L1": 5},
                                          damaged={}, lost={}))

    def test_command_without_utc_offset_rejected(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(record(), command("dispatch", "D1",
                                              **{"at": "2030-01-01T01:00:00"}))

    def test_command_with_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(record(), command("jump", "J1"))

    def test_command_missing_normalized_fields_rejected(self):
        for field in ("command_id", "kind", "at", "actor"):
            cmd = command("dispatch", "D1")
            del cmd[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                lifecycle.apply(record(), cmd)

    def test_command_with_slashed_id_rejected(self):
        with self.assertRaises(ValueError):
            lifecycle.apply(record(), command("dispatch", "D/1"))


class Immutability(ShipmentTestCase):
    def test_apply_does_not_mutate_input_record(self):
        data = record()
        before = copy.deepcopy(data)
        lifecycle.apply(data, command("dispatch", "D1"))
        self.assertEqual(data, before)

    def test_apply_does_not_mutate_input_command(self):
        cmd = receipt("R1", "RC1", accepted={"sku-a/L1": 5})
        before = copy.deepcopy(cmd)
        lifecycle.apply(dispatched(), cmd)
        self.assertEqual(cmd, before)

    def test_rejected_apply_does_not_mutate_input_record(self):
        data = dispatched()
        before = copy.deepcopy(data)
        with self.rejected():
            lifecycle.apply(data, command("dispatch", "D2"))
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
