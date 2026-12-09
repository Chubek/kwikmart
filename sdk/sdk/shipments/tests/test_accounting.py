"""Pure accounting evidence: mass balance and advisory transfer suggestions.

Records are written by hand in the shape documented by ``contract.py`` so
these checks exercise ``sdk.shipments.reconcile`` and
``sdk.shipments.suggest`` without depending on the lifecycle or the
``Coordinator``. The totals are observed evidence; the host owns the physical
balances, holds, approvals and carrier integration at both stores.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import inspect
import unittest

from sdk.shipments.reconcile import reconcile, remaining
from sdk.shipments.suggest import suggest


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def iso_at(seconds):
    return at(seconds).isoformat()


def record(*, lines=(("milk", "L1", 10),), status="reserved", dispatch=None,
           receipts=(), cancellation=None, sell_by=None, held=False,
           hold_ref=None):
    """One durable KV record, matching the contract's hand-written shape."""
    return {
        "shipment_id": "S-1",
        "source": "store-a",
        "destination": "store-b",
        "manifest": {
            "lines": [{"sku": sku, "lot": lot, "units": units}
                      for sku, lot, units in lines],
            "carrier_ref": "CR-1",
            "created_at": iso_at(0),
            "sell_by": sell_by,
            "digest": "sh-" + "0" * 32,
        },
        "status": status,
        "held": held,
        "hold_ref": hold_ref,
        "dispatch": dispatch,
        "receipts": list(receipts),
        "cancellation": cancellation,
        "history": [],
        "commands": {},
    }


def dispatch(seconds=10):
    return {"command_id": "C-dispatch", "at": iso_at(seconds), "actor": "clerk-a"}


def receipt(receipt_id, seconds, *, accepted=None, damaged=None, lost=None):
    return {
        "command_id": "C-" + receipt_id,
        "receipt_id": receipt_id,
        "at": iso_at(seconds),
        "actor": "clerk-b",
        "accepted": {} if accepted is None else dict(accepted),
        "damaged": {} if damaged is None else dict(damaged),
        "lost": {} if lost is None else dict(lost),
    }


def cancellation(seconds=5):
    return {"command_id": "C-cancel", "at": iso_at(seconds),
            "actor": "clerk-a", "reason": "no demand"}


def suggest_kwargs(**overrides):
    kwargs = {
        "source": "store-a", "destination": "store-b", "sku": "milk", "lot": "L1",
        "physical_units": 50, "available_units": 6, "destination_demand": 20,
        "destination_capacity": 30, "outstanding_replenishment": 0,
        "in_transit_units": 0, "travel_cost_cents": 250, "departure": at(0),
        "travel_seconds": 3600, "sell_by": at(86400),
    }
    kwargs.update(overrides)
    return kwargs


