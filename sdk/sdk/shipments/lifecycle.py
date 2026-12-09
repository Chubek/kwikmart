"""Pure, replay-aware state machine for inter-store shipment evidence.

The ``Coordinator`` owns capability checks, revisions and durable writes; it
passes one normalized command and the stored record here. Dispatch and receipts
are recorded evidence and idempotent requests: the host alone debits the source
store, credits the destination store, holds pallets and talks to carriers.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from ..supply.validate import integer, nonempty
from . import contract

__all__ = ["create_data", "apply"]

_KINDS = frozenset({"hold", "release", "dispatch", "receive", "cancel"})
_RESOLUTIONS = ("accepted", "damaged", "lost")
_NOOP = object()


class _Rejected(ValueError, contract.Conflict):
    """A state or identity rejection visible as either documented error class.

    The contract separates malformed commands (``ValueError``) from evidence
    conflicts (``Conflict``). Callers must treat both as final: reload the
    record, never rewrite committed evidence and never retry physical effects.
    """


def create_data(shipment_id, source, destination, *, lines, carrier_ref,
                created_at, sell_by=None) -> dict[str, Any]:
    """Build the initial durable record; only the Coordinator may persist it."""
    shipment_id = contract.identifier(shipment_id, "shipment ID")
    source = contract.identifier(source, "source store ID")
    destination = contract.identifier(destination, "destination store ID")
    content = contract.manifest(
        shipment_id=shipment_id, source=source, destination=destination,
        lines=lines, carrier_ref=carrier_ref, created_at=created_at, sell_by=sell_by,
    )
    return {
        "shipment_id": shipment_id,
        "source": source,
        "destination": destination,
        "manifest": content,
        "status": "reserved",
        "held": False,
        "hold_ref": None,
        "dispatch": None,
        "receipts": [],
        "cancellation": None,
        "history": [],
        "commands": {},
    }


def _utc_iso(value, label) -> str:
    """UTC-normalized ISO text; raw offset strings are never compared directly."""
    if isinstance(value, datetime):
        value = contract.iso(value, label)
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a timezone-aware datetime or ISO timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO UTC timestamp") from error
    if parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a UTC offset")
    return parsed.astimezone(timezone.utc).isoformat()


def _at(value, label) -> str:
    # Normalized commands carry ISO text; datetime support is for direct callers.
    if isinstance(value, datetime):
        return contract.iso(value, label)
    _utc_iso(value, label)
    return value


def _line(key, label) -> str:
    if not isinstance(key, str) or key.count("/") != 1:
        raise ValueError(f"{label} must be a sku/lot line key")
    sku, lot = key.split("/")
    return contract.line_key(sku, lot)


def _normalize(command) -> dict:
    """Copy and canonicalize a command; never alias the caller's mappings."""
    if not isinstance(command, dict):
        raise ValueError("command must be a dict")
    for field in ("command_id", "kind", "at", "actor"):
        if field not in command:
            raise ValueError(f"command requires {field}")
    out = copy.deepcopy(command)
    out["command_id"] = contract.identifier(command["command_id"], "command ID")
    out["actor"] = contract.identifier(command["actor"], "actor")
    out["at"] = _at(command["at"], "at")
    if not isinstance(command["kind"], str) or command["kind"] not in _KINDS:
        raise ValueError("unknown command kind")
    return out


def _check_record(data) -> None:
    if not isinstance(data, dict):
        raise ValueError("shipment data must be a dict")
    for field in ("manifest", "status", "held", "hold_ref", "dispatch",
                  "receipts", "cancellation", "history", "commands"):
        if field not in data:
            raise ValueError(f"shipment record requires {field}")
    if not isinstance(data["status"], str) or data["status"] not in contract.STATES:
        raise ValueError("unknown shipment status")
    if type(data["held"]) is not bool:
        raise ValueError("held must be a boolean")
    if not isinstance(data["manifest"], dict) or not isinstance(data["manifest"].get("lines"), list):
        raise ValueError("malformed manifest")
    if not isinstance(data["commands"], dict):
        raise ValueError("commands must be a mapping")
    if not isinstance(data["history"], list) or not isinstance(data["receipts"], list):
        raise ValueError("history and receipts must be lists")


