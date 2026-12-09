"""Durable inter-store shipment evidence and idempotent command requests.

The host owns source debits, destination credits, holds and carrier
integrations; the SDK stores evidence and idempotent requests. In particular,
``dispatch`` and ``receive`` never write an inventory balance: dispatch and
receipt evidence describes what the host must reconcile, not a stock mutation.
"""

from datetime import datetime, timezone

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from . import contract, lifecycle, reconcile, suggest
from .contract import CapabilityError, Conflict, Observation

__all__ = [
    "CapabilityError", "Conflict", "Observation", "reconcile", "suggest", "Coordinator",
]

_CAPABILITIES = {
    "hold": "shipments.hold",
    "release": "shipments.hold",
    "dispatch": "shipments.dispatch",
    "receive": "shipments.receive",
    "cancel": "shipments.cancel",
}


class _DestinationConflict(Conflict, ValueError):
    """A receipt names a destination other than the stored evidence.

    The mismatch is both an evidence conflict and a malformed argument.
    """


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
    """Persist manifests and command evidence in the Storage SDK.

    Capabilities are checked here, never in the pure modules. The host owns
    physical balances at both stores, holds, carrier integrations and
    approvals; this class records evidence and idempotent requests only.
    """

    def __init__(self, adapter):
        self._shipments = Store(adapter, Model.KV, contract.SPACE)

    def _record(self, key: str) -> Record:
        record = self._shipments.get(key)
        if record is None:
            raise ValueError("shipment is not registered")
        return record

    def create(self, *, shipment_id, source, destination, lines, carrier_ref,
               created_at, sell_by=None, grants=()) -> Observation:
        """Register a shipment's immutable manifest (idempotent by digest)."""
        contract.require(grants, "shipments.create")
        key = contract.shipment_key(shipment_id, source)
        data = lifecycle.create_data(shipment_id, source, destination, lines=lines,
                                     carrier_ref=carrier_ref, created_at=created_at,
                                     sell_by=sell_by)
        manifest_digest = data["manifest"]["digest"]
        previous = self._shipments.get(key)
        if previous is None:
            try:
                return _view(self._shipments.put(key, data, expected=0))
            except StorageConflict:
                previous = self._shipments.get(key)
        if previous is None or previous.value["manifest"]["digest"] != manifest_digest:
            raise Conflict("shipment ID is already bound to a different manifest")
        return _view(previous)

    def command(self, kind, *, shipment_id, source, command_id, actor, at,
                expected_revision, grants=(), **fields) -> Observation:
        """The single durable write path; ``lifecycle.apply`` is pure and replay-aware."""
        integer(expected_revision, "expected revision", floor=1)
        capability = _CAPABILITIES.get(kind)
        if capability is None:
            raise ValueError(f"unknown command kind: {kind!r}")
        contract.require(grants, capability)
        key = contract.shipment_key(shipment_id, source)
        record = self._record(key)
        if record.revision != expected_revision:
            raise Conflict("shipment revision changed; reload before writing")
        command = {
            "command_id": contract.identifier(command_id, "command ID"),
            "kind": kind,
            "at": _utc_iso(at, "at"),
            "actor": contract.identifier(actor, "actor"),
        }
        if set(fields) & set(command):
            raise ValueError("command fields must not override the normalized command")
        command.update(fields)
        data = lifecycle.apply(record.value, command)
        if data == record.value:
            return _view(record)
        try:
            return _view(self._shipments.put(key, data, expected=expected_revision))
        except StorageConflict as error:
            raise Conflict("shipment revision changed; reload before writing") from error

    def hold(self, *, shipment_id, source, command_id, actor, at,
             expected_revision, hold_ref, grants=()) -> Observation:
        """Request a hold on the shipment; the host applies the physical hold."""
        return self.command("hold", shipment_id=shipment_id, source=source,
                            command_id=command_id, actor=actor, at=at,
                            expected_revision=expected_revision, hold_ref=hold_ref,
                            grants=grants)

    def release(self, *, shipment_id, source, command_id, actor, at,
                expected_revision, hold_ref, grants=()) -> Observation:
        """Request release of a hold using the reference that set it."""
        return self.command("release", shipment_id=shipment_id, source=source,
                            command_id=command_id, actor=actor, at=at,
                            expected_revision=expected_revision, hold_ref=hold_ref,
                            grants=grants)

    def dispatch(self, *, shipment_id, source, command_id, actor, at,
                 expected_revision, grants=()) -> Observation:
        """Record dispatch evidence; never debit the source inventory balance."""
        return self.command("dispatch", shipment_id=shipment_id, source=source,
                            command_id=command_id, actor=actor, at=at,
                            expected_revision=expected_revision, grants=grants)

    def receive(self, *, shipment_id, source, destination, command_id, actor, at,
                expected_revision, receipt_id, accepted=None, damaged=None,
                lost=None, grants=()) -> Observation:
        """Record a partial receipt; never credit the destination balance.

        The destination identity is checked against the exact shipment key, so
        a receiving store never scans or lists the source store's records.
        """
        contract.require(grants, "shipments.receive")
        key = contract.shipment_key(shipment_id, source)
        record = self._record(key)
        if contract.identifier(destination, "destination store ID") != record.value["destination"]:
            raise _DestinationConflict("receipt destination does not match the shipment")
        return self.command("receive", shipment_id=shipment_id, source=source,
                            command_id=command_id, actor=actor, at=at,
                            expected_revision=expected_revision, receipt_id=receipt_id,
                            accepted={} if accepted is None else accepted,
                            damaged={} if damaged is None else damaged,
                            lost={} if lost is None else lost, grants=grants)

    def cancel(self, *, shipment_id, source, command_id, actor, at,
               expected_revision, reason, grants=()) -> Observation:
        """Record a cancelled reservation with its reason."""
        return self.command("cancel", shipment_id=shipment_id, source=source,
                            command_id=command_id, actor=actor, at=at,
                            expected_revision=expected_revision, reason=reason,
                            grants=grants)

    def get(self, *, shipment_id, source, grants=()) -> Observation | None:
        """Read one shipment by its exact key."""
        contract.require(grants, "shipments.read")
        record = self._shipments.get(contract.shipment_key(shipment_id, source))
        return None if record is None else _view(record)

    def pending(self, *, source, grants=()):
        """Yield the non-terminal or still-held shipments of one source store."""
        contract.require(grants, "shipments.read")
        return self._pending(contract.store_prefix(source))

    def _pending(self, prefix):
        after = ""
        while True:
            page = self._shipments.list(prefix=prefix, after=after)
            for record in page.rows:
                value = record.value
                if value["status"] not in contract.TERMINAL_STATES or value["held"]:
                    yield _view(record)
            after = page.next_after
            if after is None:
                return

    def reconcile(self, *, shipment_id, source, grants=()) -> dict:
        """Return pure, observed in-transit totals for one shipment."""
        contract.require(grants, "shipments.read")
        record = self._record(contract.shipment_key(shipment_id, source))
        return reconcile.reconcile(record.value)

    def suggest(self, **kwargs):
        """Advisory passthrough: no capability, no storage and no stock write.

        A suggestion is evidence for a host decision, never an authorization,
        reservation, dispatch or balance change.
        """
        return suggest.suggest(**kwargs)
