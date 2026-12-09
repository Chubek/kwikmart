"""Receipt-linked return evidence and refund intents, without external effects."""
from __future__ import annotations

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from . import contract, entitlement, lifecycle
from .contract import CapabilityError, Conflict, Observation

__all__ = ["Coordinator", "Observation", "CapabilityError", "Conflict"]

_CAPABILITIES = {kind: f"returns.{kind}" for kind in contract.KINDS}


def _view(record: Record) -> Observation:
    return Observation(record.revision, record.value)


class Coordinator:
    """Store all return cases for a sale under a single KV revision."""

    def __init__(self, adapter):
        self._sales = Store(adapter, Model.KV, contract.SPACE)

    def register(self, *, store_id, sale_id, receipt_id, tender_id, currency,
                 captured_minor, sold_at, lines, grants=()) -> Observation:
        """Register an immutable sale seed, or return its current observation."""
        contract.require(grants, "returns.register")
        key = contract.sale_key(store_id, sale_id)
        data = entitlement.sale_data(
            store_id=store_id, sale_id=sale_id, receipt_id=receipt_id,
            tender_id=tender_id, currency=currency, captured_minor=captured_minor,
            sold_at=sold_at, lines=lines,
        )
        record = self._sales.get(key)
        if record is None:
            try:
                return _view(self._sales.put(key, data, expected=0))
            except StorageConflict as error:
                record = self._sales.get(key)
                if record is None:
                    raise Conflict("sale changed during registration") from error
        # The key binds the store and sale IDs; cases and history can change.
        if record.value["sale"] != data["sale"]:
            raise Conflict("sale key is already bound to different sale evidence")
        return _view(record)

    def get(self, *, store_id, sale_id, grants=()) -> Observation | None:
        """Read the current observation, if the sale has been registered."""
        contract.require(grants, "returns.read")
        record = self._sales.get(contract.sale_key(store_id, sale_id))
        return None if record is None else _view(record)

    def command(self, kind, *, store_id, sale_id, return_id, command_id, actor,
                at, expected_revision, grants=(), **fields) -> Observation:
        """Record one lifecycle command, deduplicating retries before CAS."""
        capability = _CAPABILITIES.get(kind) if isinstance(kind, str) else None
        if capability is None:
            raise ValueError("unknown returns command kind")
        contract.require(grants, capability)
        key = contract.sale_key(store_id, sale_id)
        normalized = lifecycle.normalize({
            "command_id": command_id, "kind": kind, "return_id": return_id,
            "actor": actor, "at": at, **fields,
        })
        record = self._sales.get(key)
        if record is None:
            raise ValueError("sale is not registered")
        if lifecycle.is_replay(record.value, normalized):
            return _view(record)

        integer(expected_revision, "expected revision", floor=1)
        if record.revision != expected_revision:
            raise Conflict("sale revision changed; reload before writing")
        data = lifecycle.apply(record.value, normalized)
        try:
            return _view(self._sales.put(key, data, expected=expected_revision))
        except StorageConflict as error:
            # Another writer may already have committed this same command.
            current = self._sales.get(key)
            if current is not None and lifecycle.is_replay(current.value, normalized):
                return _view(current)
            raise Conflict("sale revision changed; reload before writing") from error
