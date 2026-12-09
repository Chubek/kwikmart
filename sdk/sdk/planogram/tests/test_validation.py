"""Exercise the pure planogram layout and shelf-label contracts."""

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from sdk.planogram import labels, layout


WHEN = datetime(2030, 4, 12, 9, 15, tzinfo=timezone(timedelta(hours=-4)))
UTC_WHEN = datetime(2030, 4, 12, 13, 15, tzinfo=timezone.utc)
UTC_TEXT = "2030-04-12T13:15:00+00:00"


def slot(slot_id="tea-front", start_mm=30, **overrides):
    return {
        "slot_id": slot_id, "sku": "tea", "start_mm": start_mm,
        "unit_width_mm": 10, "facings": 2, **overrides,
    }


def plan(**overrides):
    return {
        "version": 2, "width_mm": 100, "effective_at": WHEN,
        "blocked": [[70, 100], [10, 30], [0, 10]],
        "slots": [slot("tea-back", 50), slot()], **overrides,
    }


def label_task(**overrides):
    return {"task_id": "2:label:tea-front", "kind": "label", "slot": slot(), **overrides}


def price(**overrides):
    return {
        "sku": "tea", "revision": 7, "amount_minor": 349, "currency": "CAD",
        "approved": True, "effective_at": WHEN, **overrides,
    }


class LayoutValidationTests(unittest.TestCase):
    def test_sorts_and_detaches_touching_spans_and_allows_repeated_skus(self):
        # [0,10) and [10,30) are blocked, [30,50) and [50,70) hold
        # the same SKU in distinct slots, and [70,100) ends at the edge.
        raw = plan()
        before = deepcopy(raw)
        result = layout.normalize(raw)
        self.assertEqual(result, {
            "version": 2, "width_mm": 100, "effective_at": UTC_TEXT,
            "blocked": [[0, 10], [10, 30], [70, 100]],
            "slots": [slot(), slot("tea-back", 50)],
        })
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(raw, before)

        result["blocked"][0][1] = 9
        result["blocked"].pop()
        result["slots"][0]["sku"] = "coffee"
        result["slots"].pop()
        self.assertEqual(raw, before)

    def test_rejects_spans_outside_fixture_or_without_positive_length(self):
        for start, unit_width, facings in (
            (81, 10, 2),  # Only the combined facings exceed the fixture.
            (100, 1, 1),
            (0, 2**63 + 1, 2),  # Must not wrap to a two-millimeter slot.
            (-1, 10, 1),
            (0, 0, 1),
            (0, 10, 0),
        ):
            with self.subTest(start=start, unit_width=unit_width, facings=facings):
                with self.assertRaises(ValueError):
                    layout.normalize(plan(blocked=[], slots=[
                        slot(start_mm=start, unit_width_mm=unit_width, facings=facings),
                    ]))
        for zone in ([-1, 2], [20, 20], [20, 19], [99, 101]):
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                layout.normalize(plan(blocked=[zone], slots=[]))

    def test_rejects_each_kind_of_overlap_and_nonoverlapping_duplicate_ids(self):
        cases = {
            "slot-slot": plan(blocked=[], slots=[slot("second", 49), slot()]),
            "zone-zone": plan(blocked=[[9, 15], [0, 10]], slots=[]),
            "slot-zone": plan(blocked=[[49, 55]], slots=[slot()]),
            "duplicate ID": plan(blocked=[], slots=[slot(), slot(start_mm=50)]),
        }
        for name, raw in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                layout.normalize(raw)

    def test_rejects_malformed_shapes(self):
        for raw in (
            [], plan(extra=True), {k: v for k, v in plan().items() if k != "version"},
            plan(blocked=()), plan(blocked=[(0, 1)]), plan(blocked=[[0, 1, 2]]),
            plan(slots=tuple(plan()["slots"])), plan(slots=[slot(extra=True)]),
            plan(slots=[{"slot_id": "incomplete"}]),
        ):
            with self.subTest(plan=raw), self.assertRaises(ValueError):
                layout.normalize(raw)

    def test_rejects_numeric_type_traps(self):
        for value in (True, 1.0, "1"):
            for field in ("version", "width_mm"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    layout.normalize(plan(blocked=[], slots=[], **{field: value}))
            for field in ("start_mm", "unit_width_mm", "facings"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    layout.normalize(plan(blocked=[], slots=[{**slot(), field: value}]))
            for zone in ([value, 2], [0, value]):
                with self.subTest(zone=zone), self.assertRaises(ValueError):
                    layout.normalize(plan(blocked=[zone], slots=[]))

    def test_rejects_nonpositive_fixture_width_and_version(self):
        for field in ("width_mm", "version"):
            for value in (0, -1):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    layout.normalize(plan(blocked=[], slots=[], **{field: value}))

    def test_requires_an_aware_datetime_with_representable_utc_instant(self):
        underflow = datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))
        for value in (WHEN.replace(tzinfo=None), UTC_TEXT, underflow):
            with self.subTest(value=value), self.assertRaises(ValueError):
                layout.normalize(plan(effective_at=value))