def _remaining(data) -> dict[str, int]:
    """Local equivalent of ``reconcile.remaining``; no cross-worker import."""
    remaining: dict[str, int] = {}
    for row in data["manifest"]["lines"]:
        if not isinstance(row, dict):
            raise ValueError("malformed manifest line")
        key = contract.line_key(row.get("sku"), row.get("lot"))
        if key in remaining:
            raise ValueError("duplicate manifest line")
        remaining[key] = integer(row.get("units"), "manifest units", floor=1)
    for receipt in data["receipts"]:
        if not isinstance(receipt, dict):
            raise ValueError("malformed receipt")
        for field in _RESOLUTIONS:
            mapping = receipt.get(field)
            if mapping is None:
                continue  # absent resolution means zero units
            if not isinstance(mapping, dict):
                raise ValueError(f"{field} must be a line-key mapping")
            for key, units in mapping.items():
                line = _line(key, "receipt line key")
                if line not in remaining:
                    raise ValueError("receipt references unknown line key")
                remaining[line] -= integer(units, f"{field} units", floor=0)
    if any(units < 0 for units in remaining.values()):
        raise ValueError("receipt resolutions exceed manifest units")
    return remaining


def _resolutions(command, allowed) -> dict[str, dict[str, int]]:
    out = {}
    for field in _RESOLUTIONS:
        mapping = command.get(field)
        if mapping is None:
            mapping = {}  # callers may omit or pass None for unused resolutions
        if not isinstance(mapping, dict):
            raise ValueError(f"{field} must be a line-key mapping")
        normalized = {}
        for key, units in mapping.items():
            line = _line(key, f"{field} line key")
            if line not in allowed:
                raise ValueError(f"unknown line key {line!r}")
            normalized[line] = integer(units, f"{field} units", floor=0)
        out[field] = normalized
    return out


def _check_event_order(at, earlier, label) -> None:
    when = datetime.fromisoformat(_utc_iso(at, "at"))
    previous = datetime.fromisoformat(_utc_iso(earlier, label))
    if when < previous:
        raise _Rejected(f"timestamp {when.isoformat()} is earlier than {label} {previous.isoformat()}")


def _check_sell_by(data, at) -> None:
    limit = data["manifest"].get("sell_by")
    if limit is None:
        return
    when, deadline = _utc_iso(at, "at"), _utc_iso(limit, "sell_by")
    if when > deadline:
        raise _Rejected(f"timestamp {when} is later than sell_by {deadline}")


def _receipt(data, cmd):
    """Validate receive evidence before any state check, so identity replays win.

    An identical ``receipt_id`` under a new ``command_id`` is a no-op: the host
    must never credit the destination twice for one physical receipt.
    """
    if cmd["kind"] != "receive":
        return None
    receipt_id = contract.identifier(cmd.get("receipt_id"), "receipt ID")
    before = _remaining(data)
    resolutions = _resolutions(cmd, set(before))
    evidence = {"command_id": cmd["command_id"], "receipt_id": receipt_id,
                "at": cmd["at"], "actor": cmd["actor"], **resolutions}
    # Identity is checked first: an identical replay must not be charged
    # against the remaining units a second time.
    for prior in data["receipts"]:
        if prior.get("receipt_id") == receipt_id:
            if any(prior.get(field) != evidence[field]
                   for field in ("at", "actor", *_RESOLUTIONS)):
                raise _Rejected(f"receipt ID {receipt_id} is bound to different evidence")
            return _NOOP
    totals: dict[str, int] = {}
    for field in _RESOLUTIONS:
        for line, units in resolutions[field].items():
            totals[line] = totals.get(line, 0) + units
    for line, units in totals.items():
        if units > before[line]:
            raise _Rejected(f"resolution for {line} exceeds units still in transit")
    return evidence


