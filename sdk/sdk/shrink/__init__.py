"""Shrink count evidence and reconciliation drafts; no inventory authority.

The ledger owner remains responsible for authorization and posting corrections.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

from ..storage.kwikmart_storage import Conflict as StorageConflict, Model, Store
from ..supply.operations import reconcile_shrink
from ..supply.validate import integer, nonempty, timestamp


class Conflict(Exception):
    """Evidence or a concurrent operation conflicts with the stored record."""


class CapabilityError(Exception):
    """The host did not grant a requested operation."""


def _require(grants, capability):
    if isinstance(grants, str) or capability not in grants:
        raise CapabilityError(f"requires {capability}")


def _time(value, name):
    return timestamp(value, name).astimezone(timezone.utc)


def _key(store_id, session_id):
    # Length-prefixing makes scoped identifiers unambiguous without restricting
    # host identifier alphabets.
    nonempty(store_id, "store_id")
    nonempty(session_id, "session_id")
    return f"{len(store_id)}:{store_id}:{session_id}"


@dataclass(frozen=True)
class Observation:
    revision: int
    data: dict

    @property
    def status(self):
        return self.data["status"]


def reconcile(*, book_units, counted_units, counted_at, cutoff, events,
              expected_pack_size=1, count_pack_size=1, data_quality=()):
    """Reconcile a count against a cutoff balance and explicitly timed events.

    The book balance includes posted events through cutoff. Unposted events at
    or before the count can explain a discrepancy. Events after the count must
    be posted and resolved to roll the book balance back to count time.
    Quantities are in base units; an event's quantity is signed.
    """
    integer(book_units, "book_units")
    integer(counted_units, "counted_units")
    integer(expected_pack_size, "expected_pack_size", floor=1)
    integer(count_pack_size, "count_pack_size", floor=1)
    counted_at, cutoff = _time(counted_at, "counted_at"), _time(cutoff, "cutoff")
    if cutoff < counted_at:
        raise ValueError("cutoff precedes count")
    if isinstance(data_quality, str):
        raise ValueError("data_quality must be a sequence")
    issues = {nonempty(issue, "data quality issue") for issue in data_quality}
    if count_pack_size != expected_pack_size:
        issues.add("pack_size_mismatch")
    kinds = {"sale", "return", "transfer_out", "transfer_in", "waste", "damage", "correction"}
    negative = {"sale", "transfer_out", "waste", "damage"}
    positive = {"return", "transfer_in"}
    seen, timing, candidates, snapshots = set(), 0, [], []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("events must be dictionaries")
        event_id = nonempty(event.get("event_id"), "event_id")
        if event_id in seen:
            raise ValueError("duplicate event ID")
        seen.add(event_id)
        kind = event.get("kind")
        if kind not in kinds:
            raise ValueError("unsupported event kind")
        quantity = event.get("quantity")
        if type(quantity) is not int or (kind in negative and quantity > 0) or (
                kind in positive and quantity < 0):
            raise ValueError("invalid signed event quantity")
        at = _time(event.get("at"), "event time")
        posted, resolved = event.get("posted", True), event.get("resolved", True)
        if type(posted) is not bool or type(resolved) is not bool:
            raise ValueError("event posted and resolved must be booleans")
        pack_size = integer(event.get("pack_size", 1), "event pack size", floor=1)
        snapshots.append({"event_id": event_id, "kind": kind, "quantity": quantity,
                          "at": at.isoformat(), "posted": posted, "resolved": resolved,
                          "pack_size": pack_size})
        if at > cutoff:
            issues.add(f"event_after_cutoff:{event_id}")
        elif not resolved:
            issues.add(f"unresolved_{'transfer' if kind.startswith('transfer_') else 'event'}:{event_id}")
        elif pack_size != expected_pack_size:
            issues.add(f"event_pack_size_mismatch:{event_id}")
        elif at > counted_at:
            if posted:
                timing += quantity
            else:
                issues.add(f"unposted_timing_event:{event_id}")
        elif not posted:
            candidates.append((kind, quantity))
    expected = book_units - timing
    if expected < 0:
        raise ValueError("timing events imply a negative count-time balance")
    discovered = counted_units - expected
    explanation, explained = {}, 0
    for kind, quantity in candidates:
        remaining = discovered - explained
        applied = min(abs(remaining), abs(quantity)) if remaining * quantity > 0 else 0
        if applied:
            signed = applied if quantity > 0 else -applied
            explanation[kind] = explanation.get(kind, 0) + signed
            explained += signed
    # Preserve the supply draft's missing/gain semantics, without hiding gains.
    draft = reconcile_shrink(expected, counted_units,
                             {"supported": -explained} if explained < 0 else {})
    return {"book_units": book_units, "counted_units": counted_units,
            "expected_at_count": expected, "timing_units": timing,
            "discovered_variance": discovered, "explanation": explanation,
            "explained_units": explained, "unexplained_units": discovered - explained,
            "missing_units": draft.missing_units, "gain_units": draft.gain_units,
            "data_quality": sorted(issues), "events": snapshots}


class Coordinator:
    """Persist count and review evidence; corrections are posted externally."""

    def __init__(self, adapter):
        self._records = Store(adapter, Model.KV, "kwikmart.shrink.v1")

    def _load(self, store_id, session_id):
        record = self._records.get(_key(store_id, session_id))
        if record is None:
            raise ValueError("count session not found")
        return record

    def _save(self, key, data, revision):
        try:
            record = self._records.put(key, data, expected=revision)
        except StorageConflict as error:
            raise Conflict("count session changed; reload") from error
        return Observation(record.revision, record.value)

    def open_count(self, *, store_id, session_id, location, sku, uom, counter,
                   counter_role, counted_at, cutoff, counted_quantity, book_units,
                   events=(), pack_size=1, expected_pack_size=1, recount_of=None,
                   data_quality=(), grants=()):
        _require(grants, "shrink.count")
        key = _key(store_id, session_id)
        for value, label in ((location, "location"), (sku, "sku"), (uom, "uom"),
                             (counter, "counter"), (counter_role, "counter_role")):
            nonempty(value, label)
        if recount_of is not None:
            nonempty(recount_of, "recount_of")
            if recount_of == session_id:
                raise ValueError("a count cannot recount itself")
        integer(counted_quantity, "counted_quantity")
        integer(pack_size, "pack_size", floor=1)
        breakdown = reconcile(book_units=book_units, counted_units=counted_quantity * pack_size,
                              counted_at=counted_at, cutoff=cutoff, events=events,
                              expected_pack_size=expected_pack_size, count_pack_size=pack_size,
                              data_quality=data_quality)
        scope = {"store_id": store_id, "session_id": session_id, "location": location,
                 "sku": sku, "uom": uom, "counter": counter, "counter_role": counter_role,
                 "counted_at": _time(counted_at, "counted_at").isoformat(),
                 "cutoff": _time(cutoff, "cutoff").isoformat(),
                 "counted_quantity": counted_quantity, "pack_size": pack_size,
                 "recount_of": recount_of}
        data = {"scope": scope, "breakdown": breakdown, "status": "counted",
                "proposal": None, "approval": None, "posting": None}
        previous = self._records.get(key)
        if previous is None:
            try:
                return self._save(key, data, 0)
            except Conflict:
                previous = self._records.get(key)
        if previous is None or previous.value["scope"] != scope or previous.value["breakdown"] != breakdown:
            raise Conflict("session ID already has different count evidence")
        return Observation(previous.revision, previous.value)

    def get(self, *, store_id, session_id, grants=()):
        _require(grants, "shrink.read")
        record = self._records.get(_key(store_id, session_id))
        return None if record is None else Observation(record.revision, record.value)

    def propose(self, *, store_id, session_id, expected_revision, proposal_id,
                proposed_by, reason, evidence_ref, grants=()):
        _require(grants, "shrink.propose")
        record = self._load(store_id, session_id)
        for value, label in ((proposal_id, "proposal_id"), (proposed_by, "proposed_by"),
                             (reason, "reason"), (evidence_ref, "evidence_ref")):
            nonempty(value, label)
        data = record.value
        proposal = {"proposal_id": proposal_id, "proposed_by": proposed_by, "reason": reason,
                    "evidence_ref": evidence_ref, "quantity": data["breakdown"]["unexplained_units"]}
        if data["proposal"] is not None:
            if data["proposal"] != proposal:
                raise Conflict("a different proposal already exists")
            return Observation(record.revision, data)
        if record.revision != expected_revision:
            raise Conflict("count session changed; reload")
        if not proposal["quantity"] or data["breakdown"]["data_quality"]:
            raise ValueError("proposal requires a nonzero residual and resolved data quality")
        data.update(status="proposed", proposal=proposal)
        return self._save(_key(store_id, session_id), data, record.revision)

    def approve(self, *, store_id, session_id, expected_revision, proposal_id,
                approver, grants=()):
        _require(grants, "shrink.approve")
        nonempty(approver, "approver")
        record = self._load(store_id, session_id)
        data = record.value
        proposal = data["proposal"]
        if proposal is None or proposal["proposal_id"] != proposal_id:
            raise Conflict("proposal not found")
        if approver == proposal["proposed_by"]:
            raise CapabilityError("proposer cannot approve")
        approval = {"proposal_id": proposal_id, "approver": approver}
        if data["approval"] is not None:
            if data["approval"] != approval:
                raise Conflict("proposal already approved by another actor")
            return Observation(record.revision, data)
        if record.revision != expected_revision:
            raise Conflict("count session changed; reload")
        data.update(status="approved", approval=approval)
        return self._save(_key(store_id, session_id), data, record.revision)

    def record_posting(self, *, store_id, session_id, expected_revision, proposal_id,
                       ledger_reference, balance_after, grants=()):
        """Record a ledger-owner receipt; does not post or verify a correction."""
        _require(grants, "shrink.record_posting")
        nonempty(ledger_reference, "ledger_reference")
        integer(balance_after, "balance_after")
        record = self._load(store_id, session_id)
        data = record.value
        if data["approval"] is None or data["approval"]["proposal_id"] != proposal_id:
            raise Conflict("approved proposal not found")
        posting = {"proposal_id": proposal_id, "ledger_reference": ledger_reference,
                   "balance_after": balance_after}
        if data["posting"] is not None:
            if data["posting"] != posting:
                raise Conflict("different posting already recorded")
            return Observation(record.revision, data)
        if record.revision != expected_revision:
            raise Conflict("count session changed; reload")
        data.update(status="posted", posting=posting)
        return self._save(_key(store_id, session_id), data, record.revision)
