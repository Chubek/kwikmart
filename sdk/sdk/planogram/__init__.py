"""Durable fixture plans and ordered shelf-reset evidence."""

from datetime import datetime
import json

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from ..supply.validate import integer
from . import contract, labels, layout, reset
from .contract import CapabilityError, Conflict, Observation

__all__ = ["CapabilityError", "Conflict", "Coordinator", "Observation"]


_RECORD_LIMIT = 1024 * 1024  # Storage SDK v1 canonical JSON payload limit.


def _json_length(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=True))


def _completion_id(value, label):
    value = str(contract.identifier(value, label))
    if _json_length(value) > contract.COMPLETION_ID_LENGTH + 2:
        raise ValueError(f"{label} exceeds the confirmation evidence size limit")
    return value


def _reserve_completion_space(data, version, tasks):
    # Each command adds one entry to commands and one ID to completed. The
    # standalone dict/list delimiters overcount any comma separators added.
    max_id = "x" * contract.COMPLETION_ID_LENGTH
    max_time = "9999-12-31T23:59:59.999999+00:00"
    bound = _json_length(data)
    for task in tasks:
        label = None
        if task["kind"] == "label":
            label = {"task_id": task["task_id"], "sku": task["slot"]["sku"],
                     "price_revision": contract.MAX_PRICE_INTEGER,
                     "amount_minor": contract.MAX_PRICE_INTEGER,
                     "currency": "XXX", "effective_at": max_time}
        bound += _json_length({max_id: {
            "version": version, "task_id": task["task_id"], "actor": max_id,
            "at": max_time, "label": label,
        }}) + _json_length([max_id])
        if bound > _RECORD_LIMIT:
            raise ValueError("reset cannot fit its completion evidence in the fixture record")


def _view(record: Record) -> Observation:
    return Observation(record.revision, record.value)


def _same_label(proposed, canonical):
    """Compare a flat label without Python's bool/int/float coercion."""
    if canonical is None:
        return proposed is None
    if type(proposed) is not dict or len(proposed) != len(canonical):
        return False
    return all(
        type(key) is str and key in canonical
        and type(value) is type(canonical[key]) and value == canonical[key]
        for key, value in proposed.items()
    )


def _same_command(proposed, recorded):
    return (recorded is not None
            and all(proposed[field] == recorded[field]
                    for field in ("version", "task_id", "actor", "at"))
            and _same_label(proposed["label"], recorded["label"]))


