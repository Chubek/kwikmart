"""Validation and canonicalization for fixture layouts."""

from ..supply.validate import integer, nonempty
from .contract import identifier, iso

_PLAN_FIELDS = {"version", "width_mm", "effective_at", "blocked", "slots"}
_SLOT_FIELDS = {"slot_id", "sku", "start_mm", "unit_width_mm", "facings"}


def _check_end(start, end, width, label):
    if not start < end <= width:
        raise ValueError(f"{label} must have positive length and fit within the fixture")


def normalize(plan) -> dict:
    """Return a detached, JSON-ready layout with disjoint half-open spans."""
    if not isinstance(plan, dict) or plan.keys() != _PLAN_FIELDS:
        raise ValueError("plan must contain exactly version, width_mm, effective_at, blocked and slots")
    version = integer(plan["version"], "version", floor=1)
    width = integer(plan["width_mm"], "width_mm", floor=1)
    effective_at = iso(plan["effective_at"], "effective_at")
    if not isinstance(plan["blocked"], list) or not isinstance(plan["slots"], list):
        raise ValueError("blocked and slots must be lists")

    blocked = []
    slots = []
    spans = []
    for zone in plan["blocked"]:
        if not isinstance(zone, list) or len(zone) != 2:
            raise ValueError("each blocked zone must be a [start_mm, end_mm] list")
        start = integer(zone[0], "blocked start_mm")
        end = integer(zone[1], "blocked end_mm")
        _check_end(start, end, width, "blocked zone")
        blocked.append([start, end])
        spans.append((start, end))

    seen = set()
    for slot in plan["slots"]:
        if not isinstance(slot, dict) or slot.keys() != _SLOT_FIELDS:
            raise ValueError("slot must contain exactly slot_id, sku, start_mm, unit_width_mm and facings")
        slot_id = str(identifier(slot["slot_id"], "slot_id"))
        if slot_id in seen:
            raise ValueError(f"duplicate slot_id: {slot_id!r}")
        seen.add(slot_id)
        sku = str(nonempty(slot["sku"], "sku"))
        start = integer(slot["start_mm"], "slot start_mm")
        unit_width = integer(slot["unit_width_mm"], "unit_width_mm", floor=1)
        facings = integer(slot["facings"], "facings", floor=1)
        end = start + unit_width * facings
        _check_end(start, end, width, "slot")
        spans.append((start, end))
        slots.append({
            "slot_id": slot_id,
            "sku": sku,
            "start_mm": start,
            "unit_width_mm": unit_width,
            "facings": facings,
        })

    # One sweep checks all three overlap combinations. Touching ends are legal.
    previous_end = 0
    for start, end in sorted(spans):
        if start < previous_end:
            raise ValueError("blocked zones and slots must not overlap")
        previous_end = end

    return {
        "version": version,
        "width_mm": width,
        "effective_at": effective_at,
        "blocked": sorted(blocked),
        "slots": sorted(slots, key=lambda slot: (slot["start_mm"], slot["slot_id"])),
    }
