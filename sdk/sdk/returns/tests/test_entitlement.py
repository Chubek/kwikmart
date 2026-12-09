"""Receipt-linked entitlement tests, independent of lifecycle and storage."""

from collections import UserDict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from sdk.returns import entitlement
from sdk.returns.contract import attempt_id


SOLD_AT = datetime(2030, 1, 2, 1, 30, tzinfo=timezone(timedelta(hours=2)))
UTC_SOLD_AT = "2030-01-01T23:30:00+00:00"
MERCH = "merch-1"
DEPOSIT = "deposit-1"


def sale_args():
    return {
        "store_id": "store-1",
        "sale_id": "sale-1",
        "receipt_id": "receipt-1",
        "tender_id": "tender-1",
        "currency": "CAD",
        "captured_minor": 8000,
        "sold_at": SOLD_AT,
        "lines": [
            {"line_id": MERCH, "sku": "drink", "kind": "merchandise",
             "sold_units": 20, "unit_refund_minor": 375},
            {"line_id": DEPOSIT, "sku": "drink", "kind": "deposit",
             "sold_units": 6, "unit_refund_minor": 65, "prior_refunded_units": 2},
        ],
    }


def case(return_id, status, line_id, requested, accepted=None):
    """Build case evidence without running the lifecycle or populating history."""
    row = {
        "line_id": line_id,
        "requested_units": requested,
        "status": status,
        "inspection": None if accepted is None else {
            "accepted_units": accepted, "restock_units": 0,
            "actor": "inspector-1", "at": "2030-01-02T10:00:00+00:00",
        },
        "intent": None,
        "resolution": None,
        "cancellation": None,
    }
    if status in {"approved", "unknown", "refunded", "declined"}:
        row["intent"] = {
            "attempt_id": attempt_id("store-1", "sale-1", return_id),
            "tender_id": "tender-1", "currency": "CAD",
            "amount_minor": accepted * (375 if line_id == MERCH else 65),
            "actor": "approver-1", "at": "2030-01-02T10:01:00+00:00",
        }
    if status in {"unknown", "refunded", "declined"}:
        row["resolution"] = {
            "outcome": "confirmed" if status == "refunded" else status,
            "provider_reference": None if status == "unknown" else f"ref-{return_id}",
            "actor": "reconciler-1", "at": "2030-01-02T10:02:00+00:00",
        }
    if status == "cancelled":
        row["cancellation"] = {
            "reason": "withdrawn", "actor": "clerk-1", "at": "2030-01-02T10:01:00+00:00",
        }
    return row


class SaleDataTests(unittest.TestCase):
    def test_canonical_seed(self):
        args = sale_args()
        expected = {
            "store_id": "store-1",
            "sale_id": "sale-1",
            "sale": {
                "receipt_id": "receipt-1", "tender_id": "tender-1",
                "currency": "CAD", "captured_minor": 8000, "sold_at": UTC_SOLD_AT,
                "lines": {
                    MERCH: {"sku": "drink", "kind": "merchandise", "sold_units": 20,
                            "unit_refund_minor": 375, "prior_refunded_units": 0},
                    DEPOSIT: {"sku": "drink", "kind": "deposit", "sold_units": 6,
                              "unit_refund_minor": 65, "prior_refunded_units": 2},
                },
            },
            "cases": {},
            "commands": {},
            "history": [],
        }
        before = deepcopy(args)
        self.assertEqual(entitlement.sale_data(**args), expected)
        self.assertEqual(args, before)

        args["lines"] = tuple(UserDict(line) for line in args["lines"])
        before = deepcopy(args)
        self.assertEqual(entitlement.sale_data(**args), expected)
        self.assertEqual(args, before)

    def test_duplicate_line_ids_rejected_even_for_different_kinds(self):
        args = sale_args()
        args["lines"][1]["line_id"] = MERCH
        with self.assertRaises(ValueError):
            entitlement.sale_data(**args)

    def test_invalid_line_collections_and_fields(self):
        line = sale_args()["lines"][0]
        for malformed in ([], (), line, [None], [dict(line, kind="fee")],
                          [dict(line, current_price_minor=500)],
                          [{k: v for k, v in line.items() if k != "line_id"}]):
            with self.subTest(lines=malformed), self.assertRaises(ValueError):
                entitlement.sale_data(**dict(sale_args(), lines=malformed))

    def test_invalid_line_amounts_and_unit_counts(self):
        for field in ("sold_units", "unit_refund_minor", "prior_refunded_units"):
            bad_values = (-1, True, 1.0, "1", None)
            if field == "prior_refunded_units":
                bad_values += (21,)
            else:
                bad_values += (0,)
            for value in bad_values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    args = sale_args()
                    args["lines"][0][field] = value
                    entitlement.sale_data(**args)

    def test_invalid_capture_amounts(self):
        args = sale_args()
        # A one-minor-unit allocation would fit if True were accepted as 1.
        args["lines"] = [dict(args["lines"][0], sold_units=1, unit_refund_minor=1)]
        for amount in (0, -1, True, 1.0, "1", None):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                entitlement.sale_data(**dict(args, captured_minor=amount))

    def test_sold_at_outside_utc_range_is_invalid(self):
        outside_utc = datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))
        with self.assertRaisesRegex(ValueError, "sold_at.*UTC range"):
            entitlement.sale_data(**dict(sale_args(), sold_at=outside_utc))

    def test_invalid_currency_codes(self):
        for currency in ("cad", "CaD", "CA", "CADX", "CA1", "CAD\n", b"CAD", None):
            with self.subTest(currency=currency), self.assertRaises(ValueError):
                entitlement.sale_data(**dict(sale_args(), currency=currency))

    def test_capture_ceiling_counts_all_original_allocations(self):
        args = sale_args()
        # 20 × 375 + 6 × 65 = 7890, including the two previously refunded deposits.
        args["captured_minor"] = 7890
        self.assertEqual(entitlement.sale_data(**args)["sale"]["captured_minor"], 7890)
        args["captured_minor"] -= 1
        before = deepcopy(args)
        with self.assertRaises(ValueError):
            entitlement.sale_data(**args)
        self.assertEqual(args, before)


