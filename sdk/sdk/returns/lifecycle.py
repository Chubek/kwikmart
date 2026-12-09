"""Pure state transitions for receipt-linked returns and refund evidence."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime

from ..supply.validate import integer, nonempty
from . import contract, entitlement

__all__ = ["normalize", "apply", "is_replay"]

_COMMON_FIELDS = frozenset({"command_id", "kind", "return_id", "actor", "at"})
_REQUIRED_FIELDS = {
    "request": {"line_id", "requested_units"},
    "inspect": {"accepted_units", "restock_units"},
    "approve": set(),
    "resolve": {"attempt_id", "outcome"},
    "cancel": {"reason"},
}
_ALLOWED_FROM = {
    "inspect": ("requested",),
    "approve": ("inspected",),
    "resolve": ("approved", "unknown"),
    "cancel": ("requested", "inspected"),
}
_RESOLVED_STATUS = {"unknown": "unknown", "confirmed": "refunded", "declined": "declined"}


def _command_time(value, *, normalized: bool) -> str:
    if normalized:
        if not isinstance(value, str):
            raise ValueError("normalized at must be UTC ISO text")
        parsed = datetime.fromisoformat(value)
    else:
        parsed = value
    utc = contract.iso(parsed, "at")
    if normalized and value != utc:
        raise ValueError("normalized at must be UTC ISO text")
    return utc


def _validated(command, *, normalized: bool) -> dict:
    if not isinstance(command, dict):
        raise ValueError("command must be a dict")
    kind = command.get("kind")
    if not isinstance(kind, str) or kind not in contract.KINDS:
        raise ValueError("unknown returns command kind")
    required = _COMMON_FIELDS | _REQUIRED_FIELDS[kind]
    allowed = required
    if kind == "resolve":
        allowed = required | {"provider_reference"}
        if normalized:
            required = allowed
    if not required <= command.keys() <= allowed:
        raise ValueError(f"{kind} command has missing or unknown fields")

    result = {
        "command_id": contract.identifier(command["command_id"], "command ID"),
        "kind": str.__str__(kind),
        "return_id": contract.identifier(command["return_id"], "return ID"),
        "actor": contract.identifier(command["actor"], "actor"),
        "at": _command_time(command["at"], normalized=normalized),
    }
    if kind == "request":
        result["line_id"] = contract.identifier(command["line_id"], "line ID")
        result["requested_units"] = integer(
            command["requested_units"], "requested_units", floor=1,
        )
    elif kind == "inspect":
        accepted = integer(command["accepted_units"], "accepted_units")
        restock = integer(command["restock_units"], "restock_units")
        if restock > accepted:
            raise ValueError("restock_units exceeds accepted_units")
        result.update(accepted_units=accepted, restock_units=restock)
    elif kind == "resolve":
        result["attempt_id"] = contract.identifier(command["attempt_id"], "attempt ID")
        outcome = command["outcome"]
        if not isinstance(outcome, str) or outcome not in contract.OUTCOMES:
            raise ValueError("unknown refund outcome")
        result["outcome"] = str.__str__(outcome)
        reference = command.get("provider_reference")
        if reference is not None or outcome != "unknown":
            reference = contract.identifier(reference, "provider reference")
        result["provider_reference"] = reference
    elif kind == "cancel":
        result["reason"] = str.__str__(nonempty(command["reason"], "cancellation reason"))
    return result


def normalize(command) -> dict:
    """Validate a host command and return fresh, canonical command evidence."""
    return _validated(command, normalized=False)


def _replay(data, command) -> bool:
    command_id = command["command_id"]
    commands = data["commands"]
    if command_id not in commands:
        return False
    if commands[command_id] != command:
        raise contract.Conflict(f"command ID {command_id!r} is bound to different evidence")
    return True


def is_replay(data, normalized) -> bool:
    """Check a normalized command against the sale's recorded commands."""
    return _replay(data, _validated(normalized, normalized=True))


def _request(data, command) -> None:
    cases = data["cases"]
    return_id = command["return_id"]
    if return_id in cases:
        raise ValueError("return ID is already in use")
    line_id = command["line_id"]
    units = command["requested_units"]
    if units > entitlement.remaining_units(data, line_id):
        raise ValueError("requested_units exceeds remaining entitlement")
    cases[return_id] = {
        "line_id": line_id,
        "requested_units": units,
        "status": "requested",
        "inspection": None,
        "intent": None,
        "resolution": None,
        "cancellation": None,
    }


def _advance(data, command) -> None:
    kind = command["kind"]
    return_id = command["return_id"]
    case = data["cases"].get(return_id)
    if case is None:
        raise ValueError("unknown return ID")
    if case["status"] not in _ALLOWED_FROM[kind]:
        raise ValueError(f"cannot {kind} a {case['status']} return")

    metadata = {"actor": command["actor"], "at": command["at"]}
    line_id = case["line_id"]
    if kind == "inspect":
        accepted = command["accepted_units"]
        restock = command["restock_units"]
        if accepted > case["requested_units"]:
            raise ValueError("accepted_units exceeds requested_units")
        if restock and data["sale"]["lines"][line_id]["kind"] == "deposit":
            raise ValueError("deposit returns cannot be restocked")
        case["inspection"] = {**metadata, "accepted_units": accepted, "restock_units": restock}
        case["status"] = "inspected" if accepted else "rejected"
    elif kind == "approve":
        inspection = case["inspection"]
        if inspection["actor"] == command["actor"]:
            raise ValueError("approver must differ from inspector")
        attempt = contract.attempt_id(data["store_id"], data["sale_id"], return_id)
        if any(other["intent"] is not None and other["intent"]["attempt_id"] == attempt
               for other in data["cases"].values()):
            raise ValueError("refund attempt ID is already in use")
        sale = data["sale"]
        case["intent"] = {
            **metadata,
            "attempt_id": attempt,
            "tender_id": sale["tender_id"],
            "currency": sale["currency"],
            "amount_minor": entitlement.refund_minor(data, line_id, inspection["accepted_units"]),
        }
        case["status"] = "approved"
    elif kind == "resolve":
        if command["attempt_id"] != case["intent"]["attempt_id"]:
            raise ValueError("resolution attempt ID does not match the refund intent")
        outcome = command["outcome"]
        reference = command["provider_reference"]
        if outcome == "confirmed" and any(
            other["status"] == "refunded" and other["resolution"]["provider_reference"] == reference
            for other in data["cases"].values()
        ):
            raise ValueError("provider reference already confirmed another return")
        # The slot shows the latest observation; commands retain every observation.
        case["resolution"] = {**metadata, "outcome": outcome, "provider_reference": reference}
        case["status"] = _RESOLVED_STATUS[outcome]
    elif kind == "cancel":
        case["cancellation"] = {**metadata, "reason": command["reason"]}
        case["status"] = "cancelled"


def apply(data, normalized) -> dict:
    """Return a new sale record, or the original object on an exact replay."""
    command = _validated(normalized, normalized=True)
    if _replay(data, command):
        return data

    updated = deepcopy(data)
    if command["kind"] == "request":
        _request(updated, command)
    else:
        _advance(updated, command)
    command_id = command["command_id"]
    updated["commands"][command_id] = command
    updated["history"].append(command_id)
    return updated
