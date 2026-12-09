"""Cold-chain evidence, provisional inventory-hold requests and review."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from .telemetry import Occupancy, Policy, Reading, assess, identifier

__all__ = [
    "CapabilityError", "Conflict", "Monitor", "Observation", "Occupancy", "Policy", "Reading",
]


class CapabilityError(Exception):
    """A trusted host did not grant the requested operation."""


class Conflict(Exception):
    """An observation or decision no longer matches the stored evidence."""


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


def _key(store_id, zone_id, window_id):
    return "/".join((
        identifier(store_id, "store ID"), identifier(zone_id, "zone ID"),
        identifier(window_id, "window ID"),
    ))


class Monitor:
    """Persist closed observations and review decisions in the Storage SDK."""

    def __init__(self, adapter):
        self._observations = Store(adapter, Model.KV, "kwikmart.coldchain.v1")

    def record(self, *, store_id, zone_id, device_id, window_id, collector, policy,
               start, end, as_of, readings, occupancy, grants=()) -> Observation:
        _require(grants, "coldchain.record")
        key = _key(store_id, zone_id, window_id)
        device_id = identifier(device_id, "device ID")
        collector = identifier(collector, "collector")
        if not isinstance(policy, Policy):
            raise ValueError("expected a cold-chain Policy")
        evidence, result = assess(
            policy, readings=readings, occupancy=occupancy, start=start, end=end, as_of=as_of,
        )
        evidence.update(device_id=device_id, collector=collector, policy=asdict(policy))
        for request in result["hold_candidates"]:
            identity = f"{key}/{request['sku']}/{request['lot']}"
            request["hold_id"] = "cc-" + hashlib.sha256(identity.encode()).hexdigest()[:32]
        data = {
            "store_id": store_id, "zone_id": zone_id, "window_id": window_id, "evidence": evidence,
            **result,
        }
        previous = self._observations.get(key)
        if previous is None:
            try:
                return _view(self._observations.put(key, data, expected=0))
            except StorageConflict:
                previous = self._observations.get(key)
        if previous is None or previous.value["evidence"] != evidence:
            raise Conflict("window ID is already bound to different observation evidence")
        return _view(previous)

    def get(self, *, store_id, zone_id, window_id, grants=()) -> Observation | None:
        _require(grants, "coldchain.read")
        record = self._observations.get(_key(store_id, zone_id, window_id))
        return None if record is None else _view(record)

    def pending(self, *, store_id, grants=()):
        """Yield observations awaiting review for one authorized store."""
        _require(grants, "coldchain.read")
        prefix = identifier(store_id, "store ID") + "/"
        return self._pending(prefix)

    def _pending(self, prefix):
        after = ""
        while True:
            page = self._observations.list(prefix=prefix, after=after)
            for record in page.rows:
                if record.value["status"] == "needs_review":
                    yield _view(record)
            after = page.next_after
            if after is None:
                return

    def review(self, *, store_id, zone_id, window_id, expected_revision, reviewer,
               evidence_ref, decisions, grants=()) -> Observation:
        _require(grants, "coldchain.review")
        key = _key(store_id, zone_id, window_id)
        reviewer = identifier(reviewer, "reviewer")
        evidence_ref = identifier(evidence_ref, "review evidence reference")
        integer(expected_revision, "expected revision", floor=1)
        record = self._observations.get(key)
        if record is None or record.value["status"] == "no_incident":
            raise ValueError("window has no incident to review")
        data = record.value
        if reviewer == data["evidence"]["collector"]:
            raise CapabilityError("the collector cannot approve the incident review")
        hold_ids = {row["hold_id"] for row in data["hold_candidates"]}
        if not isinstance(decisions, dict) or set(decisions) != hold_ids or any(
            decision not in ("keep_held", "request_removal", "request_release")
            for decision in decisions.values()
        ):
            raise ValueError("provide a valid decision for each affected lot hold ID")
        review = {"reviewer": reviewer, "evidence_ref": evidence_ref, "decisions": decisions}
        if data["status"] == "reviewed":
            if any(data["review"][key] != value for key, value in review.items()):
                raise Conflict("incident already has a different decision")
            return _view(record)
        if record.revision != expected_revision:
            raise Conflict("observation revision changed; reload before reviewing")
        data.update(status="reviewed", review={**review, "at": datetime.now(timezone.utc).isoformat()})
        try:
            return _view(self._observations.put(key, data, expected=expected_revision))
        except StorageConflict as error:
            raise Conflict("observation revision changed; reload before reviewing") from error
