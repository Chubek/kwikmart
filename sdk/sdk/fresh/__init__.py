"""Durable fresh-disposition evidence: markdown approvals, donation/disposal
movement requests, holds, and production-yield records. No stock authority.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from .disposition import (
    Policy, identifier, markdown_suggestion, reason, utc, yield_report,
)

__all__ = [
    "CapabilityError", "Conflict", "Coordinator", "Observation", "Policy",
    "markdown_suggestion", "yield_report",
]


class CapabilityError(Exception):
    """A trusted host did not grant the requested operation."""


class Conflict(Exception):
    """A command no longer matches the stored lot, suggestion or operation."""


@dataclass(frozen=True)
class Observation:
    revision: int
    data: dict[str, Any]

    @property
    def status(self) -> str:
        return self.data["status"]


def _require(grants, capability):
    if isinstance(grants, str) or capability not in grants:
        raise CapabilityError(f"requires {capability}")


def _view(record: Record) -> Observation:
    return Observation(record.revision, record.value)


def _digest(value) -> str:
    return "fd-" + hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()[:32]


def _lot_key(store_id, sku, lot):
    return "lot/" + "/".join((
        identifier(store_id, "store ID"), identifier(sku, "SKU"),
        identifier(lot, "lot ID"),
    ))


def _batch_key(store_id, batch_id):
    return "batch/" + "/".join((
        identifier(store_id, "store ID"), identifier(batch_id, "batch ID"),
    ))


class Coordinator:
    """Persist fresh-disposition evidence and review decisions in the Storage SDK.

    The host owns product policy, site approval, holds and inventory quantities.
    This SDK records suggestions, approved price snapshots, and separate
    donation/disposal movement *requests*; it never writes stock balances.
    """

    def __init__(self, adapter):
        self._lots = Store(adapter, Model.KV, "kwikmart.fresh.v1")
        self._batches = Store(adapter, Model.KV, "kwikmart.fresh.batch.v1")

    def _load(self, key, expected_revision):
        integer(expected_revision, "expected revision", floor=1)
        record = self._lots.get(key)
        if record is None:
            raise ValueError("lot is not registered")
        if record.revision != expected_revision:
            raise Conflict("lot revision changed; reload before writing")
        return record

    def _save(self, key, data, expected_revision):
        try:
            return _view(self._lots.put(key, data, expected=expected_revision))
        except StorageConflict as error:
            raise Conflict("lot revision changed; reload before writing") from error

    def open_lot(self, *, store_id, sku, lot, location, quantity, price_cents,
                 policy, sell_until, donate_until, donation_eligible, grants=()) -> Observation:
        """Register a lot with its immutable opening provenance (idempotent)."""
        _require(grants, "fresh.open")
        key = _lot_key(store_id, sku, lot)
        quantity = integer(quantity, "quantity", floor=1)
        price_cents = integer(price_cents, "price cents")
        if not isinstance(policy, Policy):
            raise ValueError("expected a fresh-disposition Policy")
        if type(donation_eligible) is not bool:
            raise ValueError("product/site donation eligibility must be decided")
        opening = {
            "store_id": store_id, "sku": sku, "lot": lot,
            "location": identifier(location, "location"),
            "quantity": quantity, "price_cents": price_cents,
            "policy": policy.snapshot(),
            "sell_until": utc(sell_until, "sell_until").isoformat(),
            "donate_until": (None if donate_until is None
                             else utc(donate_until, "donate_until").isoformat()),
            "donation_eligible": donation_eligible,
        }
        data = {
            "opening": opening, "remaining": quantity,
            "held": False, "hold_ref": None, "status": "sellable",
            "suggestion": None, "price_publication": None,
            "movements": [], "operations": {},
        }
        previous = self._lots.get(key)
        if previous is None:
            try:
                return _view(self._lots.put(key, data, expected=0))
            except StorageConflict:
                previous = self._lots.get(key)
        if previous is None or previous.value["opening"] != opening:
            raise Conflict("lot ID is already bound to different opening provenance")
        return _view(previous)

    def get(self, *, store_id, sku, lot, grants=()) -> Observation | None:
        _require(grants, "fresh.read")
        record = self._lots.get(_lot_key(store_id, sku, lot))
        return None if record is None else _view(record)

    def suggest(self, *, store_id, sku, lot, suggester, as_of, expected_revision,
                grants=()) -> Observation:
        """Store a markdown/donation suggestion; never publish a price."""
        _require(grants, "fresh.suggest")
        key = _lot_key(store_id, sku, lot)
        record = self._load(key, expected_revision)
        data = record.value
        opening = data["opening"]
        suggestion = markdown_suggestion(
            Policy(opening["policy"]["policy_id"],
                   [tuple(tier) for tier in opening["policy"]["markdown_tiers"]]),
            regular_price_cents=opening["price_cents"], as_of=as_of,
            sell_until=datetime.fromisoformat(opening["sell_until"]),
            donate_until=(None if opening["donate_until"] is None
                          else datetime.fromisoformat(opening["donate_until"])),
            donation_eligible=opening["donation_eligible"], held=data["held"],
        )
        suggestion["suggester"] = identifier(suggester, "suggester")
        suggestion["suggestion_id"] = _digest({
            key: value for key, value in suggestion.items()
        })
        data["suggestion"] = suggestion
        if not data["held"]:
            if suggestion["donation_candidate"]:
                data["status"] = "donation_review"
            elif suggestion["markdown_price_cents"] is not None:
                data["status"] = "markdown_eligible"
        return self._save(key, data, expected_revision)

    def publish_price(self, *, store_id, sku, lot, approver, suggestion_id,
                      effective_from, effective_until, expected_revision,
                      grants=()) -> Observation:
        """Approve a suggested markdown price as a snapshot for a valid interval."""
        _require(grants, "fresh.publish")
        key = _lot_key(store_id, sku, lot)
        record = self._load(key, expected_revision)
        data = record.value
        suggestion = data["suggestion"]
        if data["held"]:
            raise ValueError("a held item cannot publish a sale price")
        if (suggestion is None or suggestion["suggestion_id"] != suggestion_id
                or suggestion["markdown_price_cents"] is None):
            raise Conflict("there is no current suggestion matching this approval")
        approver = identifier(approver, "approver")
        if approver == suggestion["suggester"]:
            raise CapabilityError("the suggester cannot approve the price")
        start = utc(effective_from, "effective_from")
        end = utc(effective_until, "effective_until")
        lower = datetime.fromisoformat(suggestion["effective_from"])
        upper = datetime.fromisoformat(suggestion["effective_until"])
        if not lower <= start < end <= upper:
            raise ValueError("approval interval must be inside the suggestion's effective interval")
        data["price_publication"] = {
            "price_cents": suggestion["markdown_price_cents"],
            "approver": approver, "suggestion_id": suggestion_id,
            "effective_from": start.isoformat(), "effective_until": end.isoformat(),
            "at": datetime.now(timezone.utc).isoformat(),
        }
        # Publishing a price resolves the markdown suggestion only; it does not
        # collapse an independent donation review back to a single "sellable" flag.
        if data["status"] == "markdown_eligible":
            data["status"] = "sellable"
        return self._save(key, data, expected_revision)

    def set_hold(self, *, store_id, sku, lot, held, hold_ref, expected_revision,
                 grants=()) -> Observation:
        """Apply or clear a regulatory/recall hold without deleting a suggestion."""
        _require(grants, "fresh.hold")
        key = _lot_key(store_id, sku, lot)
        record = self._load(key, expected_revision)
        data = record.value
        if type(held) is not bool:
            raise ValueError("held must be true or false")
        if held:
            data["hold_ref"] = identifier(hold_ref, "hold reference")
        elif hold_ref is not None:
            raise ValueError("clearing a hold takes no reference")
        else:
            data["hold_ref"] = None
        data["held"] = held
        return self._save(key, data, expected_revision)

    def record_disposition(self, *, store_id, sku, lot, kind, quantity, reason_text,
                           handover_ref, operation_id, expected_revision, as_of,
                           grants=()) -> Observation:
        """Record one donation/disposal movement request, idempotently by operation ID.

        ``quantity`` is bounded by the remaining units and the call is a
        compare-and-set on ``expected_revision``; retries or concurrent callers
        cannot change the same quantity twice.
        """
        _require(grants, "fresh.disposition")
        key = _lot_key(store_id, sku, lot)
        integer(expected_revision, "expected revision", floor=1)
        operation_id = identifier(operation_id, "operation ID")
        handover_ref = identifier(handover_ref, "handover reference")
        reason(reason_text, "reason")
        quantity = integer(quantity, "quantity", floor=1)
        if kind not in ("donate", "dispose"):
            raise ValueError("kind must be donate or dispose")
        movement = {"kind": kind, "quantity": quantity, "reason": reason_text,
                    "handover_ref": handover_ref}
        record = self._lots.get(key)
        if record is None:
            raise ValueError("lot is not registered")
        data = record.value
        existing = data["operations"].get(operation_id)
        if existing is not None:
            stored = next(row for row in data["movements"]
                          if row["movement_id"] == existing)
            if any(stored[field] != value for field, value in movement.items()):
                raise Conflict("operation ID is already bound to a different movement")
            return _view(record)
        if record.revision != expected_revision:
            raise Conflict("lot revision changed; reload before writing")
        now = utc(as_of, "as_of")
        opening = data["opening"]
        suggestion = data["suggestion"]
        if kind == "donate":
            if data["held"]:
                raise ValueError("a recall or regulatory hold blocks donation handoff")
            donation = (None if opening["donate_until"] is None
                        else datetime.fromisoformat(opening["donate_until"]))
            if (not opening["donation_eligible"] or donation is None or now >= donation
                    or suggestion is None or not suggestion["donation_candidate"]
                    or suggestion["held"]):
                raise ValueError("donation requires eligibility, an active window and a reviewed candidate")
        if quantity > data["remaining"]:
            raise ValueError("quantity exceeds remaining units")
        movement_id = _digest({**movement, "operation_id": operation_id, "key": key})
        row = {"movement_id": movement_id, "operation_id": operation_id,
               "at": now.isoformat(), **movement}
        data["movements"].append(row)
        data["operations"][operation_id] = movement_id
        data["remaining"] -= quantity
        if data["remaining"] == 0:
            kinds = {row["kind"] for row in data["movements"]}
            data["status"] = "disposed" if "dispose" in kinds else "donated"
        return self._save(key, data, expected_revision)

    def record_batch(self, *, store_id, batch_id, inputs, finished_grams,
                     scrap_grams=0, operation_id, grants=()) -> dict[str, Any]:
        """Store one production-yield mass-balance report as evidence (idempotent)."""
        _require(grants, "fresh.production")
        key = _batch_key(store_id, batch_id)
        operation_id = identifier(operation_id, "operation ID")
        report = yield_report(batch_id, inputs, finished_grams, scrap_grams)
        evidence = {"report": report, "operation_id": operation_id}
        previous = self._batches.get(key)
        if previous is None:
            try:
                return self._batches.put(key, evidence, expected=0).value
            except StorageConflict:
                previous = self._batches.get(key)
        if previous is None or previous.value != evidence:
            raise Conflict("batch ID is already bound to a different report")
        return previous.value