class ReconcileTest(unittest.TestCase):
    def test_reserved_shipment_debits_nothing(self):
        data = record(held=True, hold_ref="HOLD-1")
        report = reconcile(data)

        self.assertEqual(report["status"], "reserved")
        self.assertEqual(report["shipped"], 0)
        self.assertEqual(report["source_debited"], 0)
        self.assertEqual(report["in_transit"], 0)
        self.assertEqual(report["accepted"], 0)
        self.assertEqual(report["damaged"], 0)
        self.assertEqual(report["lost"], 0)
        self.assertEqual(report["destination_added"], 0)
        self.assertEqual(report["cancelled"], 0)
        self.assertEqual(report["receipt_count"], 0)
        self.assertIsNone(report["dispatch_at"])
        self.assertIsNone(report["sell_by"])
        self.assertFalse(report["expired_on_arrival"])
        self.assertTrue(report["balanced"])
        self.assertTrue(report["held"])
        self.assertEqual(report["hold_ref"], "HOLD-1")
        self.assertEqual(report["per_line"]["milk/L1"],
                         {"units": 10, "accepted": 0, "damaged": 0,
                          "lost": 0, "in_transit": 0})

    def test_closed_shipment_balances_exactly(self):
        data = record(lines=(("milk", "L1", 10), ("yogurt", "L2", 5)),
                      status="closed", dispatch=dispatch(), receipts=[
                          receipt("R-1", 20, accepted={"milk/L1": 10}),
                          receipt("R-2", 30, accepted={"yogurt/L2": 5}),
                      ])
        report = reconcile(data)

        self.assertEqual(report["shipped"], 15)
        self.assertEqual(report["source_debited"], 15)
        self.assertEqual(report["accepted"], 15)
        self.assertEqual(report["destination_added"], 15)
        self.assertEqual(report["damaged"], 0)
        self.assertEqual(report["lost"], 0)
        self.assertEqual(report["in_transit"], 0)
        self.assertEqual(report["receipt_count"], 2)
        self.assertEqual(report["dispatch_at"], iso_at(10))
        self.assertTrue(report["balanced"])
        self.assertEqual(report["shipped"],
                         report["accepted"] + report["damaged"]
                         + report["lost"] + report["in_transit"])
        self.assertEqual(remaining(data), {"milk/L1": 0, "yogurt/L2": 0})

    def test_partial_receipts_leave_per_line_in_transit(self):
        data = record(lines=(("milk", "L1", 10), ("yogurt", "L2", 5)),
                      status="receiving", dispatch=dispatch(), receipts=[
                          receipt("R-1", 20, accepted={"milk/L1": 3}),
                          receipt("R-2", 30, accepted={"milk/L1": 2,
                                                       "yogurt/L2": 1}),
                      ])
        report = reconcile(data)

        self.assertEqual(report["per_line"], {
            "milk/L1": {"units": 10, "accepted": 5, "damaged": 0,
                        "lost": 0, "in_transit": 5},
            "yogurt/L2": {"units": 5, "accepted": 1, "damaged": 0,
                          "lost": 0, "in_transit": 4},
        })
        self.assertEqual(report["in_transit"], 9)
        self.assertEqual(report["accepted"], 6)
        self.assertEqual(report["destination_added"], 6)
        self.assertEqual(report["shipped"], 15)
        self.assertTrue(report["balanced"])
        self.assertEqual(remaining(data), {"milk/L1": 5, "yogurt/L2": 4})
        for key, row in report["per_line"].items():
            self.assertEqual(row["units"], row["accepted"] + row["damaged"]
                             + row["lost"] + row["in_transit"], key)

    def test_damage_and_loss_are_separate_from_accepted_units(self):
        data = record(lines=(("milk", "L1", 12),), status="closed",
                      dispatch=dispatch(), receipts=[
                          receipt("R-1", 20, accepted={"milk/L1": 6},
                                  damaged={"milk/L1": 2}, lost={"milk/L1": 1}),
                          receipt("R-2", 30, accepted={"milk/L1": 3}),
                      ])
        report = reconcile(data)

        self.assertEqual(report["accepted"], 9)
        self.assertEqual(report["damaged"], 2)
        self.assertEqual(report["lost"], 1)
        self.assertEqual(report["destination_added"], 9)
        self.assertEqual(report["shipped"], 12)
        self.assertEqual(report["in_transit"], 0)
        self.assertEqual(report["receipt_count"], 2)
        self.assertEqual(report["per_line"]["milk/L1"],
                         {"units": 12, "accepted": 9, "damaged": 2,
                          "lost": 1, "in_transit": 0})
        self.assertEqual(report["shipped"],
                         report["accepted"] + report["damaged"]
                         + report["lost"] + report["in_transit"])
        self.assertLess(report["destination_added"], report["shipped"])
        self.assertTrue(report["balanced"])

    def test_over_resolved_receipt_is_not_balanced(self):
        data = record(status="in_transit", dispatch=dispatch(),
                      receipts=[receipt("R-1", 20, accepted={"milk/L1": 11})])
        report = reconcile(data)

        self.assertFalse(report["balanced"])
        self.assertEqual(report["accepted"], 11)
        self.assertEqual(report["in_transit"], -1)
        self.assertEqual(report["per_line"]["milk/L1"]["in_transit"], -1)

    def test_unknown_line_key_is_not_balanced(self):
        data = record(status="in_transit", dispatch=dispatch(), receipts=[
            receipt("R-1", 20, accepted={"milk/L1": 4, "unknown/L9": 3}),
        ])
        report = reconcile(data)

        self.assertFalse(report["balanced"])
        self.assertEqual(report["accepted"], 7)
        self.assertEqual(report["in_transit"], 6)
        self.assertEqual(report["shipped"], 10)
        self.assertNotEqual(report["shipped"],
                            report["accepted"] + report["damaged"]
                            + report["lost"] + report["in_transit"])

    def test_receipt_after_sell_by_is_expired_on_arrival(self):
        cases = (
            ("late receipt", dispatch(10), [receipt("R-1", 200,
                                                    accepted={"milk/L1": 10})], True),
            ("late dispatch", dispatch(150), [receipt("R-1", 200,
                                                      accepted={"milk/L1": 10})], True),
            ("before sell_by", dispatch(10), [receipt("R-1", 90,
                                                      accepted={"milk/L1": 10})], False),
        )
        for label, dispatch_evidence, receipts, expired in cases:
            with self.subTest(label=label):
                data = record(sell_by=iso_at(100), status="closed",
                              dispatch=dispatch_evidence, receipts=receipts)
                report = reconcile(data)
                self.assertEqual(report["sell_by"], iso_at(100))
                self.assertEqual(report["expired_on_arrival"], expired)
                self.assertTrue(report["balanced"])

    def test_cancelled_reservation_is_never_shipped(self):
        data = record(lines=(("milk", "L1", 10), ("yogurt", "L2", 5)),
                      status="cancelled", cancellation=cancellation())
        report = reconcile(data)

        self.assertEqual(report["cancelled"], 15)
        self.assertEqual(report["shipped"], 0)
        self.assertEqual(report["source_debited"], 0)
        self.assertEqual(report["in_transit"], 0)
        self.assertEqual(report["accepted"], 0)
        self.assertEqual(report["destination_added"], 0)
        self.assertIsNone(report["dispatch_at"])
        self.assertTrue(report["balanced"])

    def test_reconcile_does_not_mutate_the_record(self):
        data = record(lines=(("milk", "L1", 10), ("yogurt", "L2", 5)),
                      sell_by=iso_at(100), status="receiving",
                      dispatch=dispatch(), receipts=[
                          receipt("R-1", 20, accepted={"milk/L1": 3},
                                  damaged={"milk/L1": 1}),
                      ])
        before = deepcopy(data)

        reconcile(data)
        remaining(data)

        self.assertEqual(data, before)
        self.assertEqual(data["receipts"][0]["accepted"], {"milk/L1": 3})
        self.assertEqual(data["receipts"][0]["damaged"], {"milk/L1": 1})