class LabelValidationTests(unittest.TestCase):
    def test_drafts_at_exact_effective_instant_in_another_timezone(self):
        task, snapshot = label_task(), price(amount_minor=0)
        before = deepcopy((task, snapshot))
        result = labels.draft(task, snapshot, at=UTC_WHEN)
        self.assertEqual(result, {
            "task_id": "2:label:tea-front", "sku": "tea", "price_revision": 7,
            "amount_minor": 0, "currency": "CAD", "effective_at": UTC_TEXT,
        })
        self.assertIs(type(result["amount_minor"]), int)
        self.assertIs(type(result["price_revision"]), int)
        self.assertEqual((task, snapshot), before)

    def test_compares_instants_across_fractional_second_boundary(self):
        # ISO text sorts '.' before '+', even though the fraction is later.
        later = UTC_WHEN + timedelta(microseconds=1)
        with self.assertRaises(ValueError):
            labels.draft(label_task(), price(effective_at=WHEN.replace(microsecond=1)), at=UTC_WHEN)
        self.assertEqual(labels.draft(label_task(), price(), at=later)["amount_minor"], 349)

    def test_rejects_mismatched_sku_unapproved_price_and_invalid_currency(self):
        for changes in (
            {"sku": "coffee"}, {"approved": False}, {"approved": 1}, {"approved": "true"},
            {"currency": "cad"}, {"currency": "CA"}, {"currency": "CÅD"},
            {"currency": "CAD\n"}, {"currency": b"CAD"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                labels.draft(label_task(), price(**changes), at=UTC_WHEN)

    def test_rejects_invalid_price_numbers(self):
        for field, values in (
            ("revision", (0, -1, True, 1.0, "1")),
            ("amount_minor", (-1, False, 0.0, "0")),
        ):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    labels.draft(label_task(), price(**{field: value}), at=UTC_WHEN)

    def test_requires_aware_datetimes_for_both_price_and_drafting_time(self):
        for value in (WHEN.replace(tzinfo=None), UTC_TEXT):
            with self.subTest(field="effective_at", value=value), self.assertRaises(ValueError):
                labels.draft(label_task(), price(effective_at=value), at=UTC_WHEN)
            with self.subTest(field="at", value=value), self.assertRaises(ValueError):
                labels.draft(label_task(), price(), at=value)

    def test_rejects_nonlabel_and_inconsistent_tasks(self):
        for task in (
            label_task(kind="remove", task_id="2:remove:tea-front"),
            label_task(task_id="2:label:another-slot"),
            label_task(task_id="0:label:tea-front"),
            label_task(slot=slot(facings=True)),
        ):
            with self.subTest(task=task), self.assertRaises(ValueError):
                labels.draft(task, price(), at=UTC_WHEN)

    def test_requires_exact_price_fields(self):
        complete = price()
        for field in complete:
            incomplete = {key: value for key, value in complete.items() if key != field}
            with self.subTest(missing=field), self.assertRaises(ValueError):
                labels.draft(label_task(), incomplete, at=UTC_WHEN)
        with self.assertRaises(ValueError):
            labels.draft(label_task(), price(extra=True), at=UTC_WHEN)


if __name__ == "__main__":
    unittest.main()
