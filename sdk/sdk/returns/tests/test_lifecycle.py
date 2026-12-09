"""Exercise the pure receipt-linked return contract without a coordinator."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from sdk.returns import contract, entitlement, lifecycle


MERCH = "merch"
DEPOSIT = "deposit"
WHEN = datetime(2030, 4, 12, 9, 15, tzinfo=timezone(timedelta(hours=-4)))
UTC_WHEN = "2030-04-12T13:15:00+00:00"


def sale():
    # The two lines share a SKU, but refunds reserve units by original line.
    return entitlement.sale_data(
        store_id="store-1", sale_id="sale-1", receipt_id="receipt-1",
        tender_id="original-tender", currency="CAD", captured_minor=2300,
        sold_at=WHEN - timedelta(days=1),
        lines=[
            {"line_id": MERCH, "sku": "drink", "kind": "merchandise",
             "sold_units": 5, "unit_refund_minor": 389, "prior_refunded_units": 1},
            {"line_id": DEPOSIT, "sku": "drink", "kind": "deposit",
             "sold_units": 3, "unit_refund_minor": 70},
        ],
    )


def command(kind, command_id, *, return_id="R1", actor="clerk", at=WHEN, **fields):
    return {"kind": kind, "command_id": command_id, "return_id": return_id,
            "actor": actor, "at": at, **fields}


def apply(data, kind, command_id, **kwargs):
    return lifecycle.apply(data, lifecycle.normalize(command(kind, command_id, **kwargs)))


def request(data, *, return_id="R1", line_id=MERCH, units=4):
    return apply(data, "request", f"{return_id}-request", return_id=return_id,
                 line_id=line_id, requested_units=units)


def inspect(data, *, return_id="R1", accepted=2, restock=1):
    return apply(data, "inspect", f"{return_id}-inspect", return_id=return_id,
                 actor="inspector", accepted_units=accepted, restock_units=restock)


def approve(data, *, return_id="R1"):
    return apply(data, "approve", f"{return_id}-approve", return_id=return_id, actor="manager")


def attempt(data, return_id="R1"):
    return contract.attempt_id(data["store_id"], data["sale_id"], return_id)


def resolve(data, outcome, *, return_id="R1", reference=None):
    return apply(data, "resolve", f"{return_id}-{outcome}", return_id=return_id,
                 actor="reconciler", attempt_id=attempt(data, return_id),
                 outcome=outcome, provider_reference=reference)


class NormalizationTests(unittest.TestCase):
    def test_normalizes_timestamp_and_optional_reference_without_mutating_input(self):
        raw = command("resolve", "observe", attempt_id="rf-1", outcome="unknown")
        before = deepcopy(raw)
        expected = {**raw, "at": UTC_WHEN, "provider_reference": None}
        self.assertEqual(lifecycle.normalize(raw), expected)
        self.assertEqual(lifecycle.normalize({**raw, "provider_reference": None}), expected)
        self.assertEqual(raw, before)

    def test_rejects_missing_or_unknown_fields_for_every_kind(self):
        examples = (
            command("request", "cmd", line_id=MERCH, requested_units=1),
            command("inspect", "cmd", accepted_units=1, restock_units=0),
            command("approve", "cmd"),
            command("resolve", "cmd", attempt_id="rf-1", outcome="unknown"),
            command("cancel", "cmd", reason="withdrawn"),
        )
        for raw in examples:
            for field in raw:
                incomplete = {key: value for key, value in raw.items() if key != field}
                with self.subTest(kind=raw["kind"], missing=field), self.assertRaises(ValueError):
                    lifecycle.normalize(incomplete)
            with self.subTest(kind=raw["kind"], extra=True), self.assertRaises(ValueError):
                lifecycle.normalize({**raw, "extra": "not evidence"})

    def test_approval_cannot_supply_intent_fields(self):
        for field, value in {"amount_minor": 1, "tender_id": "other-tender",
                             "currency": "USD", "attempt_id": "rf-forged"}.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                lifecycle.normalize(command("approve", "cmd", **{field: value}))

    def test_rejects_invalid_common_fields(self):
        raw = command("approve", "cmd")
        for field, value in (("kind", "refund"), ("command_id", "bad/id"),
                             ("return_id", ""), ("actor", "clerk\x00"),
                             ("at", WHEN.replace(tzinfo=None)), ("at", UTC_WHEN)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                lifecycle.normalize({**raw, field: value})

    def test_rejects_invalid_kind_specific_fields(self):
        examples = [
            command("request", "cmd", line_id="bad/line", requested_units=1),
            *(command("request", "cmd", line_id=MERCH, requested_units=units)
              for units in (0, -1, True, 1.5, "1")),
            *(command("inspect", "cmd", accepted_units=accepted, restock_units=restock)
              for accepted, restock in ((-1, 0), (True, 0), (1, -1), (1, False), (1, 2))),
            command("resolve", "cmd", attempt_id="", outcome="unknown"),
            command("resolve", "cmd", attempt_id="rf-1", outcome="pending"),
            command("resolve", "cmd", attempt_id="rf-1", outcome="unknown",
                    provider_reference="bad/ref"),
            command("cancel", "cmd", reason=" "),
        ]
        for raw in examples:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                lifecycle.normalize(raw)

    def test_confirmed_and_declined_require_valid_references(self):
        for outcome in ("confirmed", "declined"):
            raw = command("resolve", "cmd", attempt_id="rf-1", outcome=outcome)
            for invalid in (raw, {**raw, "provider_reference": None},
                            {**raw, "provider_reference": ""}):
                with self.subTest(raw=invalid), self.assertRaises(ValueError):
                    lifecycle.normalize(invalid)


class LifecycleTests(unittest.TestCase):
    def assert_rejected(self, data, raw, error=ValueError):
        normalized = lifecycle.normalize(raw)
        before = deepcopy(data)
        before_command = deepcopy(normalized)
        with self.assertRaises(error):
            lifecycle.apply(data, normalized)
        self.assertEqual(data, before)
        self.assertEqual(normalized, before_command)

    def test_request_records_exact_case_and_command_shape_without_mutation(self):
        data = sale()
        before = deepcopy(data)
        normalized = lifecycle.normalize(command("request", "ask", line_id=MERCH, requested_units=4))
        expected_command = {"kind": "request", "command_id": "ask", "return_id": "R1",
                            "actor": "clerk", "at": UTC_WHEN, "line_id": MERCH,
                            "requested_units": 4}
        updated = lifecycle.apply(data, normalized)
        self.assertIsNot(updated, data)
        self.assertEqual(data, before)
        self.assertEqual(normalized, expected_command)
        self.assertEqual(updated, {
            **before,
            "cases": {"R1": {"line_id": MERCH, "requested_units": 4, "status": "requested",
                             "inspection": None, "intent": None, "resolution": None,
                             "cancellation": None}},
            "commands": {"ask": expected_command},
            "history": ["ask"],
        })
        self.assertEqual(entitlement.remaining_units(updated, MERCH), 0)
        self.assertEqual(entitlement.remaining_units(updated, DEPOSIT), 3)

    def test_request_rejects_unknown_line_and_over_entitlement(self):
        data = sale()
        self.assert_rejected(data, command("request", "ask", line_id="missing", requested_units=1))
        self.assert_rejected(data, command("request", "ask", line_id=MERCH, requested_units=5))
        reserved = request(data, units=3)
        self.assert_rejected(reserved, command("request", "ask-again", return_id="R2",
                                               line_id=MERCH, requested_units=2))
        self.assertEqual(entitlement.remaining_units(request(reserved, return_id="R2", units=1), MERCH), 0)

    def test_partial_inspection_records_restock_evidence_and_releases_unaccepted_units(self):
        data = request(sale())
        before = deepcopy(data)
        inspected = inspect(data)
        self.assertEqual(data, before)
        self.assertEqual(inspected["cases"]["R1"], {
            **before["cases"]["R1"], "status": "inspected",
            "inspection": {"accepted_units": 2, "restock_units": 1,
                           "actor": "inspector", "at": UTC_WHEN},
        })
        self.assertEqual(inspected["sale"], before["sale"])
        self.assertEqual(entitlement.remaining_units(inspected, MERCH), 2)
        self.assertEqual(entitlement.remaining_units(request(inspected, return_id="R2", units=2), MERCH), 0)

    def test_inspection_rejects_over_acceptance_and_deposit_restock(self):
        for line_id, accepted, restock in ((MERCH, 3, 1), (DEPOSIT, 2, 1)):
            with self.subTest(line_id=line_id):
                data = request(sale(), line_id=line_id, units=2)
                self.assert_rejected(data, command("inspect", "check", accepted_units=accepted,
                                                   restock_units=restock))

    def test_approval_separates_actors_and_prices_the_accepted_units_at_sale(self):
        for line_id, restock, expected_minor in ((MERCH, 1, 778), (DEPOSIT, 0, 140)):
            with self.subTest(line_id=line_id):
                inspected = inspect(request(sale(), line_id=line_id, units=3), restock=restock)
                self.assert_rejected(inspected, command("approve", "same-actor", actor="inspector"))
                before = deepcopy(inspected)
                # The requester can approve; it is the inspector who cannot.
                approved = apply(inspected, "approve", "approve", actor="clerk")
                self.assertEqual(inspected, before)
                self.assertEqual(approved["cases"]["R1"], {
                    **before["cases"]["R1"], "status": "approved",
                    "intent": {"attempt_id": attempt(before), "tender_id": "original-tender",
                               "currency": "CAD", "amount_minor": expected_minor,
                               "actor": "clerk", "at": UTC_WHEN},
                })
                self.assertEqual(entitlement.remaining_units(approved, line_id),
                                 entitlement.remaining_units(inspected, line_id))

    def test_unknown_keeps_one_intent_and_records_each_observation(self):
        approved = approve(inspect(request(sale())))
        first = apply(approved, "resolve", "query-1", attempt_id=attempt(approved), outcome="unknown")
        observation = {"attempt_id": attempt(approved), "outcome": "unknown",
                       "provider_reference": "pending-ref", "actor": "reconciler"}
        second = apply(first, "resolve", "query-2", **observation)
        third = apply(second, "resolve", "query-3", **observation)
        for data, cmd_id, ref, actor in ((first, "query-1", None, "clerk"),
                                         (third, "query-3", "pending-ref", "reconciler")):
            with self.subTest(command_id=cmd_id):
                self.assertEqual(data["cases"]["R1"], {
                    **approved["cases"]["R1"], "status": "unknown",
                    "resolution": {"outcome": "unknown", "provider_reference": ref,
                                   "actor": actor, "at": UTC_WHEN},
                })
                self.assertEqual(entitlement.remaining_units(data, MERCH), 2)
                self.assert_rejected(data, command("request", "overbook", return_id="R2",
                                                   line_id=MERCH, requested_units=3))
                self.assert_rejected(data, command("approve", "retry", actor="manager"))
                self.assert_rejected(data, command("cancel", "withdraw", reason="timed out"))
        self.assertEqual(third["history"], approved["history"] + ["query-1", "query-2", "query-3"])
        self.assertIsNone(third["commands"]["query-1"]["provider_reference"])
        for cmd_id in ("query-2", "query-3"):
            self.assertEqual(third["commands"][cmd_id]["provider_reference"], "pending-ref")

    def test_all_resolutions_must_match_the_existing_attempt(self):
        approved = approve(inspect(request(sale())))
        for data in (approved, resolve(approved, "unknown")):
            for outcome in ("unknown", "confirmed", "declined"):
                with self.subTest(status=data["cases"]["R1"]["status"], outcome=outcome):
                    self.assert_rejected(data, command("resolve", "wrong-attempt", outcome=outcome,
                                                       attempt_id=attempt(data, "R2"),
                                                       provider_reference="provider-ref"))

    def test_final_resolution_retains_confirmed_units_and_releases_declined_units(self):
        approved = approve(inspect(request(sale())))
        for data in (approved, resolve(approved, "unknown")):
            for outcome, status, remaining in (("confirmed", "refunded", 2), ("declined", "declined", 4)):
                with self.subTest(source=data["cases"]["R1"]["status"], outcome=outcome):
                    final = resolve(data, outcome, reference="provider-ref")
                    self.assertEqual(final["cases"]["R1"], {
                        **data["cases"]["R1"], "status": status,
                        "resolution": {"outcome": outcome, "provider_reference": "provider-ref",
                                       "actor": "reconciler", "at": UTC_WHEN},
                    })
                    self.assertEqual(entitlement.remaining_units(final, MERCH), remaining)
                    request(final, return_id="R2", units=remaining)

    def test_confirmed_reference_is_unique_across_cases_on_same_sale(self):
        first = resolve(approve(inspect(request(sale()))), "confirmed", reference="shared-ref")
        second = request(first, return_id="R2", line_id=DEPOSIT, units=1)
        second = approve(inspect(second, return_id="R2", accepted=1, restock=0), return_id="R2")
        # A non-confirming observation does not trigger the uniqueness rule.
        second = resolve(second, "unknown", return_id="R2", reference="shared-ref")
        self.assert_rejected(second, command("resolve", "R2-confirmed", return_id="R2",
                                             attempt_id=attempt(second, "R2"), outcome="confirmed",
                                             provider_reference="shared-ref"))
        final = resolve(second, "confirmed", return_id="R2", reference="distinct-ref")
        self.assertEqual([final["cases"][key]["resolution"]["provider_reference"] for key in ("R1", "R2")],
                         ["shared-ref", "distinct-ref"])

    def test_cancellation_releases_capacity_before_approval(self):
        requested = request(sale())
        for data in (requested, inspect(requested)):
            case = data["cases"]["R1"]
            with self.subTest(source=case["status"]):
                cancelled = apply(data, "cancel", "withdraw", reason="customer withdrew")
                self.assertEqual(cancelled["cases"]["R1"], {
                    **case, "status": "cancelled",
                    "cancellation": {"reason": "customer withdrew", "actor": "clerk", "at": UTC_WHEN},
                })
                self.assertEqual(entitlement.remaining_units(cancelled, MERCH), 4)
                request(cancelled, return_id="R2")

    def test_zero_accepted_rejects_and_releases_capacity(self):
        requested = request(sale())
        rejected = inspect(requested, accepted=0, restock=0)
        self.assertEqual(rejected["cases"]["R1"], {
            **requested["cases"]["R1"], "status": "rejected",
            "inspection": {"accepted_units": 0, "restock_units": 0,
                           "actor": "inspector", "at": UTC_WHEN},
        })
        self.assertEqual(entitlement.remaining_units(rejected, MERCH), 4)
        request(rejected, return_id="R2")

    def test_illegal_transitions_do_not_record_commands(self):
        empty = sale()
        requested = request(empty)
        inspected = inspect(requested)
        approved = approve(inspected)
        states = {
            "absent": (empty, {"request"}),
            "requested": (requested, {"inspect", "cancel"}),
            "inspected": (inspected, {"approve", "cancel"}),
            "approved": (approved, {"resolve"}),
            "unknown": (resolve(approved, "unknown"), {"resolve"}),
            "refunded": (resolve(approved, "confirmed", reference="ref-1"), set()),
            "declined": (resolve(approved, "declined", reference="ref-2"), set()),
            "cancelled": (apply(requested, "cancel", "withdraw", reason="withdrawn"), set()),
            "rejected": (inspect(requested, accepted=0, restock=0), set()),
        }
        candidates = {
            "request": command("request", "new", line_id=DEPOSIT, requested_units=1),
            "inspect": command("inspect", "new", accepted_units=1, restock_units=0),
            "approve": command("approve", "new", actor="manager"),
            "resolve": command("resolve", "new", attempt_id=attempt(empty), outcome="confirmed",
                               provider_reference="ref-3"),
            "cancel": command("cancel", "new", reason="withdrawn"),
        }
        for status, (data, allowed) in states.items():
            for kind, raw in candidates.items():
                if kind not in allowed:
                    with self.subTest(status=status, kind=kind):
                        self.assert_rejected(data, raw)

    def test_replay_of_old_command_returns_current_object_and_mismatch_conflicts(self):
        raw = command("request", "ask", line_id=MERCH, requested_units=4)
        normalized = lifecycle.normalize(raw)
        initial = sale()
        self.assertFalse(lifecycle.is_replay(initial, normalized))
        inspected = inspect(lifecycle.apply(initial, normalized))
        before = deepcopy(inspected)
        same_instant = lifecycle.normalize({**raw, "at": WHEN.astimezone(timezone.utc)})
        self.assertTrue(lifecycle.is_replay(inspected, same_instant))
        self.assertIs(lifecycle.apply(inspected, same_instant), inspected)
        self.assertEqual(inspected, before)
        mismatches = [{**raw, **changes} for changes in (
            {"requested_units": 3}, {"line_id": DEPOSIT}, {"return_id": "R2"},
            {"actor": "other-clerk"}, {"at": WHEN + timedelta(minutes=1)},
        )]
        mismatches.append(command("cancel", "ask", reason="withdrawn"))
        for mismatched in mismatches:
            with self.subTest(mismatched=mismatched):
                with self.assertRaises(contract.Conflict):
                    lifecycle.is_replay(inspected, lifecycle.normalize(mismatched))
                self.assert_rejected(inspected, mismatched, contract.Conflict)


if __name__ == "__main__":
    unittest.main()