class SuggestTest(unittest.TestCase):
    def test_available_stock_is_the_binding_cap(self):
        result = suggest(**suggest_kwargs())

        self.assertEqual(result["status"], "suggestion")
        self.assertEqual(result["units"], 6)
        self.assertEqual(result["available_units"], 6)
        self.assertEqual(result["physical_units"], 50)
        self.assertEqual(result["reason"], "available_units")
        self.assertEqual(result["capacity_headroom"], 30)
        self.assertEqual(result["travel_cost_cents"], 250)
        self.assertEqual(result["source"], "store-a")
        self.assertEqual(result["destination"], "store-b")
        self.assertEqual(result["sku"], "milk")
        self.assertEqual(result["lot"], "L1")
        self.assertLessEqual(result["units"], result["available_units"])
        self.assertLess(result["units"], result["physical_units"])

    def test_outstanding_replenishment_and_in_transit_reduce_capacity(self):
        baseline = suggest(**suggest_kwargs(
            available_units=50, destination_capacity=20))
        reduced = suggest(**suggest_kwargs(
            available_units=50, destination_capacity=20,
            outstanding_replenishment=7, in_transit_units=5))

        self.assertEqual(baseline["capacity_headroom"], 20)
        self.assertEqual(baseline["units"], 20)
        self.assertEqual(reduced["capacity_headroom"], 8)
        self.assertEqual(reduced["units"], 8)
        self.assertEqual(reduced["reason"], "capacity_headroom")
        self.assertLess(reduced["units"], baseline["units"])

    def test_requested_units_can_cap_a_suggestion(self):
        result = suggest(**suggest_kwargs(requested_units=2))
        self.assertEqual(result["units"], 2)
        self.assertEqual(result["reason"], "requested_units")

    def test_zero_capacity_and_expired_on_arrival_return_none(self):
        cases = (
            ("zero headroom", dict(destination_capacity=4,
                                   outstanding_replenishment=4)),
            ("negative headroom", dict(destination_capacity=4,
                                       outstanding_replenishment=5,
                                       in_transit_units=3)),
            ("zero destination capacity", dict(destination_capacity=0)),
            ("expired on arrival", dict(travel_seconds=7200, sell_by=at(3600))),
            ("arrival exactly at sell_by", dict(travel_seconds=3600,
                                                sell_by=at(3600))),
            ("zero requested units", dict(requested_units=0)),
        )
        for label, overrides in cases:
            with self.subTest(label=label):
                self.assertIsNone(suggest(**suggest_kwargs(**overrides)))

    def test_eta_and_remaining_shelf_life_seconds(self):
        result = suggest(**suggest_kwargs(travel_seconds=900, sell_by=at(5400)))

        self.assertEqual(result["eta"], "2030-01-01T00:15:00+00:00")
        self.assertEqual(result["remaining_shelf_life_seconds"], 4500.0)
        self.assertEqual(result["status"], "suggestion")
        self.assertEqual(result["units"], 6)

        offset_departure = datetime(2030, 1, 1, 1, 0,
                                    tzinfo=timezone(timedelta(hours=1)))
        shifted = suggest(**suggest_kwargs(
            travel_seconds=900, sell_by=at(5400), departure=offset_departure))
        self.assertEqual(shifted["eta"], result["eta"])
        self.assertEqual(shifted["remaining_shelf_life_seconds"],
                         result["remaining_shelf_life_seconds"])

    def test_suggestion_is_advisory_and_has_no_write_semantics(self):
        kwargs = suggest_kwargs()
        untouched = deepcopy(kwargs)
        result = suggest(**kwargs)

        self.assertEqual(kwargs, untouched)
        self.assertEqual(result, suggest(**kwargs))
        self.assertEqual(result["status"], "suggestion")
        for field in ("status", "source", "destination", "sku", "lot", "units",
                      "physical_units", "available_units", "travel_cost_cents",
                      "eta", "remaining_shelf_life_seconds",
                      "capacity_headroom", "reason"):
            self.assertIn(field, result)
        for field in ("grants", "capability", "adapter", "expected_revision",
                      "command_id", "shipment_id", "authorization", "approval",
                      "reservation", "dispatch", "revision", "write"):
            self.assertNotIn(field, result)
            self.assertNotIn(field, inspect.signature(suggest).parameters)
        self.assertNotIn("authorized", " ".join(result))
        self.assertNotIn("reserved", " ".join(result).lower())

    def test_invalid_inputs_raise_value_error(self):
        cases = (
            ("available exceeds physical", dict(physical_units=3,
                                                available_units=4)),
            ("equal stores", dict(destination="store-a")),
            ("naive departure", dict(departure=datetime(2030, 1, 1))),
            ("naive sell_by", dict(sell_by=datetime(2030, 1, 2))),
            ("negative travel seconds", dict(travel_seconds=-1)),
        )
        for label, overrides in cases:
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    suggest(**suggest_kwargs(**overrides))


if __name__ == "__main__":
    unittest.main()
