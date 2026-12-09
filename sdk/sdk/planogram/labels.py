"""Pure shelf-label drafts from trusted host price snapshots."""

import re
from datetime import datetime

from ..supply.validate import integer, nonempty
from .contract import MAX_PRICE_INTEGER, identifier, iso


def _require_fields(value, fields, label):
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError(f"{label} must be a dict with exactly {', '.join(sorted(fields))}")


def draft(task, price, *, at) -> dict:
    """Return a label payload without printing or verifying snapshot freshness."""
    _require_fields(task, {"task_id", "kind", "slot"}, "task")
    if not isinstance(task["kind"], str) or task["kind"] != "label":
        raise ValueError("task must be a label task")
    slot = task["slot"]
    _require_fields(slot, {"slot_id", "sku", "start_mm", "unit_width_mm", "facings"}, "slot")
    slot_id = str(identifier(slot["slot_id"], "slot ID"))
    sku = str(nonempty(slot["sku"], "slot SKU"))
    integer(slot["start_mm"], "slot start_mm")
    integer(slot["unit_width_mm"], "slot unit_width_mm", floor=1)
    integer(slot["facings"], "slot facings", floor=1)

    task_id = str(nonempty(task["task_id"], "task ID"))
    version, _, suffix = task_id.partition(":")
    if re.fullmatch(r"[1-9][0-9]*", version) is None or suffix != f"label:{slot_id}":
        raise ValueError("task ID must be <positive version>:label:<slot ID>")

    _require_fields(
        price, {"sku", "revision", "amount_minor", "currency", "approved", "effective_at"}, "price"
    )
    if str(nonempty(price["sku"], "price SKU")) != sku:
        raise ValueError("price SKU must match the label task SKU")
    revision = integer(price["revision"], "price revision", floor=1)
    amount = integer(price["amount_minor"], "price amount_minor")
    if max(revision, amount) > MAX_PRICE_INTEGER:
        raise ValueError("price revision and amount_minor must fit signed 64-bit integers")
    currency = price["currency"]
    if not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise ValueError("currency must be three uppercase ASCII letters")
    if price["approved"] is not True:
        raise ValueError("price must be approved")

    effective_at = iso(price["effective_at"], "price effective_at")
    # Compare instants, not ISO text (fractional seconds may be absent).
    if datetime.fromisoformat(effective_at) > datetime.fromisoformat(iso(at, "at")):
        raise ValueError("price is not yet effective")

    return {
        "task_id": task_id,
        "sku": sku,
        "price_revision": revision,
        "amount_minor": amount,
        "currency": str(currency),
        "effective_at": effective_at,
    }