class EntitlementTests(unittest.TestCase):
    def test_historical_pricing_does_not_check_remaining_units(self):
        args = sale_args()
        args["lines"][0]["prior_refunded_units"] = 20
        data = entitlement.sale_data(**args)
        self.assertEqual(entitlement.remaining_units(data, MERCH), 0)
        self.assertEqual(entitlement.remaining_units(data, DEPOSIT), 4)
        for line_id, units, amount in ((MERCH, 3, 1125), (MERCH, 20, 7500),
                                       (DEPOSIT, 3, 195), (DEPOSIT, 6, 390)):
            with self.subTest(line_id=line_id, units=units):
                result = entitlement.refund_minor(data, line_id, units)
                self.assertIs(type(result), int)
                self.assertEqual(result, amount)

    def test_pricing_quantity_must_be_a_positive_integer_at_most_sold(self):
        data = entitlement.sale_data(**sale_args())
        for line_id, sold in ((MERCH, 20), (DEPOSIT, 6)):
            for units in (0, -1, True, 1.0, "1", None, sold + 1):
                with self.subTest(line_id=line_id, units=units), self.assertRaises(ValueError):
                    entitlement.refund_minor(data, line_id, units)

    def test_queries_reject_unknown_line(self):
        data = entitlement.sale_data(**sale_args())
        with self.assertRaises(ValueError):
            entitlement.remaining_units(data, "missing")
        with self.assertRaises(ValueError):
            entitlement.refund_minor(data, "missing", 1)

    def test_remaining_units_by_status(self):
        for status, accepted, remaining in (
            ("requested", None, 15),
            ("inspected", 2, 17),
            ("approved", 2, 17),
            ("unknown", 2, 17),
            ("refunded", 2, 17),
            ("rejected", 0, 19),
            ("declined", 2, 19),
            ("cancelled", 2, 19),
            ("cancelled", None, 19),
        ):
            with self.subTest(status=status, accepted=accepted):
                args = sale_args()
                args["lines"][0]["prior_refunded_units"] = 1
                data = entitlement.sale_data(**args)
                data["cases"]["return-1"] = case("return-1", status, MERCH, 4, accepted)
                self.assertEqual(entitlement.remaining_units(data, MERCH), remaining)
                self.assertEqual(entitlement.remaining_units(data, DEPOSIT), 4)

    def test_mixed_cases_accumulate_on_their_own_lines_without_mutation(self):
        args = sale_args()
        args["lines"][0]["prior_refunded_units"] = 1
        data = entitlement.sale_data(**args)
        specs = (
            ("requested", MERCH, 3),
            ("inspected", MERCH, 4, 2),
            ("approved", MERCH, 2, 1),
            ("unknown", MERCH, 5, 3),
            ("refunded", MERCH, 4, 2),
            ("declined", MERCH, 5, 4),
            ("cancelled", MERCH, 4, 3),
            ("rejected", MERCH, 4, 0),
            ("unknown", DEPOSIT, 3, 2),
            ("refunded", DEPOSIT, 2, 2),
        )
        data["cases"] = {f"R{i}": case(f"R{i}", *spec)
                         for i, spec in enumerate(specs, start=1)}
        before = deepcopy(data)
        self.assertEqual(entitlement.remaining_units(data, MERCH), 8)
        self.assertEqual(entitlement.remaining_units(data, DEPOSIT), 0)
        self.assertEqual(entitlement.refund_minor(data, MERCH, 9), 3375)
        self.assertEqual(entitlement.refund_minor(data, DEPOSIT, 1), 65)
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
