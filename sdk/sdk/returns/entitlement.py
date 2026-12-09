"""Pure receipt-linked entitlement and historical refund pricing."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..supply.fulfillment import draft_deposit_refund
from ..supply.validate import integer
from . import contract

__all__ = ["sale_data", "remaining_units", "refund_minor"]

_REQUIRED_LINE_FIELDS = frozenset({
    "line_id", "sku", "kind", "sold_units", "unit_refund_minor",
})
_LINE_FIELDS = _REQUIRED_LINE_FIELDS | {"prior_refunded_units"}
_ACCEPTED_STATES = frozenset({"inspected", "approved", "unknown", "refunded"})


def sale_data(*, store_id, sale_id, receipt_id, tender_id, currency,
              captured_minor, sold_at, lines) -> dict[str, Any]:
    """Snapshot the original sale and its per-unit refundable allocations."""
    store_id = contract.identifier(store_id, "store ID")
    sale_id = contract.identifier(sale_id, "sale ID")
    receipt_id = contract.identifier(receipt_id, "receipt ID")
    tender_id = contract.identifier(tender_id, "tender ID")
    currency = contract.currency_code(currency)
    captured_minor = integer(captured_minor, "captured_minor", floor=1)
    sold_at = contract.iso(sold_at, "sold_at")
    if not isinstance(lines, (list, tuple)) or not lines:
        raise ValueError("lines must be a nonempty list or tuple of mappings")

    canonical_lines = {}
    allocated_minor = 0
    for row in lines:
        if not isinstance(row, Mapping):
            raise ValueError("each line must be a mapping")
        fields = set(row)
        if not _REQUIRED_LINE_FIELDS <= fields <= _LINE_FIELDS:
            raise ValueError("line has missing or unknown fields")
        line_id = contract.identifier(row["line_id"], "line ID")
        if line_id in canonical_lines:
            raise ValueError(f"duplicate line ID {line_id!r}")
        sku = contract.identifier(row["sku"], "SKU")
        kind = row["kind"]
        if not isinstance(kind, str) or kind not in contract.LINE_KINDS:
            raise ValueError("line kind must be merchandise or deposit")
        sold_units = integer(row["sold_units"], "sold_units", floor=1)
        unit_refund_minor = integer(row["unit_refund_minor"], "unit_refund_minor", floor=1)
        prior_units = integer(row.get("prior_refunded_units", 0), "prior_refunded_units")
        if prior_units > sold_units:
            raise ValueError("prior_refunded_units exceeds sold_units")
        allocated_minor += sold_units * unit_refund_minor
        canonical_lines[line_id] = {
            "sku": sku,
            "kind": str.__str__(kind),
            "sold_units": sold_units,
            "unit_refund_minor": unit_refund_minor,
            "prior_refunded_units": prior_units,
        }

    # Include the allocation for every sold unit, even imported prior refunds.
    if allocated_minor > captured_minor:
        raise ValueError("refundable allocation exceeds captured_minor")
    return {
        "store_id": store_id,
        "sale_id": sale_id,
        "sale": {
            "receipt_id": receipt_id,
            "tender_id": tender_id,
            "currency": currency,
            "captured_minor": captured_minor,
            "sold_at": sold_at,
            "lines": canonical_lines,
        },
        "cases": {},
        "commands": {},
        "history": [],
    }


def _line(data, line_id):
    line_id = contract.identifier(line_id, "line ID")
    lines = data["sale"]["lines"]
    try:
        return lines[line_id]
    except KeyError:
        raise ValueError(f"unknown line ID {line_id!r}") from None


def remaining_units(data, line_id) -> int:
    """Return the unreserved, unrefunded units on a registered line."""
    line = _line(data, line_id)
    remaining = line["sold_units"] - line["prior_refunded_units"]
    for case in data["cases"].values():
        if case["line_id"] != line_id:
            continue
        status = case["status"]
        if status == "requested":
            remaining -= case["requested_units"]
        elif status in _ACCEPTED_STATES:
            remaining -= case["inspection"]["accepted_units"]
    if remaining < 0:
        raise ValueError("reserved and refunded units exceed sold_units")
    return remaining


def refund_minor(data, line_id, units) -> int:
    """Price units at the sold allocation; availability is checked separately."""
    line = _line(data, line_id)
    units = integer(units, "units", floor=1)
    if units > line["sold_units"]:
        raise ValueError("refund quantity exceeds sold_units")
    if line["kind"] == "deposit":
        # This is pricing, not a balance check: all sold units are priceable,
        # including units already reserved or refunded.
        draft = draft_deposit_refund(
            data["sale"]["receipt_id"], line["sku"],
            originally_charged_units=line["sold_units"],
            previously_refunded_units=0,
            inspected_acceptable_units=units,
            original_deposit_cents=line["unit_refund_minor"],
        )
        return draft.refund_cents
    return units * line["unit_refund_minor"]