def _hold(out, cmd) -> None:
    ref = contract.identifier(cmd.get("hold_ref"), "hold reference")
    if out["held"]:
        raise _Rejected("shipment is already held")
    out["held"], out["hold_ref"] = True, ref


def _release(out, cmd) -> None:
    ref = contract.identifier(cmd.get("hold_ref"), "hold reference")
    if not out["held"]:
        raise _Rejected("shipment is not held")
    if ref != out["hold_ref"]:
        raise _Rejected("release hold_ref does not match the active hold")
    out["held"], out["hold_ref"] = False, None


def _dispatch(out, cmd) -> None:
    if out["status"] != "reserved":
        raise _Rejected("dispatch requires a reserved shipment")
    if out["held"]:
        raise _Rejected("cannot dispatch a held shipment")
    _check_event_order(cmd["at"], out["manifest"]["created_at"], "created_at")
    _check_sell_by(out, cmd["at"])
    out["status"] = "in_transit"
    out["dispatch"] = {"command_id": cmd["command_id"], "at": cmd["at"],
                       "actor": cmd["actor"]}


def _receive(out, cmd, evidence) -> None:
    if out["status"] not in ("in_transit", "receiving"):
        raise _Rejected("receive requires an in-transit or receiving shipment")
    if out["held"]:
        raise _Rejected("cannot receive a held shipment")
    _check_event_order(cmd["at"], out["dispatch"]["at"], "dispatch")
    _check_sell_by(out, cmd["at"])
    out["receipts"].append(evidence)
    # Every line resolved by exactly one of accepted, damaged or lost.
    out["status"] = "closed" if all(units == 0 for units in _remaining(out).values()) else "receiving"


def _cancel(out, cmd) -> None:
    if out["status"] != "reserved":
        raise _Rejected("cancel requires a reserved shipment")
    reason = nonempty(cmd.get("reason"), "cancellation reason")
    out["status"] = "cancelled"
    out["cancellation"] = {"command_id": cmd["command_id"], "at": cmd["at"],
                           "actor": cmd["actor"], "reason": reason}


def _transition(out, cmd, evidence) -> None:
    # Terminal states are immutable; the rejection is both a malformed command
    # and an evidence conflict. Replay checks in ``apply`` still take precedence.
    if out["status"] in contract.TERMINAL_STATES:
        raise _Rejected(f"shipment is {out['status']}; no further commands are accepted")
    kind = cmd["kind"]
    if kind == "hold":
        _hold(out, cmd)
    elif kind == "release":
        _release(out, cmd)
    elif kind == "dispatch":
        _dispatch(out, cmd)
    elif kind == "receive":
        _receive(out, cmd, evidence)
    else:
        _cancel(out, cmd)


def apply(data, command) -> dict:
    """Return the next record, or ``data`` itself for an idempotent replay.

    ``command`` must already be normalized (command_id, kind, ISO ``at``,
    actor and the kind-specific fields). No argument is mutated; the caller
    compares revisions and writes only when the returned object differs.
    """
    _check_record(data)
    cmd = _normalize(command)
    command_id = cmd["command_id"]
    if command_id in data["commands"]:
        if data["commands"][command_id] == cmd:
            return data
        raise _Rejected(f"command ID {command_id} is bound to different content")
    evidence = _receipt(data, cmd)
    if evidence is _NOOP:
        return data
    out = copy.deepcopy(data)
    _transition(out, cmd, evidence)
    out["history"].append({"command_id": command_id, "kind": cmd["kind"],
                           "at": cmd["at"], "actor": cmd["actor"]})
    out["commands"][command_id] = cmd
    return out
