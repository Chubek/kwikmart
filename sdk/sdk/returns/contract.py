"""Shared v1 contract for receipt-linked returns and deposit refunds.

One KV record per authoritative ``<store_id>/<sale_id>`` keeps all lines
and cases under one compare-and-set. The trusted host supplies captured
payment and historical refundable per-unit allocations in integer minor
units (including applicable discounts and tax). This slice handles only
positive, uniform per-unit amounts on one original tender per sale. It
records evidence and intents, never calls a provider or posts inventory.

Canonical sale record (all properties required)::

    {
      "store_id": str, "sale_id": str,
      "sale": {"receipt_id": str, "tender_id": str, "currency": str,
               "captured_minor": int, "sold_at": ISO,
               "lines": {line_id: line}},
      "cases": {return_id: case},
      "commands": {command_id: normalized_command},
      "history": [command_id, ...],
    }

``line`` has ``sku``, ``kind`` (``merchandise`` or ``deposit``), ``sold_units``,
``unit_refund_minor``, and ``prior_refunded_units``. At registration ``lines``
is a nonempty list/tuple of mappings with an additional ``line_id`` field;
``prior_refunded_units`` is optional and defaults to zero. Reject duplicate
line IDs, nonpositive units/amount, prior units above sold units, and a sum
of sold units times per-unit amounts above ``captured_minor``. Store only
canonical fields and reject unknown input fields. A deposit uses its own
line, distinct from any associated merchandise line.

A ``case`` has ``line_id``, ``requested_units``, ``status``, and the slots
``inspection``, ``intent``, ``resolution`` and ``cancellation`` (initially
None). Request metadata is in ``commands``/``history``. Slots store:

- inspection: ``{accepted_units, restock_units, actor, at}``.
- intent: ``{attempt_id, tender_id, currency, amount_minor, actor, at}``.
- resolution: ``{outcome, provider_reference, actor, at}``. The same attempt
  ID must be supplied for every outcome; unknown may omit its reference
  (use None). A confirmed/declined outcome requires a reference. A confirmed
  reference cannot also confirm another case in the same sale; the host and
  provider own reference and idempotency guarantees beyond that sale.
- cancellation: ``{reason, actor, at}``.

Transitions (only these are legal):

- ``request(line_id, requested_units)`` creates a new ``requested`` case and
  reserves its units. An existing return ID cannot be reused.
- ``inspect(accepted_units, restock_units)``: requested -> inspected if
  accepted > 0 else rejected; both nonnegative, restock <= accepted <=
  requested. Restock units for deposit lines must be zero. Unaccepted units
  are immediately reusable. Inspection is evidence, not a restock posting.
- ``approve()``: inspected -> approved; approver must differ from inspector.
  Record intent linked to original tender and currency, using inspected
  accepted units times the historical per-unit amount. Derive ``attempt_id``
  via ``attempt_id(store_id, sale_id, return_id)``; never accept an arbitrary
  amount, tender or attempt ID for approval.
- ``resolve(attempt_id, outcome, provider_reference=None)``: approved or
  unknown -> unknown, refunded (``confirmed``) or declined (``declined``).
  Unknown retains units; a definitive decline releases them. No replacement
  intent or cancellation after approval. Repeated unknown observations are
  allowed under new command IDs and retained in command history.
- ``cancel(reason)``: requested or inspected -> cancelled, releasing units.

Requested units count against entitlement while requested. Accepted units
count while inspected, approved, unknown or refunded; no units count for
other states. Imported prior refunded units always count. A return must fit
the remaining units on its original line; positive historical allocation and
the registered capture ceiling then imply aggregate value never exceeds the
capture. No freshness/reconciliation with external refunds is implied.

Authoritative APIs:

- ``entitlement.sale_data`` takes the same keyword arguments as ``register``
  below, excluding grants, and returns the initial record.
- ``entitlement.remaining_units(data, line_id) -> int`` returns available
  units not already refunded or reserved; reject an unknown line.
- ``entitlement.refund_minor(data, line_id, units) -> int`` prices a positive
  quantity up to sold units (does not reserve/check remaining); use the
  existing ``supply.fulfillment.draft_deposit_refund`` for deposit arithmetic.
- ``lifecycle.normalize(command) -> dict`` accepts a dict with exactly
  ``command_id, kind, return_id, actor, at`` plus the kind-specific fields
  above; optional resolve reference defaults to None. Validate IDs, counts,
  enums, reason and aware datetime; normalize ``at`` to UTC ISO text.
- ``lifecycle.is_replay(data, normalized) -> bool`` returns True for an
  equal stored command; raise Conflict for mismatched content under the same
  ID. ``lifecycle.apply(data, normalized) -> dict`` never mutates its inputs,
  returns original data on replay and records successful commands only.
  Use ValueError for invalid inputs, over-entitlement or illegal transitions.
- ``Coordinator(adapter)`` exposes ``register``, ``get`` and ``command``.
  ``register(*, store_id, sale_id, receipt_id, tender_id, currency,
  captured_minor, sold_at, lines, grants=())`` forwards identical data args to
  ``entitlement.sale_data``. Same immutable seed returns current record even
  after progress; changed seed under same key conflicts. ``get(*, store_id,
  sale_id, grants=())`` returns Observation or None. ``command(kind, *,
  store_id, sale_id, return_id, command_id, actor, at, expected_revision,
  grants=(), **fields)`` returns Observation. Require the exact operation
  grant before storage access (``returns.register``, ``returns.read`` or
  ``returns.<kind>``). For commands: normalize, check known replay before CAS
  (returns current record, no write, even on stale revision), then require
  positive matching revision for a new command. Write with Storage CAS and
  map storage Conflict to contract Conflict; after a CAS conflict, reread to
  accept an identical concurrent committed replay. Absent sale is ValueError.

The host authenticates the actor/store, grants capabilities, supplies the
canonical sale and verified provider results, reconciles unknown effects by
attempt ID, and authorizes any stock posting independently. IDs are opaque and
must not contain payment credentials or customer personal data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from hashlib import sha256
import re
from typing import Any

from ..supply.validate import nonempty, timestamp

SPACE = "kwikmart.returns.v1"
KINDS = frozenset({"request", "inspect", "approve", "resolve", "cancel"})
LINE_KINDS = frozenset({"merchandise", "deposit"})
OUTCOMES = frozenset({"confirmed", "declined", "unknown"})
TERMINAL_STATES = frozenset({"rejected", "refunded", "declined", "cancelled"})


class CapabilityError(Exception):
    """The trusted host did not grant the requested operation."""


class Conflict(Exception):
    """The command, sale or expected revision conflicts with stored evidence."""


@dataclass(frozen=True)
class Observation:
    revision: int
    data: dict[str, Any]


def require(grants, capability: str) -> None:
    try:
        granted = not isinstance(grants, (str, bytes)) and capability in grants
    except TypeError:
        granted = False
    if not granted:
        raise CapabilityError(f"requires {capability}")


def identifier(value, label: str) -> str:
    # Validate the underlying text, not overridable methods on a str subclass.
    if isinstance(value, str):
        value = str.__str__(value)
    value = nonempty(value, label)
    if "/" in value or any(not char.isprintable() for char in value):
        raise ValueError(f"{label} must be printable and must not contain a slash")
    return value


def iso(value, label: str) -> str:
    value = timestamp(value, label)
    try:
        return value.astimezone(timezone.utc).isoformat()
    except OverflowError as error:
        raise ValueError(f"{label} is outside the supported UTC range") from error


def currency_code(value) -> str:
    """Require a three-letter uppercase code; the host verifies its currency."""
    if not isinstance(value, str) or re.fullmatch(r"[A-Z]{3}", value) is None:
        raise ValueError("currency must be a three-letter uppercase code")
    return str.__str__(value)


def sale_key(store_id, sale_id) -> str:
    return f"{identifier(store_id, 'store ID')}/{identifier(sale_id, 'sale ID')}"


def attempt_id(store_id, sale_id, return_id) -> str:
    key = f"{sale_key(store_id, sale_id)}/{identifier(return_id, 'return ID')}"
    return "rf-" + sha256(key.encode("utf-8")).hexdigest()
