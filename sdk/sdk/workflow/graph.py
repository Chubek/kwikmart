"""Versioned JSON workflow definitions and deterministic graph validation."""

from collections import defaultdict, deque
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any


PORTS = {
    "trigger": ("out",),
    "action": ("out",),
    "branch": ("true", "false"),
    "approval": ("approved", "rejected"),
}
_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


def name(value: Any, label: str) -> str:
    if type(value) is not str or _NAME.fullmatch(value) is None:
        raise ValueError(f"{label} must be a 1–64 character identifier")
    return value


def json_object(value: Any, label: str, *, limit: int = 8192) -> str:
    if type(value) is not dict:
        raise ValueError(f"{label} must be a JSON object")

    remaining = limit

    def check(item, depth):
        nonlocal remaining
        remaining -= len(item) + 1 if type(item) is str else 1
        if remaining < 0:
            raise ValueError(f"{label} is too large")
        if depth > 32:
            raise ValueError(f"{label} exceeds 32 JSON levels or contains a cycle")
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError(f"{label} must use string keys")
                check(key, depth)
                check(child, depth + 1)
        elif type(item) is list:
            for child in item:
                check(child, depth + 1)
        elif type(item) not in (str, bool, int, float, type(None)):
            raise ValueError(f"{label} must contain only JSON values")

    check(value, 0)
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    if len(encoded) > limit:
        raise ValueError(f"{label} is too large")
    return encoded


@dataclass(frozen=True)
class _Node:
    id: str
    kind: str
    config: str
    action: str | None


@dataclass(frozen=True)
class _Edge:
    source: str
    target: str
    port: str


class Workflow:
    """Validate a version-1 JSON graph before a host can execute it."""

    def __init__(self, definition: dict):
        encoded = json_object(definition, "workflow", limit=131072)
        definition = json.loads(encoded)
        if definition.keys() != {"version", "id", "nodes", "edges"}:
            raise ValueError("workflow requires version, id, nodes and edges")
        if type(definition["version"]) is not int or definition["version"] != 1:
            raise ValueError("unsupported workflow version")
        self._id = name(definition["id"], "workflow ID")
        self._digest = hashlib.sha256(encoded.encode()).hexdigest()

        raw_nodes, raw_edges = definition["nodes"], definition["edges"]
        if type(raw_nodes) is not list or not 1 <= len(raw_nodes) <= 64:
            raise ValueError("workflow must have 1–64 nodes")
        if type(raw_edges) is not list or len(raw_edges) > 256:
            raise ValueError("workflow must have at most 256 edges")
        nodes = {}
        for raw in raw_nodes:
            node = _parse_node(raw)
            if node.id in nodes:
                raise ValueError(f"duplicate node {node.id}")
            nodes[node.id] = node
        triggers = [node for node in nodes.values() if node.kind == "trigger"]
        if len(triggers) != 1:
            raise ValueError("workflow requires exactly one trigger")
        self._event_type = json.loads(triggers[0].config)["event"]

        incoming, outgoing = defaultdict(list), defaultdict(list)
        edges = set()
        for raw in raw_edges:
            edge = _parse_edge(raw, nodes)
            if edge in edges:
                raise ValueError("duplicate workflow edge")
            edges.add(edge)
            incoming[edge.target].append(edge)
            outgoing[edge.source].append(edge)
        for node in nodes.values():
            parents = incoming[node.id]
            if (node.kind == "trigger") == bool(parents):
                raise ValueError("only the trigger may have no incoming edges")
            if node.kind in ("branch", "approval") and len({edge.source for edge in parents}) != 1:
                raise ValueError(f"{node.kind} requires one upstream node")

        remaining = {node: len(parents) for node, parents in incoming.items()}
        queue = deque([triggers[0].id])
        ordered = []
        while queue:
            current = queue.popleft()
            ordered.append(nodes[current])
            for edge in outgoing[current]:
                remaining[edge.target] -= 1
                if remaining[edge.target] == 0:
                    queue.append(edge.target)
        if len(ordered) != len(nodes):
            raise ValueError("workflow contains a cycle or nodes unreachable from the trigger")
        self._nodes = tuple(ordered)
        self._incoming = {node: tuple(parents) for node, parents in incoming.items()}

    @property
    def id(self) -> str:
        return self._id

    @property
    def event_type(self) -> str:
        return self._event_type


def _parse_node(raw):
    if type(raw) is not dict or not {"id", "kind"} <= raw.keys() <= {
        "id", "kind", "config", "action",
    }:
        raise ValueError("invalid workflow node fields")
    node_id = name(raw["id"], "node ID")
    kind = name(raw["kind"], "node kind")
    if kind not in PORTS:
        raise ValueError(f"unknown node kind {kind}")
    config = raw.get("config", {})
    encoded = json_object(config, f"{node_id} config")
    action = None
    if kind == "action":
        action = name(raw.get("action"), "registered action")
    elif "action" in raw:
        raise ValueError("only action nodes may name a registered action")
    if kind == "trigger":
        if config.keys() != {"event"}:
            raise ValueError("trigger config requires an event name")
        name(config["event"], "event name")
    elif kind == "branch":
        path = config.get("path")
        if (config.keys() != {"path", "equals"} or type(path) is not list
                or not path or any(type(part) is not str or not part for part in path)):
            raise ValueError("branch config requires an object path and an equals value")
    elif kind == "approval" and config:
        raise ValueError("approval nodes do not take config")
    return _Node(node_id, kind, encoded, action)


def _parse_edge(raw, nodes):
    if type(raw) is not dict or not {"from", "to"} <= raw.keys() <= {"from", "to", "port"}:
        raise ValueError("invalid workflow edge fields")
    source = name(raw["from"], "edge source")
    target = name(raw["to"], "edge target")
    if source not in nodes or target not in nodes:
        raise ValueError("workflow edge references an unknown node")
    port = name(raw.get("port", "out"), "edge port")
    if port not in PORTS[nodes[source].kind]:
        raise ValueError(f"invalid port {port} for node {source}")
    return _Edge(source, target, port)
