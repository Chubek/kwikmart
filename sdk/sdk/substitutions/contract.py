"""Integrator-owned v1 contract for the pickup substitution workflow.

This module is the shared typed contract for the eight-worker slice. Workers
must read it and must not edit it. It is deliberately stdlib-only and free of
storage, payment or inventory writes: the host owns stock, pricing and the
customer's order; this SDK records substitution evidence and idempotent
requests.

Durable record shape (one KV record per substitution request, key
``<store_id>/<order_id>/<line_id>``)::

    {
      "store_id": str, "order_id": str, "line_id": str,
      "ordered": {"sku": str, "units": int, "evidence": allergen-evidence},
      "request": {
        "requested_units": int, "opt_in": bool,
        "avoidance_codes": [str], "allowed_skus": [str],
        "max_price_cents": int | None, "created_at": ISO,
      },
      "candidate": None | {"sku": str, "units": int, "price_cents": int,
                           "evidence": allergen-evidence},
      "safety": None | {"proposable": bool, "reasons": [str],
                        "differences": {"added", "removed", "changed", "unknown"}},
      "status": "draft" | "proposed" | "approved" | "picked" | "charged"
                | "rejected" | "unavailable",
      "approval": None | {"command_id", "at", "actor"},
      "pick": None | {"command_id", "at", "actor", "picked_units"},
      "charge": None | {"command_id", "at", "actor", "charged_cents",
                        "reference"},
      "rejection": None | {"command_id", "at", "actor", "reason"},
      "unavailable": None | {"command_id", "at", "actor", "reason"},
      "history": [{"command_id", "kind", "at", "actor"}, ...],
      "commands": {command_id: normalized command dict},
    }

An ``allergen-evidence`` value is ``{"contains": [str], "may_contain": [str],
"complete": bool}`` with canonical, sorted, deduplicated codes; the two sets
are disjoint. Codes come from one caller-controlled vocabulary; nothing is
inferred from product names, categories or free text.

Normalized command dicts passed to ``lifecycle.apply`` always contain
``command_id``, ``kind``, ``at`` (ISO UTC) and ``actor``. Kind-specific fields:
``candidate`` and ``safety`` (propose), ``picked_units`` (pick),
``charged_cents`` and ``reference`` (charge), ``reason`` (reject and
unavailable). Replaying an identical command
ID is a no-op; reusing an ID with different content raises ``Conflict``.

Module APIs (authoritative):
    safety.compare(*, ordered_evidence, candidate_evidence,
                   avoidance_codes=()) -> dict           # pure allergen gate
    suggest.suggest(*, ordered_sku, candidates, allowed_skus, requested_units,
                    avoidance_codes, evidence_by_sku, customer_opt_in,
                    ordered_evidence, max_price_cents=None) -> dict | None
    lifecycle.create_data(...) -> dict                   # durable record seed
    lifecycle.apply(data, command) -> dict               # pure, replay-aware
    Coordinator(adapter) in ``sdk.substitutions`` owns every durable mutation.

Capabilities are checked by the ``Coordinator``, never by pure modules.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
import hashlib
import json
from typing import Any
from unicodedata import normalize

from ..storage.kwikmart_storage import Model, Record
from ..supply.validate import integer, nonempty, timestamp

__all__ = [
    "CapabilityError", "Conflict", "Observation", "SPACE", "STATES",
    "TERMINAL_STATES", "identifier", "iso", "digest", "allergen_code",
    "evidence", "avoidance", "request_key", "store_prefix", "require",
    "Model", "Record",
]

SPACE = "kwikmart.substitutions.v1"
STATES = frozenset({
    "draft", "proposed", "approved", "picked", "charged", "rejected",
    "unavailable",
})
TERMINAL_STATES = frozenset({"charged", "rejected", "unavailable"})


class CapabilityError(Exception):
    """A trusted host did not grant the requested operation."""


class Conflict(Exception):
    """A command or request no longer matches the stored evidence."""


@dataclass(frozen=True)
class Observation:
    revision: int
    data: dict[str, Any]

    @property
    def status(self) -> str:
        return self.data["status"]


def require(grants, capability: str) -> None:
    if isinstance(grants, str) or capability not in grants:
        raise CapabilityError(f"requires {capability}")


def identifier(value, label: str) -> str:
    """A nonempty, slash-free identifier usable inside a storage key."""
    value = nonempty(value, label)
    if "/" in value or "\0" in value:
        raise ValueError(f"{label} must not contain a slash or NUL")
    return value


def iso(value, label: str) -> str:
    # Canonical UTC text: a digest must not depend on the host's local
    # timezone, since evidence is replayed on other machines.
    return timestamp(value, label).astimezone(timezone.utc).isoformat()


def digest(value) -> str:
    return "su-" + hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()[:32]


def allergen_code(code) -> str:
    return normalize("NFKC", nonempty(code, "allergen code")).casefold()


def evidence(contains=(), may_contain=(), complete=True) -> dict[str, Any]:
    """Canonical allergen evidence: sorted, deduplicated, casefolded codes.

    ``contains`` and ``may_contain`` must be disjoint; an ingredient cannot be
    both a declared containment and a declared cross-contact risk.
    """
    if type(complete) is not bool:
        raise ValueError("complete must be true or false")
    contains = sorted({allergen_code(code) for code in contains})
    may_contain = sorted({allergen_code(code) for code in may_contain})
    overlap = set(contains) & set(may_contain)
    if overlap:
        raise ValueError("an allergen cannot be both contains and may_contain")
    return {"contains": contains, "may_contain": may_contain, "complete": complete}


def avoidance(codes=()) -> list[str]:
    """Canonical, sorted, deduplicated customer avoidance codes."""
    if isinstance(codes, str):
        raise ValueError("avoidance codes must be a sequence, not a string")
    return sorted({allergen_code(code) for code in codes})


def request_key(store_id, order_id, line_id) -> str:
    return "/".join((
        identifier(store_id, "store ID"),
        identifier(order_id, "order ID"),
        identifier(line_id, "line ID"),
    ))


def store_prefix(store_id) -> str:
    return identifier(store_id, "store ID") + "/"
