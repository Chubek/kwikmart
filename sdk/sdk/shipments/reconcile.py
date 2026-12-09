"""Pure mass-balance evidence for inter-store shipments.

Accounting invariant: before dispatch no units are debited at the source,
accepted at the destination, or in transit; after dispatch every shipped unit
is resolved exactly once as accepted, damaged, lost, or in transit
(``shipped == accepted + damaged + lost + in_transit``). A cancelled
reservation is never counted as shipped.

These totals are observed evidence of host-side balances, not a ledger write:
the SDK records evidence and idempotent requests while the host owns the
physical stock, holds and carrier integration at both stores.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from . import contract
from ..supply.validate import integer, nonempty

__all__ = ["reconcile", "remaining"]

_RESOLUTIONS = ("accepted", "damaged", "lost")


@dataclass(frozen=True)
class _Evidence:
    units: dict[str, int]
    per_line: dict[str, dict[str, int]]
    totals: dict[str, int]
    unattributed: int
    dispatched: bool
    dispatch_at: str | None
    dispatch_time: datetime | None
    receipt_times: tuple[datetime, ...]
    receipt_count: int
    sell_by: str | None
    sell_by_time: datetime | None


def _utc(value, label: str) -> datetime:
    """Parse a stored ISO string as UTC; a naive timestamp is malformed."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{label} must be an ISO UTC timestamp") from exc
    else:
        raise ValueError(f"{label} must be an ISO UTC timestamp")
    if parsed.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _evidence(data) -> _Evidence:
    if not isinstance(data, dict):
        raise ValueError("shipment record must be a dict")
    manifest = data.get("manifest")
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be a dict")
    lines = contract.normalize_lines(manifest.get("lines"))
    units = {contract.line_key(line["sku"], line["lot"]): line["units"]
             for line in lines}

    sell_by = manifest.get("sell_by")
    sell_by_time = None if sell_by is None else _utc(sell_by, "manifest.sell_by")
    if manifest.get("created_at") is not None:
        _utc(manifest["created_at"], "manifest.created_at")

    per_line = {key: {"units": count, "accepted": 0, "damaged": 0, "lost": 0}
                for key, count in units.items()}
    totals = {field: 0 for field in _RESOLUTIONS}
    unattributed = 0
    receipt_times = []
    receipts = data.get("receipts", [])
    if not isinstance(receipts, (list, tuple)):
        raise ValueError("receipts must be a list")
    for receipt in receipts:
        if not isinstance(receipt, dict):
            raise ValueError("each receipt must be a dict")
        if receipt.get("at") is not None:
            receipt_times.append(_utc(receipt["at"], "receipt.at"))
        for field in _RESOLUTIONS:
            mapping = receipt.get(field)
            if mapping is None:
                continue
            if not isinstance(mapping, dict):
                raise ValueError(f"receipt {field} must be a line-key mapping")
            for key, count in mapping.items():
                integer(count, f"receipt {field}[{key!r}]")
                totals[field] += count
                if key in per_line:
                    per_line[key][field] += count
                else:
                    # Unattributed evidence must show up as an imbalance.
                    unattributed += count

    dispatch = data.get("dispatch")
    if dispatch is not None and not isinstance(dispatch, dict):
        raise ValueError("dispatch must be a dict or None")
    dispatch_at = None if dispatch is None else dispatch.get("at")
    dispatch_time = None if dispatch_at is None else _utc(dispatch_at, "dispatch.at")

    return _Evidence(units, per_line, totals, unattributed, dispatch is not None,
                     dispatch_at, dispatch_time, tuple(receipt_times),
                     len(receipts), sell_by, sell_by_time)


def _in_transit(evidence: _Evidence) -> dict[str, int]:
    """Manifest units less every resolution; negative means over-resolved."""
    return {
        key: row["units"] - row["accepted"] - row["damaged"] - row["lost"]
        for key, row in evidence.per_line.items()
    }


def remaining(data) -> dict[str, int]:
    """Units still in transit per line key, including zero-valued lines."""
    return _in_transit(_evidence(data))


def reconcile(data) -> dict:
    """Report observed shipment totals and the mass-balance invariant."""
    ev = _evidence(data)
    status = data.get("status")
    if status not in contract.STATES:
        raise ValueError("unknown shipment status")
    held = data.get("held", False)
    if type(held) is not bool:
        raise ValueError("held must be a bool")
    hold_ref = data.get("hold_ref")
    if hold_ref is not None:
        nonempty(hold_ref, "hold_ref")

    manifest_units = sum(ev.units.values())
    cancelled = manifest_units if status == "cancelled" else 0
    shipped = manifest_units if ev.dispatched and status != "cancelled" else 0
    # Before dispatch nothing is in transit, even if evidence is incomplete.
    left = _in_transit(ev) if shipped else {key: 0 for key in ev.units}
    in_transit = sum(left.values())
    per_line = {key: {**row, "in_transit": left[key]}
                for key, row in ev.per_line.items()}
    accepted, damaged, lost = (ev.totals[field] for field in _RESOLUTIONS)

    if not ev.dispatched:
        # Before dispatch: no source debit, transit, destination credit or resolution.
        balanced = (shipped == 0 and in_transit == 0 and ev.unattributed == 0
                    and accepted == damaged == lost == 0)
    else:
        # After dispatch: every shipped unit resolves exactly once, per line.
        balanced = (status != "cancelled" and shipped == manifest_units
                    and ev.unattributed == 0 and in_transit >= 0
                    and shipped == accepted + damaged + lost + in_transit
                    and all(row["in_transit"] >= 0
                            and row["units"] == row["accepted"] + row["damaged"]
                            + row["lost"] + row["in_transit"]
                            for row in per_line.values()))

    times = ([] if ev.dispatch_time is None else [ev.dispatch_time]) + list(ev.receipt_times)
    return {
        "shipped": shipped,
        "source_debited": shipped,
        "in_transit": in_transit,
        "accepted": accepted,
        "damaged": damaged,
        "lost": lost,
        "cancelled": cancelled,
        "destination_added": accepted,
        "status": status,
        "held": held,
        "hold_ref": hold_ref,
        "dispatch_at": ev.dispatch_at,
        "receipt_count": ev.receipt_count,
        "sell_by": ev.sell_by,
        "expired_on_arrival": (ev.sell_by_time is not None
                               and any(ts > ev.sell_by_time for ts in times)),
        "balanced": balanced,
        "per_line": per_line,
    }
