"""Host-driven, checkpointed workflow automation for KwikMart."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Callable, Iterable

from ..storage.kwikmart_storage import Conflict as StorageConflict
from ..storage.kwikmart_storage import Model, Record, Store
from .graph import Workflow, json_object, name

__all__ = [
    "ActionRegistry", "CapabilityError", "Invocation", "Run", "RunConflict", "Runner",
    "Workflow",
]


class RunConflict(Exception):
    """The run inputs, approval or checkpoint no longer match."""


class CapabilityError(Exception):
    """The host did not grant a capability required by this node."""


@dataclass(frozen=True)
class Invocation:
    store_id: str
    actor: str
    workflow_id: str
    run_id: str
    node_id: str
    attempt: int
    operation_key: str


@dataclass(frozen=True)
class Run:
    revision: int
    status: str
    active_node: str | None
    steps: dict


@dataclass(frozen=True)
class _Action:
    capability: str
    handler: Callable[[Invocation, dict, dict], dict]
    replay_safe: bool


class ActionRegistry:
    """Actions are trusted callables installed by the host, never by JSON."""

    def __init__(self):
        self._actions: dict[str, _Action] = {}

    def register(self, action: str, capability: str, handler: Callable, *, replay_safe=False):
        action = name(action, "action name")
        capability = name(capability, "action capability")
        if action in self._actions:
            raise ValueError(f"action already registered: {action}")
        if not callable(handler) or type(replay_safe) is not bool:
            raise ValueError("expected an action callable and a boolean replay_safe flag")
        self._actions[action] = _Action(capability, handler, replay_safe)

    def _get(self, action):
        if action not in self._actions:
            raise ValueError(f"unregistered workflow action: {action}")
        return self._actions[action]


def _key(store_id, run_id):
    return f"{name(store_id, 'store ID')}/{name(run_id, 'run ID')}"


def _view(record: Record) -> Run:
    state = record.value
    return Run(record.revision, state["status"], state["active_node"], deepcopy(state["steps"]))


def _grants(grants: Iterable[str]) -> frozenset[str]:
    if isinstance(grants, str):
        raise ValueError("grants must be a collection of capability names")
    return frozenset(name(value, "capability grant") for value in grants)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _finish(state, node, port, output, **evidence):
    state["steps"][node] = {"status": "done", "port": port, "output": output, **evidence}
    state.update(status="ready", active_node=None)


def _branch(config, upstream):
    path = config["path"]
    value = upstream
    for key in path:
        if type(value) is not dict or key not in value:
            return "false"
        value = value[key]
    # Canonical JSON keeps true distinct from 1, and a missing field from null.
    actual = json.dumps(value, sort_keys=True, separators=(",", ":"))
    expected = json.dumps(config["equals"], sort_keys=True, separators=(",", ":"))
    return "true" if actual == expected else "false"


class Runner:
    """Execute a graph using a revision-aware KwikMart KV adapter."""

    def __init__(self, adapter, registry: ActionRegistry):
        self._runs = Store(adapter, Model.KV, "kwikmart.workflow.v1")
        self._registry = registry

    def get(self, *, store_id: str, run_id: str) -> Run | None:
        record = self._runs.get(_key(store_id, run_id))
        return None if record is None else _view(record)

    def _save(self, key, state, expected):
        try:
            return self._runs.put(key, state, expected=expected)
        except StorageConflict as error:
            raise RunConflict("workflow checkpoint changed; reload the run") from error

    def _load(self, workflow, key):
        record = self._runs.get(key)
        if record is None:
            raise ValueError("unknown workflow run")
        state = record.value
        if (state["workflow_id"], state["definition"]) != (workflow.id, workflow._digest):
            raise RunConflict("workflow definition changed for an existing run")
        return record, state

    def run(self, workflow: Workflow, *, store_id: str, run_id: str, actor: str,
            event: dict, event_type: str = "manual", grants: Iterable[str] = (),
            retry_failed: bool = False) -> Run:
        """Start or continue an event; only explicitly replay-safe actions can retry."""
        if type(retry_failed) is not bool:
            raise ValueError("retry_failed must be a boolean")
        key = _key(store_id, run_id)
        actor = name(actor, "actor")
        if event_type != workflow.event_type:
            raise ValueError("event type does not match the workflow trigger")
        event_text = json_object(event, "event")
        grants = _grants(grants)
        record = self._runs.get(key)
        if record is None:
            record = self._save(key, {
                "workflow_id": workflow.id, "definition": workflow._digest, "actor": actor,
                "event": event_text, "status": "ready", "active_node": None, "steps": {},
            }, 0)
        state = record.value
        if (state["workflow_id"], state["definition"], state["actor"], state["event"]) != (
            workflow.id, workflow._digest, actor, event_text,
        ):
            raise RunConflict("run ID is already bound to different inputs")
        if state["status"] in ("complete", "waiting", "running"):
            return _view(record)
        if state["status"] == "failed" and not retry_failed:
            return _view(record)

        steps = state["steps"]
        for node in workflow._nodes:
            previous = steps.get(node.id, {})
            if previous.get("status") in ("done", "skipped"):
                continue
            inputs = {
                edge.source: steps[edge.source]["output"]
                for edge in workflow._incoming[node.id]
                if steps[edge.source].get("port") == edge.port
            }
            if node.kind == "trigger":
                _finish(state, node.id, "out", json.loads(event_text))
            elif not inputs:
                steps[node.id] = {"status": "skipped"}
            elif node.kind == "branch":
                upstream = next(iter(inputs.values()))
                _finish(state, node.id, _branch(json.loads(node.config), upstream), upstream)
            elif node.kind == "approval":
                state.update(status="waiting", active_node=node.id)
            else:
                action = self._registry._get(node.action)
                if action.capability not in grants:
                    raise CapabilityError(f"node {node.id} requires {action.capability}")
                attempt = previous.get("attempt", 0) + 1
                if attempt > 1 and not action.replay_safe:
                    raise RunConflict(f"action {node.action} does not allow retry")
                evidence = {"attempt": attempt, "started_at": _now()}
                state.update(status="running", active_node=node.id)
                steps[node.id] = {"status": "running", **evidence}
                record = self._save(key, state, record.revision)
                operation = hashlib.sha256(
                    f"{key}/{workflow.id}/{node.id}".encode()
                ).hexdigest()
                context = Invocation(store_id, actor, workflow.id, run_id, node.id, attempt, operation)
                try:
                    output = action.handler(context, deepcopy(inputs), json.loads(node.config))
                    output = json.loads(json_object(output, "action output"))
                except Exception:
                    # Handlers may put sensitive provider data in exceptions.
                    state["status"] = "failed"
                    steps[node.id] = {
                        "status": "failed", "error": "action_failed", "finished_at": _now(), **evidence,
                    }
                else:
                    _finish(state, node.id, "out", output, finished_at=_now(), **evidence)
            record = self._save(key, state, record.revision)
            if state["status"] in ("waiting", "failed"):
                return _view(record)

        state["status"] = "complete"
        return _view(self._save(key, state, record.revision))

    def decide(self, workflow: Workflow, *, store_id: str, run_id: str, node_id: str,
               reviewer: str, approved: bool, grants: Iterable[str] = ()) -> Run:
        """Record one decision, bound to the exact waiting approval node."""
        if "workflow.approve" not in _grants(grants):
            raise CapabilityError("workflow approval requires workflow.approve")
        key = _key(store_id, run_id)
        node_id = name(node_id, "approval node ID")
        reviewer = name(reviewer, "reviewer")
        if type(approved) is not bool:
            raise ValueError("approved must be boolean")
        record, state = self._load(workflow, key)
        if reviewer == state["actor"]:
            raise CapabilityError("the initiating actor cannot approve this run")
        decision = {"reviewer": reviewer, "approved": approved}
        previous = state["steps"].get(node_id, {}).get("decision")
        if previous is not None:
            if decision != previous:
                raise RunConflict("the approval already has a different decision")
            return _view(record)
        if state["status"] != "waiting" or state["active_node"] != node_id:
            raise RunConflict("run is not waiting for that approval")
        inputs = {
            edge.source: state["steps"][edge.source]["output"]
            for edge in workflow._incoming[node_id]
            if state["steps"][edge.source].get("port") == edge.port
        }
        _finish(state, node_id, "approved" if approved else "rejected", next(iter(inputs.values())),
                decision=decision, decided_at=_now())
        return _view(self._save(key, state, record.revision))

    def recover_interrupted(self, workflow: Workflow, *, store_id: str, run_id: str,
                            expected_revision: int, grants: Iterable[str] = ()) -> Run:
        """Mark an abandoned invocation failed after the host stops its old executor."""
        if "workflow.recover" not in _grants(grants):
            raise CapabilityError("interruption recovery requires workflow.recover")
        key = _key(store_id, run_id)
        record, state = self._load(workflow, key)
        if type(expected_revision) is not int or expected_revision != record.revision:
            raise RunConflict("workflow checkpoint changed; reload the run")
        if state["status"] != "running":
            raise RunConflict("run has no interrupted invocation")
        node = state["active_node"]
        state["steps"][node].update(status="failed", error="interrupted", finished_at=_now())
        state["status"] = "failed"
        return _view(self._save(key, state, expected_revision))
