"""Pure durable-record lifecycle for the pickup substitution workflow.

This module owns exactly the seed and transition functions for the durable
``sdk.substitutions`` record. It never touches storage, pricing, payment or
inventory: callers (and the eventual ``Coordinator``) own capabilities,
durability and side effects. Every transition builds a new record and leaves
the argument untouched, so the same record can be replayed on other machines.

The authoritative record shape and command vocabulary live in
``..substitutions.contract``; this module only implements them.
"""
from __future__ import annotations

from datetime import datetime

from . import contract
from ..supply.validate import integer, nonempty

__all__ = ["create_data", "apply"]

KINDS = frozenset({"propose", "approve", "pick", "charge", "reject",
                   "unavailable"})

# ``kind`` -> the only status from which that command is valid.
_TRANSITIONS = {
    "propose": "draft",
    "approve": "proposed",
    "pick": "approved",
    "charge": "picked",
    "reject": "proposed",
    "unavailable": "draft",
}


def _canonical_evidence(value, label):
    """Return contract-canonical allergen evidence from a caller mapping."""
    if type(value) is not dict:
        raise ValueError(f"{label} must be a mapping")
    return contract.evidence(
        contains=value.get("contains", ()),
        may_contain=value.get("may_contain", ()),
        # ``complete`` is read without a default: a missing key fails closed
        # rather than being silently recorded as complete evidence.
        complete=value.get("complete"),
    )


def _normalize_at(value):
    """Normalize a command timestamp to an ISO UTC string.

    ``contract`` documents ``at`` as ISO UTC text on normalized commands; a
    timezone-aware ``datetime`` is also accepted for caller convenience and
    reduced through ``contract.iso``. A plain string is trusted to already be
    ISO UTC text (the integrator-owned contract says callers pass normalized
    commands), so replays compare the exact same bytes they stored.
    """
    if isinstance(value, datetime):
        return contract.iso(value, "command at")
    if isinstance(value, str):
        return nonempty(value, "command at")
    raise ValueError("command at must be a timezone-aware datetime or ISO string")


def _normalize_candidate(value):
    if type(value) is not dict:
        raise ValueError("candidate must be a mapping")
    return {
        "sku": contract.identifier(value.get("sku"), "candidate SKU"),
        "units": integer(value.get("units"), "candidate units", floor=1),
        "price_cents": integer(value.get("price_cents"),
                               "candidate price cents"),
        "evidence": _canonical_evidence(value.get("evidence"),
                                        "candidate evidence"),
    }


def _normalize_safety(value):
    if type(value) is not dict:
        raise ValueError("safety must be a mapping")
    proposable = value.get("proposable")
    if type(proposable) is not bool:
        raise ValueError("safety.proposable must be true or false")
    reasons = value.get("reasons")
    if not isinstance(reasons, list) or not all(
            isinstance(reason, str) for reason in reasons):
        raise ValueError("safety.reasons must be a list of strings")
    differences = value.get("differences")
    if type(differences) is not dict:
        raise ValueError("safety.differences must be a mapping")
    return {
        "proposable": proposable,
        "reasons": list(reasons),
        "differences": dict(differences),
    }


def _normalize_command(command):
    """Validate a caller command and return its canonical stored form."""
    if type(command) is not dict:
        raise ValueError("command must be a mapping")
    kind = command.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(f"command kind must be one of {sorted(KINDS)!r}")
    normalized = {
        "command_id": contract.identifier(command.get("command_id"),
                                          "command ID"),
        "kind": kind,
        "at": _normalize_at(command.get("at")),
        "actor": nonempty(command.get("actor"), "actor"),
    }
    if kind == "propose":
        normalized["candidate"] = _normalize_candidate(command.get("candidate"))
        normalized["safety"] = _normalize_safety(command.get("safety"))
    elif kind == "pick":
        normalized["picked_units"] = integer(command.get("picked_units"),
                                             "picked units", floor=1)
    elif kind == "charge":
        normalized["charged_cents"] = integer(command.get("charged_cents"),
                                              "charged cents")
        normalized["reference"] = nonempty(command.get("reference"),
                                           "reference")
    elif kind in {"reject", "unavailable"}:
        normalized["reason"] = nonempty(command.get("reason"), "reason")
    return normalized


def create_data(*, store_id, order_id, line_id, ordered_sku, ordered_units,
                ordered_evidence, requested_units, opt_in, avoidance_codes=(),
                allowed_skus, max_price_cents=None, created_at) -> dict:
    """Seed a new ``draft`` substitution record.

    Caller obligations: ``allowed_skus`` is a nonempty sequence of identifiers
    and the caller guarantees the ordered line, requested quantities, opt-in
    flag and price ceiling come from the authoritative order (this module only
    validates their shapes, not their provenance).
    """
    store_id = contract.identifier(store_id, "store ID")
    order_id = contract.identifier(order_id, "order ID")
    line_id = contract.identifier(line_id, "line ID")
    ordered_sku = contract.identifier(ordered_sku, "ordered SKU")
    ordered_units = integer(ordered_units, "ordered units", floor=1)
    requested_units = integer(requested_units, "requested units", floor=1)
    if requested_units > ordered_units:
        raise ValueError("requested units must not exceed ordered units")
    if type(opt_in) is not bool:
        raise ValueError("opt_in must be true or false")

    if isinstance(allowed_skus, (str, bytes)):
        raise ValueError("allowed SKUs must be a sequence, not a string")
    try:
        items = list(allowed_skus)
    except TypeError:
        raise ValueError("allowed SKUs must be a sequence") from None
    allowed = sorted({contract.identifier(sku, "allowed SKU") for sku in items})
    if not allowed:
        raise ValueError("allowed SKUs must not be empty")

    if max_price_cents is not None:
        max_price_cents = integer(max_price_cents, "max price cents")
    avoidance_codes = contract.avoidance(avoidance_codes)
    created_at = contract.iso(created_at, "created at")

    return {
        "store_id": store_id,
        "order_id": order_id,
        "line_id": line_id,
        "ordered": {
            "sku": ordered_sku,
            "units": ordered_units,
            "evidence": _canonical_evidence(ordered_evidence,
                                            "ordered evidence"),
        },
        "request": {
            "requested_units": requested_units,
            "opt_in": opt_in,
            "avoidance_codes": avoidance_codes,
            "allowed_skus": allowed,
            "max_price_cents": max_price_cents,
            "created_at": created_at,
        },
        "candidate": None,
        "safety": None,
        "approval": None,
        "pick": None,
        "charge": None,
        "rejection": None,
        "unavailable": None,
        "history": [],
        "commands": {},
        "status": "draft",
    }


