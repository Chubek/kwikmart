"""Pure, advisory inter-store transfer suggestions.

A suggestion is evidence for a host decision, not an authorization,
reservation, dispatch, or stock write. The host owns physical balances,
holds, carrier integrations and approvals; this module only reads the counts
and timestamps supplied by the caller. It has no storage, clock or I/O.
"""

from datetime import datetime, timedelta, timezone

from ..supply.validate import integer
from . import contract

__all__ = ["suggest"]


def _utc(value, label: str) -> datetime:
    """Validate a timestamp through the contract, then work only in UTC."""
    # contract.iso rejects naive datetimes without assuming the local zone.
    return datetime.fromisoformat(contract.iso(value, label)).astimezone(timezone.utc)


def suggest(*, source, destination, sku, lot, physical_units, available_units,
            destination_demand, destination_capacity, outstanding_replenishment,
            in_transit_units, travel_cost_cents, departure, travel_seconds,
            sell_by, requested_units=None):
    """Return one advisory draft, or ``None`` when no units should move.

    Only ``available_units`` may be suggested: the difference from
    ``physical_units`` is stock the host has reserved or held. The dictionary
    reports the binding constraint so a reviewer can see why the cap applied.
    """
    source = contract.identifier(source, "source store ID")
    destination = contract.identifier(destination, "destination store ID")
    sku = contract.identifier(sku, "SKU")
    lot = contract.identifier(lot, "lot ID")
    if source == destination:
        raise ValueError("source and destination must differ")

    counts = {
        "physical_units": physical_units,
        "available_units": available_units,
        "destination_demand": destination_demand,
        "destination_capacity": destination_capacity,
        "outstanding_replenishment": outstanding_replenishment,
        "in_transit_units": in_transit_units,
        "travel_cost_cents": travel_cost_cents,
        "travel_seconds": travel_seconds,
    }
    if requested_units is not None:
        counts["requested_units"] = requested_units
    for label, value in counts.items():
        integer(value, label)
    # integer(..., floor=0) already rejects negative travel_seconds.
    if available_units > physical_units:
        raise ValueError("available_units must not exceed physical_units")

    departure_at = _utc(departure, "departure")
    sell_by_at = _utc(sell_by, "sell_by")
    eta = departure_at + timedelta(seconds=travel_seconds)
    remaining_shelf_life_seconds = (sell_by_at - eta).total_seconds()
    if remaining_shelf_life_seconds <= 0:
        return None

    capacity_headroom = (destination_capacity - outstanding_replenishment
                         - in_transit_units)
    caps = (
        ("available_units", available_units),
        ("destination_demand", destination_demand),
        ("capacity_headroom", capacity_headroom),
    )
    if requested_units is not None:
        caps += (("requested_units", requested_units),)
    units = min(value for _, value in caps)
    if units <= 0:
        return None
    # First match in a fixed order keeps ties deterministic.
    reason = next(label for label, value in caps if value == units)

    return {
        "status": "suggestion",
        "source": source,
        "destination": destination,
        "sku": sku,
        "lot": lot,
        "units": units,
        "physical_units": physical_units,
        "available_units": available_units,
        "travel_cost_cents": travel_cost_cents,
        "eta": eta.isoformat(),
        "remaining_shelf_life_seconds": remaining_shelf_life_seconds,
        "capacity_headroom": capacity_headroom,
        "reason": reason,
    }
