"""Integrator-owned v1 contract for the inter-store shipment workflow.

This module is the shared typed contract for the eight-worker slice. Workers
must read it and must not edit it. It is deliberately stdlib-only and free of
storage or inventory writes: the host owns physical stock at both stores.

Durable record shape (one KV record per shipment, key ``<source>/<shipment_id>``)::

    {
      "shipment_id": str, "source": str, "destination": str,
      "manifest": {"lines": [{"sku", "lot", "units"}, ...],
                   "carrier_ref": str, "created_at": ISO, "sell_by": ISO | None,
                   "digest": "sh-" + 32 hex},
      "status": "reserved" | "in_transit" | "receiving" | "closed" | "cancelled",
      "held": bool, "hold_ref": str | None,
      "dispatch": None | {"command_id", "at", "actor"},
      "receipts": [{"command_id", "receipt_id", "at", "actor", "accepted",
                    "damaged", "lost"}, ...],
      "cancellation": None | {"command_id", "at", "actor", "reason"},
      "history": [{"command_id", "kind", "at", "actor"}, ...],
      "commands": {command_id: normalized command dict},
    }

``accepted``, ``damaged`` and ``lost`` are ``{line_key: units}`` mappings where
``line_key = f"{sku}/{lot}"``. A line's units are resolved by exactly one of
accepted, in transit, damaged, lost, or a cancelled reservation.

Normalized command dicts passed to ``lifecycle.apply`` always contain
``command_id``, ``kind``, ``at`` (ISO UTC) and ``actor``; the kind-specific
fields are: ``hold_ref`` (hold/release), ``receipt_id``, ``accepted``,
``damaged``, ``lost`` (receive), ``reason`` (cancel). Replaying an identical
command ID is a no-op; reusing an ID with different content raises ``Conflict``.

Module APIs (authoritative):
    lifecycle.create_data(shipment_id, source, destination, *, lines,
                          carrier_ref, created_at, sell_by=None) -> dict
    lifecycle.apply(data, command) -> dict          # pure, replay-aware
    reconcile.reconcile(data) -> dict               # pure totals + balanced
    reconcile.remaining(data) -> dict[str, int]     # pure in-transit by line
    suggest.suggest(*, source, destination, sku, lot, physical_units,
                    available_units, destination_demand, destination_capacity,
                    outstanding_replenishment, in_transit_units,
                    travel_cost_cents, departure, travel_seconds, sell_by,
                    requested_units=None) -> dict | None
    Coordinator(adapter) in ``sdk.shipments`` owns every durable mutation.

Capabilities are checked by the ``Coordinator``, never by pure modules.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
import hashlib
import json
from typing import Any

from ..storage.kwikmart_storage import Model, Record
from ..supply.validate import integer, nonempty, timestamp

__all__ = [
    "CapabilityError", "Conflict", "Observation", "SPACE", "STATES", "TERMINAL_STATES",
    "identifier", "iso", "line_key", "manifest", "digest", "normalize_lines",
    "shipment_key", "store_prefix", "require", "Model", "Record",
]

SPACE = "kwikmart.shipments.v1"
STATES = frozenset({"reserved", "in_transit", "receiving", "closed", "cancelled"})
TERMINAL_STATES = frozenset({"closed", "cancelled"})


class CapabilityError(Exception):
    """A trusted host did not grant the requested operation."""


class Conflict(Exception):
    """A command or manifest no longer matches the stored evidence."""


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
    # Canonical UTC text: a manifest digest must not depend on the host's
    # local timezone, since evidence is replayed on other machines.
    return timestamp(value, label).astimezone(timezone.utc).isoformat()


def line_key(sku, lot) -> str:
    return f"{identifier(sku, 'SKU')}/{identifier(lot, 'lot ID')}"


def digest(value) -> str:
    return "sh-" + hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()[:32]


def normalize_lines(lines) -> list[dict[str, Any]]:
    """Canonical, duplicate-free, sorted manifest lines."""
    if not isinstance(lines, (list, tuple)) or not lines:
        raise ValueError("manifest requires at least one line")
    seen, result = set(), []
    for line in lines:
        if isinstance(line, dict):
            sku, lot, units = line.get("sku"), line.get("lot"), line.get("units")
        elif isinstance(line, (tuple, list)) and len(line) == 3:
            sku, lot, units = line
        else:
            raise ValueError("each line needs sku, lot and units")
        key = line_key(sku, lot)
        if key in seen:
            raise ValueError("duplicate SKU/lot line in manifest")
        seen.add(key)
        result.append({"sku": sku, "lot": lot,
                       "units": integer(units, "line units", floor=1)})
    return sorted(result, key=lambda row: (row["sku"], row["lot"]))


def manifest(*, shipment_id, source, destination, lines, carrier_ref,
             created_at, sell_by=None) -> dict[str, Any]:
    content = {
        "shipment_id": identifier(shipment_id, "shipment ID"),
        "source": identifier(source, "source store ID"),
        "destination": identifier(destination, "destination store ID"),
        "lines": normalize_lines(lines),
        "carrier_ref": identifier(carrier_ref, "carrier reference"),
        "created_at": iso(created_at, "created_at"),
        "sell_by": None if sell_by is None else iso(sell_by, "sell_by"),
    }
    if content["source"] == content["destination"]:
        raise ValueError("source and destination must differ")
    content["digest"] = digest({k: v for k, v in content.items() if k != "digest"})
    return content


def shipment_key(shipment_id, source) -> str:
    return f"{identifier(source, 'source store ID')}/{identifier(shipment_id, 'shipment ID')}"


def store_prefix(source) -> str:
    return identifier(source, "source store ID") + "/"