def apply(data, command) -> dict:
    """Apply one normalized command, returning a new record (or ``data``).

    Replaying a known ``command_id`` with identical canonical content is a
    no-op; reusing the ID with different content is an evidence/identity
    conflict and raises ``contract.Conflict``.
    """
    normalized = _normalize_command(command)
    command_id = normalized["command_id"]

    if type(data) is not dict:
        raise ValueError("data must be a mapping")
    status = data.get("status")
    if status not in contract.STATES:
        raise ValueError(f"unknown status {status!r}")
    commands = data.get("commands")
    if type(commands) is not dict:
        raise ValueError("commands must be a mapping")
    history = data.get("history")
    if not isinstance(history, list):
        raise ValueError("history must be a list")

    if command_id in commands:
        if commands[command_id] == normalized:
            return data
        raise contract.Conflict(
            f"command {command_id!r} reused with different content")

    kind = normalized["kind"]
    expected = _TRANSITIONS[kind]
    if status != expected:
        # A wrong-state command is a caller mistake, not an evidence or
        # identity conflict, so it is a ``ValueError``. This includes commands
        # aimed at terminal records (``charged``, ``rejected``,
        # ``unavailable``): those statuses are never the source of a
        # transition, so the generic check rejects them before any write.
        raise ValueError(
            f"{kind!r} requires status {expected!r}, not {status!r}")

    new_data = dict(data)
    entry = {"command_id": command_id, "kind": kind, "at": normalized["at"],
             "actor": normalized["actor"]}
    new_data["history"] = history + [entry]
    new_commands = dict(commands)
    new_commands[command_id] = normalized
    new_data["commands"] = new_commands

    if kind == "propose":
        request = data.get("request")
        ordered = data.get("ordered")
        if type(request) is not dict or type(ordered) is not dict:
            raise ValueError("record must contain ordered and request mappings")
        if request.get("opt_in") is not True:
            raise ValueError("propose requires the customer to have opted in")
        candidate = normalized["candidate"]
        if candidate["sku"] == ordered["sku"]:
            raise ValueError("a substitute candidate must differ from the "
                             "ordered SKU")
        if candidate["sku"] not in request.get("allowed_skus", []):
            raise ValueError("candidate SKU is not in the customer's allowed "
                             "SKUs")
        if candidate["units"] != request.get("requested_units"):
            raise ValueError("candidate units must equal the requested units")
        max_price = request.get("max_price_cents")
        if max_price is not None and candidate["price_cents"] > max_price:
            raise ValueError("candidate price exceeds the customer's maximum")
        safety = normalized["safety"]
        if not safety["proposable"]:
            raise ValueError("safety does not allow this proposal")
        # ``reasons`` and ``differences`` were already required to be present
        # (and well-formed) by ``_normalize_safety``; a proposable verdict may
        # legitimately carry an empty ``reasons`` list.
        new_data["candidate"] = candidate
        new_data["safety"] = safety
        new_data["status"] = "proposed"
    elif kind == "approve":
        new_data["approval"] = {"command_id": command_id,
                                "at": normalized["at"],
                                "actor": normalized["actor"]}
        new_data["status"] = "approved"
    elif kind == "pick":
        candidate = data.get("candidate")
        if type(candidate) is not dict:
            raise ValueError("record must contain a candidate")
        if normalized["picked_units"] != candidate["units"]:
            raise ValueError("picked units must equal the candidate units")
        new_data["pick"] = {"command_id": command_id, "at": normalized["at"],
                            "actor": normalized["actor"],
                            "picked_units": normalized["picked_units"]}
        new_data["status"] = "picked"
    elif kind == "charge":
        candidate = data.get("candidate")
        if type(candidate) is not dict:
            raise ValueError("record must contain a candidate")
        expected_charge = candidate["price_cents"] * candidate["units"]
        if normalized["charged_cents"] != expected_charge:
            raise ValueError("charged cents must equal the candidate price "
                             "times units")
        new_data["charge"] = {"command_id": command_id,
                              "at": normalized["at"],
                              "actor": normalized["actor"],
                              "charged_cents": normalized["charged_cents"],
                              "reference": normalized["reference"]}
        new_data["status"] = "charged"
    elif kind == "reject":
        new_data["rejection"] = {"command_id": command_id,
                                 "at": normalized["at"],
                                 "actor": normalized["actor"],
                                 "reason": normalized["reason"]}
        new_data["status"] = "rejected"
    elif kind == "unavailable":
        new_data["unavailable"] = {"command_id": command_id,
                                   "at": normalized["at"],
                                   "actor": normalized["actor"],
                                   "reason": normalized["reason"]}
        new_data["status"] = "unavailable"

    return new_data
