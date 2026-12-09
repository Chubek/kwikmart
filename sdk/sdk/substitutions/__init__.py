"""Pickup substitution evidence and idempotent command requests.

The host owns the customer's order, stock, pricing and payment; this SDK
stores substitution evidence and idempotent requests. ``propose`` and every
other command record what the host must reconcile, not a stock mutation: a
candidate never silently changes receipt price, payment authorization, lot
or stock state, and ``propose`` never writes an inventory balance or changes
a receipt price.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from . import contract, lifecycle, safety, suggest
from .contract import CapabilityError, Conflict, Observation

__all__ = [
    "CapabilityError", "Conflict", "Observation", "safety", "suggest", "Coordinator",
]

_CAPABILITIES = {
    "propose": "substitutions.propose",
    "approve": "substitutions.approve",
    "pick": "substitutions.pick",
    "charge": "substitutions.charge",
    "reject": "substitutions.reject",
    "unavailable": "substitutions.unavailable",
}


def _view(record: Record) -> Observation:
    return Observation(record.revision, record.value)


def _utc_iso(value, label: str) -> str:
    """Validate through the contract, then store a canonical UTC ISO timestamp."""
    text = value[:-1] + "+00:00" if isinstance(value, str) and value.endswith("Z") else value
    if isinstance(text, datetime):
        text = contract.iso(text, label)
    if not isinstance(text, str):
        raise ValueError(f"{label} must be a timezone-aware datetime or ISO timestamp")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO UTC timestamp") from error
    if parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a UTC offset")
    return parsed.astimezone(timezone.utc).isoformat()


class Coordinator:
    """Persist substitution evidence in the Storage SDK.

    Capabilities are checked here, never in the pure modules. The host owns
    the order, stock, pricing and payment; this class records evidence and
    idempotent requests only.
    """

    def __init__(self, adapter):
        self._substitutions = Store(adapter, Model.KV, contract.SPACE)

    def _record(self, key: str) -> Record:
        record = self._substitutions.get(key)
        if record is None:
            raise ValueError("substitution request is not registered")
        return record

    def open(self, *, store_id, order_id, line_id, ordered_sku, ordered_units,
             ordered_evidence, requested_units, opt_in, avoidance_codes=(),
             allowed_skus, max_price_cents=None, created_at, grants=()) -> Observation:
        """Register a substitution request's immutable seed (idempotent by record)."""
        contract.require(grants, "substitutions.create")
        key = contract.request_key(store_id, order_id, line_id)
        data = lifecycle.create_data(
            store_id=store_id, order_id=order_id, line_id=line_id,
            ordered_sku=ordered_sku, ordered_units=ordered_units,
            ordered_evidence=ordered_evidence, requested_units=requested_units,
            opt_in=opt_in, avoidance_codes=avoidance_codes,
            allowed_skus=allowed_skus, max_price_cents=max_price_cents,
            created_at=created_at,
        )
        previous = self._substitutions.get(key)
        if previous is None:
            try:
                return _view(self._substitutions.put(key, data, expected=0))
            except StorageConflict:
                previous = self._substitutions.get(key)
        if previous is None or previous.value != data:
            raise Conflict("request key is already bound to different substitution evidence")
        return _view(previous)

    def command(self, kind, *, store_id, order_id, line_id, command_id, actor,
                at, expected_revision, grants=(), **fields) -> Observation:
        """Apply a command; a supplied proposal verdict must match the evidence."""
        integer(expected_revision, "expected revision", floor=1)
        capability = _CAPABILITIES.get(kind)
        if capability is None:
            raise ValueError(f"unknown command kind: {kind!r}")
        contract.require(grants, capability)
        key = contract.request_key(store_id, order_id, line_id)
        return self._apply_command(kind, key=key, record=self._record(key),
                                   command_id=command_id, actor=actor, at=at,
                                   expected_revision=expected_revision, fields=fields)

    def _apply_command(self, kind, *, key, record, command_id, actor, at,
                       expected_revision, fields) -> Observation:
        command = {
            "command_id": contract.identifier(command_id, "command ID"),
            "kind": kind,
            "at": _utc_iso(at, "at"),
            "actor": contract.identifier(actor, "actor"),
        }
        if set(fields) & set(command):
            raise ValueError("command fields must not override the normalized command")
        command.update(fields)
        # A retry of an already committed command is a no-op even if later
        # commands have advanced the record revision. Validate its complete
        # normalized content before returning so ID reuse still conflicts.
        if command["command_id"] in record.value.get("commands", {}):
            lifecycle.apply(record.value, command)
            return _view(record)
        if record.revision != expected_revision:
            raise Conflict("substitution request changed; reload before writing")
        data = lifecycle.apply(record.value, command)
        if data == record.value:
            return _view(record)
        try:
            return _view(self._substitutions.put(key, data, expected=expected_revision))
        except StorageConflict as error:
            raise Conflict("substitution request changed; reload before writing") from error

    def propose(self, *, store_id, order_id, line_id, command_id, actor,
                candidate_sku, available_units, price_cents, evidence, at,
                expected_revision, grants=()) -> Observation:
        """Record a proposed substitute; never writes a balance or receipt price."""
        contract.require(grants, _CAPABILITIES["propose"])
        integer(expected_revision, "expected revision", floor=1)
        candidate_sku = contract.identifier(candidate_sku, "candidate SKU")
        available_units = integer(available_units, "available units")
        price_cents = integer(price_cents, "price cents")
        candidate_evidence = safety._canonical_evidence(evidence, "candidate evidence")
        key = contract.request_key(store_id, order_id, line_id)
        record = self._record(key)
        requested = record.value["request"]["requested_units"]
        if available_units < requested:
            raise ValueError("available units are below the requested units")
        candidate = {
            "sku": candidate_sku,
            "units": requested,
            "price_cents": price_cents,
            "evidence": candidate_evidence,
        }
        verdict = safety.compare(
            ordered_evidence=record.value["ordered"]["evidence"],
            candidate_evidence=candidate_evidence,
            avoidance_codes=record.value["request"]["avoidance_codes"],
        )
        return self._apply_command("propose", key=key, record=record,
                                   command_id=command_id, actor=actor, at=at,
                                   expected_revision=expected_revision,
                                   fields={"candidate": candidate, "safety": verdict})

    def approve(self, *, store_id, order_id, line_id, command_id, actor, at,
                expected_revision, grants=()) -> Observation:
        """Record host approval of the proposed candidate."""
        return self.command("approve", store_id=store_id, order_id=order_id,
                            line_id=line_id, command_id=command_id, actor=actor,
                            at=at, expected_revision=expected_revision,
                            grants=grants)

    def pick(self, *, store_id, order_id, line_id, command_id, actor, at,
             expected_revision, picked_units, grants=()) -> Observation:
        """Record picked units; never debits stock."""
        return self.command("pick", store_id=store_id, order_id=order_id,
                            line_id=line_id, command_id=command_id, actor=actor,
                            at=at, expected_revision=expected_revision,
                            picked_units=picked_units, grants=grants)

    def charge(self, *, store_id, order_id, line_id, command_id, actor, at,
               expected_revision, charged_cents, reference, grants=()) -> Observation:
        """Record charge evidence; never authorizes payment or changes a receipt price."""
        return self.command("charge", store_id=store_id, order_id=order_id,
                            line_id=line_id, command_id=command_id, actor=actor,
                            at=at, expected_revision=expected_revision,
                            charged_cents=charged_cents, reference=reference,
                            grants=grants)

    def reject(self, *, store_id, order_id, line_id, command_id, actor, at,
               expected_revision, reason, grants=()) -> Observation:
        """Record a rejected proposal with its reason."""
        return self.command("reject", store_id=store_id, order_id=order_id,
                            line_id=line_id, command_id=command_id, actor=actor,
                            at=at, expected_revision=expected_revision,
                            reason=reason, grants=grants)

    def unavailable(self, *, store_id, order_id, line_id, command_id, actor, at,
                    expected_revision, reason, grants=()) -> Observation:
        """Record that no substitute is available, with its reason."""
        return self.command("unavailable", store_id=store_id, order_id=order_id,
                            line_id=line_id, command_id=command_id, actor=actor,
                            at=at, expected_revision=expected_revision,
                            reason=reason, grants=grants)

    def get(self, *, store_id, order_id, line_id, grants=()) -> Observation | None:
        """Read one substitution request by its exact key."""
        contract.require(grants, "substitutions.read")
        record = self._substitutions.get(contract.request_key(store_id, order_id, line_id))
        return None if record is None else _view(record)

    def pending(self, *, store_id, grants=()):
        """Yield the non-terminal substitution requests of one store."""
        contract.require(grants, "substitutions.read")
        return self._pending(contract.store_prefix(store_id))

    def _pending(self, prefix):
        after = ""
        while True:
            page = self._substitutions.list(prefix=prefix, after=after)
            for record in page.rows:
                if record.value["status"] not in contract.TERMINAL_STATES:
                    yield _view(record)
            after = page.next_after
            if after is None:
                return

    def suggest(self, **kwargs):
        """Advisory passthrough: no capability, no storage and no stock write.

        A suggestion is evidence for a host decision, never an authorization,
        reservation, price change or balance change.
        """
        return suggest.suggest(**kwargs)