class Coordinator:
    """Persist one reset history per fixture using the Storage SDK.

    The trusted host must authenticate the actor and authorize store/fixture
    scope separately from these operation grants. It owns physical work,
    printing, inventory and the authoritative current price at confirmation.
    """

    def __init__(self, adapter):
        self._fixtures = Store(adapter, Model.KV, contract.SPACE)

    def _record(self, key):
        record = self._fixtures.get(key)
        if record is None:
            raise ValueError("fixture is not registered")
        return record

    @staticmethod
    def _check_revision(record, expected_revision):
        integer(expected_revision, "expected revision", floor=1)
        if record.revision != expected_revision:
            raise Conflict("fixture revision changed; reload before writing")

    def _save(self, key, data, expected, matches):
        try:
            return _view(self._fixtures.put(key, data, expected=expected))
        except StorageConflict as error:
            # A concurrent worker may have committed this same immutable work.
            record = self._fixtures.get(key)
            if record is not None and matches(record.value):
                return _view(record)
            raise Conflict("fixture changed during the operation") from error

    def register(self, *, store_id, fixture_id, plan, grants=()) -> Observation:
        """Seed the host's confirmed baseline without scheduling any work."""
        contract.require(grants, "planogram.register")
        key = contract.fixture_key(store_id, fixture_id)
        baseline = layout.normalize(plan)
        version = baseline["version"]

        def matches(data):
            return data["baseline_version"] == version and data["plans"][str(version)] == baseline

        record = self._fixtures.get(key)
        if record is not None:
            if matches(record.value):
                return _view(record)
            raise Conflict("fixture is already registered with a different baseline")
        data = {
            "store_id": str(store_id), "fixture_id": str(fixture_id),
            "baseline_version": version, "active_version": version,
            "plans": {str(version): baseline}, "resets": {}, "commands": {},
        }
        return self._save(key, data, 0, matches)

    def start(self, *, store_id, fixture_id, plan, at, expected_revision,
              grants=()) -> Observation:
        """Publish a new plan and capture the ordered tasks from its predecessor."""
        contract.require(grants, "planogram.start")
        key = contract.fixture_key(store_id, fixture_id)
        target = layout.normalize(plan)
        started_at = contract.iso(at, "at")
        version = target["version"]
        version_key = str(version)

        def matches(data):
            return version_key in data["resets"] and data["plans"][version_key] == target

        record = self._record(key)
        data = record.value
        if version_key in data["resets"]:
            if matches(data):
                return _view(record)
            raise Conflict("reset version is already bound to another plan")
        self._check_revision(record, expected_revision)
        active = data["active_version"]
        if version <= active:
            raise Conflict("target version must exceed the active version")
        prior_reset = data["resets"].get(str(active))
        if prior_reset is not None and prior_reset["status"] != "complete":
            raise Conflict("the active reset is unfinished")
        previous = data["plans"][str(active)]
        effective_at = datetime.fromisoformat(target["effective_at"])
        if effective_at > datetime.fromisoformat(started_at):
            raise ValueError("target plan is not yet effective")
        if effective_at < datetime.fromisoformat(previous["effective_at"]):
            raise ValueError("target plan cannot take effect before the active plan")
        tasks = reset.tasks(previous, target)
        data["active_version"] = version
        data["plans"][version_key] = target
        data["resets"][version_key] = {
            "status": "in_progress" if tasks else "complete",
            "started_at": started_at, "tasks": tasks, "completed": [],
        }
        _reserve_completion_space(data, version, tasks)
        return self._save(key, data, expected_revision, matches)

    def confirm(self, *, store_id, fixture_id, version, task_id, command_id, actor,
                at, expected_revision, label=None, current_price=None,
                grants=()) -> Observation:
        """Append evidence for the next task, or replay an existing command."""
        contract.require(grants, "planogram.confirm")
        key = contract.fixture_key(store_id, fixture_id)
        version = integer(version, "version", floor=1)
        task_id = str(contract.identifier(task_id, "task ID"))
        command_id = _completion_id(command_id, "command ID")
        command = {
            "version": version, "task_id": task_id,
            "actor": _completion_id(actor, "actor"),
            "at": contract.iso(at, "at"), "label": label,
        }

        def matches(data):
            return _same_command(command, data["commands"].get(command_id))

        record = self._record(key)
        data = record.value
        if command_id in data["commands"]:
            if matches(data):
                return _view(record)
            raise Conflict("command ID is already bound to different evidence")
        self._check_revision(record, expected_revision)
        if version != data["active_version"]:
            raise Conflict("only the active version can receive new evidence")
        active_reset = data["resets"].get(str(version))
        if active_reset is None or active_reset["status"] != "in_progress":
            raise Conflict("no work remains for the active version")
        completed = active_reset["completed"]
        tasks = active_reset["tasks"]
        task = tasks[len(completed)]
        if task_id != task["task_id"]:
            raise Conflict("only the next task can be confirmed")
        confirmed_at = datetime.fromisoformat(command["at"])
        if confirmed_at < datetime.fromisoformat(active_reset["started_at"]):
            raise ValueError("confirmation cannot precede reset start")
        if task["kind"] == "label":
            if not isinstance(label, dict):
                raise ValueError("label confirmation requires a label payload")
            draft = labels.draft(task, current_price, at=confirmed_at)
            if not _same_label(label, draft):
                raise Conflict("label does not match the current price draft")
            command["label"] = draft
        elif label is not None or current_price is not None:
            raise ValueError("only label tasks accept label or price data")
        data["commands"][command_id] = command
        completed.append(command_id)
        if len(completed) == len(tasks):
            active_reset["status"] = "complete"
        return self._save(key, data, expected_revision, matches)

    def get(self, *, store_id, fixture_id, grants=()) -> Observation | None:
        """Read the current observation for one exactly identified fixture."""
        contract.require(grants, "planogram.read")
        record = self._fixtures.get(contract.fixture_key(store_id, fixture_id))
        return None if record is None else _view(record)
