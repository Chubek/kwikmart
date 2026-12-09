"""Deterministic work lists for transitions between normalized layouts."""

from ..supply.validate import integer


def _version(plan, name):
    if not isinstance(plan, dict):
        raise ValueError(f"{name} must be a normalized plan")
    return integer(plan.get("version"), f"{name} version", floor=1)


def _position(slot):
    return slot["start_mm"], slot["slot_id"]


def _task(version, kind, slot):
    return {
        "task_id": f"{version}:{kind}:{slot['slot_id']}",
        "kind": kind,
        "slot": slot.copy(),  # Normalized slot fields are scalars.
    }


def tasks(previous, target) -> list[dict]:
    """Diff two normalized plans in execution order.

    The caller supplies plans for the same fixture; plans carry no fixture ID.
    Resolve all removals against the old layout before placing anything in the
    new layout, so a swap never asks for placement into a still-occupied slot.
    """
    previous_version = _version(previous, "previous")
    version = _version(target, "target")
    if version <= previous_version:
        raise ValueError("target version must exceed previous version")

    old_slots = sorted(previous["slots"], key=_position)
    new_slots = sorted(target["slots"], key=_position)
    old_by_id = {slot["slot_id"]: slot for slot in old_slots}
    new_by_id = {slot["slot_id"]: slot for slot in new_slots}

    work = [
        _task(version, "remove", slot)
        for slot in old_slots
        if slot != new_by_id.get(slot["slot_id"])
    ]
    work.extend(
        _task(version, "place", slot)
        for slot in new_slots
        if slot != old_by_id.get(slot["slot_id"])
    )
    work.extend(_task(version, "label", slot) for slot in new_slots)
    return work
