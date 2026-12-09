"""Contract tests for the pure reset diff between normalized layouts."""

from copy import deepcopy
import unittest

from sdk.planogram import reset


def slot(slot_id, start_mm, *, sku=None, unit_width_mm=10, facings=1):
    return {
        "slot_id": slot_id,
        "sku": slot_id if sku is None else sku,
        "start_mm": start_mm,
        "unit_width_mm": unit_width_mm,
        "facings": facings,
    }


def plan(version, *slots):
    # Construct canonical plans directly so these tests do not depend on normalize.
    return {
        "version": version,
        "width_mm": 100,
        "effective_at": "2030-01-01T00:00:00+00:00",
        "blocked": [],
        "slots": sorted(slots, key=lambda row: (row["start_mm"], row["slot_id"])),
    }


def task(version, kind, row):
    return {"task_id": f"{version}:{kind}:{row['slot_id']}", "kind": kind, "slot": row}


class ResetTasksTests(unittest.TestCase):
    def test_swap_removes_both_before_placing_either(self):
        # Source and target position orders differ; source order is not ID order.
        z_old, a_old = slot("z", 0), slot("a", 20)
        z_new, a_new = dict(z_old, start_mm=20), dict(a_old, start_mm=0)
        previous, target = plan(3, z_old, a_old), plan(8, a_new, z_new)
        expected = [
            task(8, "remove", z_old),
            task(8, "remove", a_old),
            task(8, "place", a_new),
            task(8, "place", z_new),
            task(8, "label", a_new),
            task(8, "label", z_new),
        ]
        self.assertEqual(reset.tasks(previous, target), expected)

        # Swapping back under a new version puts placements in non-ID order.
        self.assertEqual(reset.tasks(target, plan(9, z_old, a_old)), [
            task(9, "remove", a_new), task(9, "remove", z_new),
            task(9, "place", z_old), task(9, "place", a_old),
            task(9, "label", z_old), task(9, "label", a_old),
        ])
    def test_move_uses_old_geometry_for_removal_and_new_geometry_for_placement(self):
        old = slot("tea", 0, unit_width_mm=12, facings=2)
        new = dict(old, start_mm=40)
        self.assertEqual(reset.tasks(plan(1, old), plan(2, new)), [
            task(2, "remove", old), task(2, "place", new), task(2, "label", new),
        ])

    def test_removal_addition_and_unchanged_slot(self):
        # Even with identical SKU and geometry, a different ID is a new slot.
        removed = slot("old", 20, sku="tea")
        added = dict(removed, slot_id="new")
        unchanged = slot("keep", 0, sku="tea")
        previous = plan(1, unchanged, removed)
        target = plan(2, unchanged.copy(), added)
        self.assertEqual(reset.tasks(previous, target), [
            task(2, "remove", removed),
            task(2, "place", added),
            task(2, "label", unchanged),
            task(2, "label", added),
        ])

    def test_in_place_slot_changes_require_removal_and_placement(self):
        old = slot("tea", 20, facings=2)
        for change in ({"sku": "coffee"}, {"unit_width_mm": 11}, {"facings": 3},
                       {"unit_width_mm": 20, "facings": 1}):
            with self.subTest(change=change):
                new = dict(old, **change)
                self.assertEqual(reset.tasks(plan(2, old), plan(3, new)), [
                    task(3, "remove", old), task(3, "place", new), task(3, "label", new),
                ])

    def test_empty_diff_for_empty_layouts(self):
        self.assertEqual(reset.tasks(plan(1), plan(2)), [])

    def test_new_version_of_unchanged_populated_layout_only_emits_labels(self):
        first, second = slot("z", 0), slot("a", 20)
        previous = plan(1, first, second)
        target = dict(deepcopy(previous), version=5,
                      effective_at="2030-01-02T00:00:00+00:00")
        self.assertEqual(reset.tasks(previous, target), [
            task(5, "label", first), task(5, "label", second),
        ])

    def test_versions_must_be_positive_integers_and_strictly_increasing(self):
        for previous, target in ((3, 3), (3, 2), (0, 2), (1, 0),
                                 (True, 2), (1, True), ("1", 2), (1, "2")):
            with self.subTest(previous=previous, target=target), self.assertRaises(ValueError):
                reset.tasks(plan(previous), plan(target))

    def test_does_not_mutate_inputs_or_share_returned_slots(self):
        previous = plan(1, slot("tea", 0))
        target = plan(2, slot("tea", 20))
        inputs_before = deepcopy((previous, target))
        work = reset.tasks(previous, target)
        self.assertEqual((previous, target), inputs_before)

        work_before = deepcopy(work)
        work[0]["slot"]["sku"] = "edited remove"
        work[1]["slot"]["sku"] = "edited place"
        self.assertEqual(work[2], work_before[2], "place and label must not share a slot dict")
        work[2]["slot"]["sku"] = "edited label"
        self.assertEqual((previous, target), inputs_before)
        self.assertEqual(reset.tasks(previous, target), work_before)


if __name__ == "__main__":
    unittest.main()
