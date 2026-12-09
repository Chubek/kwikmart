"""Portable KwikMart storage contracts and reference adapters (stdlib only)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
import json
import sqlite3
from threading import RLock
from typing import Any, Callable, Mapping

__all__ = [
    "Adapter", "CapabilityError", "Conflict", "FixtureTransport", "MemoryAdapter",
    "Model", "Page", "Placement", "Record", "Registry", "RemoteAdapter",
    "SQLiteAdapter", "StorageError", "Store", "default_registry",
]

_MAX_JSON = 1024 * 1024
_MAX_LIMIT = 1000


class StorageError(Exception):
    """Storage contract error."""


class CapabilityError(StorageError):
    """The provider does not implement the requested model or placement."""


class Conflict(StorageError):
    """The record revision no longer equals the requested revision."""
    def __init__(self, expected: int, actual: int):
        self.expected = expected
        self.actual = actual
        super().__init__(f"revision conflict: expected {expected}, found {actual}")


class Model(str, Enum):
    SQL = "sql"
    DOCUMENT = "document"
    KV = "kv"


class Placement(str, Enum):
    LOCAL = "local"
    LAN = "lan"
    SAAS = "saas"


@dataclass(frozen=True)
class Record:
    key: str
    revision: int
    value: Any


@dataclass(frozen=True)
class Page:
    rows: tuple[Record, ...]
    next_after: str | None


def _identifier(value: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not value and not empty) or "\0" in value:
        raise ValueError("names and keys must be strings without NUL")
    try:
        if len(value.encode("utf-8")) > 1024:
            raise ValueError("name or key exceeds 1024 UTF-8 bytes")
    except UnicodeEncodeError as error:
        raise ValueError("name or key is not valid Unicode") from error
    return value


def _integer_text(value: int) -> str:
    """Encode any JSON integer without Python's configurable digit limit."""
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    value = abs(value)
    base = 10 ** 500
    chunks = []
    while value:
        value, remainder = divmod(value, base)
        chunks.append(remainder)
    return sign + str(chunks[-1]) + "".join(f"{chunk:0500d}" for chunk in reversed(chunks[:-1]))


def _parse_integer(text: str) -> int:
    """Parse a JSON integer in bounded pieces, bypassing Python's digit limit."""
    negative = text.startswith("-")
    digits = text[1:] if negative else text
    value = 0
    for offset in range(0, len(digits), 500):
        chunk = digits[offset:offset + 500]
        value = value * (10 ** len(chunk)) + int(chunk)
    return -value if negative else value


def _loads(payload: str) -> Any:
    return json.loads(payload, parse_int=_parse_integer)


def _payload(value: Any) -> str:
    # Validate exactly the JSON data model. Tuples, non-string keys and
    # non-finite floats are not silently changed at the API boundary.
    active = set()

    def check(node: Any, depth: int) -> None:
        if depth > 64:
            raise ValueError("JSON nesting exceeds 64 levels")
        if type(node) in (str, bool, int, float, type(None)):
            return
        if type(node) not in (dict, list) or id(node) in active:
            raise ValueError("expected an acyclic JSON value")
        active.add(id(node))
        if type(node) is dict:
            for key, child in node.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                check(child, depth + 1)
        else:
            for child in node:
                check(child, depth + 1)
        active.remove(id(node))

    check(value, 0)

    def encode(node: Any) -> str:
        if node is None:
            return "null"
        if node is True:
            return "true"
        if node is False:
            return "false"
        if type(node) is int:
            return _integer_text(node)
        if type(node) is float:
            return json.dumps(node, allow_nan=False, separators=(",", ":"))
        if type(node) is str:
            return json.dumps(node, ensure_ascii=True, separators=(",", ":"))
        if type(node) is list:
            return "[" + ",".join(encode(child) for child in node) + "]"
        return "{" + ",".join(
            encode(key) + ":" + encode(node[key]) for key in sorted(node)
        ) + "}"

    encoded = encode(value)
    if len(encoded) > _MAX_JSON:
        raise ValueError("JSON payload exceeds 1 MiB")
    return encoded


def _check_revision(expected: int | None, record: tuple[int, str] | None) -> None:
    actual = 0 if record is None else record[0]
    if expected is not None and expected != actual:
        raise Conflict(expected, actual)


class Adapter(ABC):
    """Provider implementation seam; values are validated JSON text."""
    models = frozenset(Model)

    @abstractmethod
    def read(self, space: tuple[str, str], key: str) -> tuple[int, str] | None:
        ...

    @abstractmethod
    def write(self, space: tuple[str, str], key: str, payload: str,
              expected: int | None) -> int:
        ...

    @abstractmethod
    def remove(self, space: tuple[str, str], key: str, expected: int | None) -> bool:
        ...

    @abstractmethod
    def scan(self, space: tuple[str, str], after: str, prefix: str,
             limit: int) -> list[tuple[str, int, str]]:
        """Return at most limit matches, keys strictly > after, ordered by key."""
        ...

    def close(self) -> None:
        """Release provider resources."""


class Store:
    """A model-specific namespace backed by an Adapter."""
    def __init__(self, adapter: Adapter, model: Model, namespace: str):
        self.model = Model(model)
        if self.model not in adapter.models:
            raise CapabilityError(f"adapter does not implement {self.model.value}")
        self._space = (self.model.value, _identifier(namespace))
        self._adapter = adapter

    @staticmethod
    def _expected(expected: int | None) -> int | None:
        if expected is not None and (type(expected) is not int or expected < 0):
            raise ValueError("expected revision must be None, zero or a positive integer")
        return expected

    def get(self, key: str) -> Record | None:
        key = _identifier(key)
        row = self._adapter.read(self._space, key)
        return None if row is None else Record(key, row[0], _loads(row[1]))

    def put(self, key: str, value: Any, *, expected: int | None = None) -> Record:
        key = _identifier(key)
        if self.model != Model.KV and type(value) is not dict:
            raise ValueError("SQL rows and documents must be JSON objects")
        payload = _payload(value)
        revision = self._adapter.write(self._space, key, payload, self._expected(expected))
        return Record(key, revision, _loads(payload))

    def delete(self, key: str, *, expected: int | None = None) -> bool:
        return self._adapter.remove(self._space, _identifier(key), self._expected(expected))

    def list(self, *, prefix: str = "", after: str = "", limit: int = 100) -> Page:
        if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
            raise ValueError("limit must be an integer from 1 through 1000")
        rows = self._adapter.scan(self._space, _identifier(after, empty=True),
                                  _identifier(prefix, empty=True), limit + 1)
        visible = tuple(Record(k, rev, _loads(payload))
                        for k, rev, payload in rows[:limit])
        return Page(visible, visible[-1].key if len(rows) > limit else None)

    def find_equal(self, field: tuple[str, ...], value: Any, *, limit: int = 100) -> tuple[Record, ...]:
        """Portable SQL-row/document equality lookup; no native SQL dialect implied."""
        if self.model == Model.KV:
            raise CapabilityError("field lookup is not a KV capability")
        if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
            raise ValueError("limit must be an integer from 1 through 1000")
        if (type(field) is not tuple or not 1 <= len(field) <= 64
                or any(not isinstance(part, str) for part in field)):
            raise ValueError("field must be a nonempty tuple of strings")
        if self.model == Model.SQL and len(field) != 1:
            raise CapabilityError("portable SQL row lookup takes exactly one column")
        encoded = _payload(value)
        missing = object()
        results = []
        after = ""
        while True:
            page = self.list(after=after)
            for record in page.rows:
                current = record.value
                for part in field:
                    current = current.get(part, missing) if type(current) is dict else missing
                if current is not missing and _payload(current) == encoded:
                    results.append(record)
                    if len(results) >= limit:
                        return tuple(results)
            if page.next_after is None:
                return tuple(results)
            after = page.next_after

    def close(self) -> None:
        self._adapter.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


class MemoryAdapter(Adapter):
    """One process-local provider; no persistence or replication."""
    def __init__(self):
        self._rows: dict[tuple[str, str], dict[str, tuple[int, str]]] = {}
        self._revision = 0
        self._lock = RLock()

    def read(self, space, key):
        with self._lock:
            return self._rows.get(space, {}).get(key)

    def write(self, space, key, payload, expected):
        with self._lock:
            rows = self._rows.setdefault(space, {})
            _check_revision(expected, rows.get(key))
            self._revision += 1
            rows[key] = (self._revision, payload)
            return self._revision

    def remove(self, space, key, expected):
        with self._lock:
            rows = self._rows.get(space, {})
            _check_revision(expected, rows.get(key))
            return rows.pop(key, None) is not None

    def scan(self, space, after, prefix, limit):
        with self._lock:
            rows = self._rows.get(space, {})
            return [(key, *rows[key])
                    for key in sorted(k for k in rows if k > after and k.startswith(prefix))[:limit]]


class SQLiteAdapter(Adapter):
    """Durable local reference provider with atomic revision preconditions."""
    def __init__(self, path: str):
        self._lock = RLock()
        self._db = sqlite3.connect(path, timeout=5.0, isolation_level=None,
                                   check_same_thread=False)
        self._closed = False
        with self._lock:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS kwikmart_storage_v1 (
                    model TEXT NOT NULL, namespace TEXT NOT NULL,
                    key TEXT COLLATE BINARY NOT NULL, revision INTEGER NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY (model, namespace, key)
                );
                CREATE TABLE IF NOT EXISTS kwikmart_storage_clock_v1 (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    revision INTEGER NOT NULL CHECK (revision >= 0)
                );
                INSERT OR IGNORE INTO kwikmart_storage_clock_v1 VALUES (1, 0);
            """)

    def read(self, space, key):
        with self._lock:
            return self._db.execute("""
                SELECT revision, payload FROM kwikmart_storage_v1
                WHERE model = ? AND namespace = ? AND key = ?
            """, (*space, key)).fetchone()

    def _transaction(self, operation):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                result = operation()
                self._db.commit()
                return result
            except BaseException:
                self._db.rollback()
                raise

    def write(self, space, key, payload, expected):
        def operation():
            _check_revision(expected, self.read(space, key))
            revision, = self._db.execute(
                "SELECT revision FROM kwikmart_storage_clock_v1 WHERE id = 1"
            ).fetchone()
            revision += 1
            self._db.execute("UPDATE kwikmart_storage_clock_v1 SET revision = ? WHERE id = 1",
                             (revision,))
            self._db.execute("""
                INSERT INTO kwikmart_storage_v1 VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (model, namespace, key) DO UPDATE SET
                    revision = excluded.revision, payload = excluded.payload
            """, (*space, key, revision, payload))
            return revision
        return self._transaction(operation)

    def remove(self, space, key, expected):
        def operation():
            _check_revision(expected, self.read(space, key))
            return self._db.execute("""
                DELETE FROM kwikmart_storage_v1
                WHERE model = ? AND namespace = ? AND key = ?
            """, (*space, key)).rowcount == 1
        return self._transaction(operation)

    def scan(self, space, after, prefix, limit):
        with self._lock:
            return self._db.execute("""
                SELECT key, revision, payload FROM kwikmart_storage_v1
                WHERE model = ? AND namespace = ? AND key > ?
                  AND substr(key, 1, length(?)) = ?
                ORDER BY key COLLATE BINARY LIMIT ?
            """, (*space, after, prefix, prefix, limit)).fetchall()

    def close(self):
        with self._lock:
            if not self._closed:
                self._db.close()
                self._closed = True


class FixtureTransport:
    """Serialized in-process request/response transport, not a network client."""
    def __init__(self, adapter: Adapter):
        self.adapter = adapter
        self.calls: list[dict] = []

    def __call__(self, request: bytes) -> bytes:
        op = json.loads(request)
        if op.get("version") != 1:
            raise StorageError("unknown fixture protocol version")
        model, namespace = op["space"]
        if Model(model) not in self.adapter.models:
            raise CapabilityError(f"fixture adapter does not implement {model}")
        self.calls.append({"operation": op["operation"], "space": (model, namespace)})
        dispatch = {
            "read": self.adapter.read, "write": self.adapter.write,
            "remove": self.adapter.remove, "scan": self.adapter.scan,
        }
        try:
            expected = dispatch[op["operation"]]
        except KeyError as error:
            raise StorageError("unknown fixture operation") from error
        try:
            response = {"value": expected((model, namespace), *op["args"])}
        except Conflict as error:
            response = {"conflict": [error.expected, error.actual]}
        return json.dumps({"version": 1, **response}, separators=(",", ":")).encode("utf-8")


class RemoteAdapter(Adapter):
    """Provider-supplied wire transport; no Internet or credentials by default."""
    def __init__(self, transport: Callable[[bytes], bytes], models=frozenset(Model)):
        self._transport = transport
        self.models = frozenset(Model(model) for model in models)

    @staticmethod
    def _revision(value, *, absent=False):
        if type(value) is not int or value < (0 if absent else 1):
            raise StorageError("storage protocol response has an invalid revision")
        return value

    @classmethod
    def _record(cls, values, model):
        if not isinstance(values, list) or len(values) != 2:
            raise StorageError("storage protocol response has an invalid record")
        revision, payload = values
        if not isinstance(payload, str):
            raise StorageError("storage protocol response has an invalid payload")
        try:
            decoded = _loads(payload)
            if model != Model.KV and type(decoded) is not dict:
                raise ValueError("expected an object payload")
            canonical = _payload(decoded)
        except (ValueError, RecursionError) as error:
            raise StorageError("storage protocol response has an invalid payload") from error
        return cls._revision(revision), canonical

    def _call(self, operation, space, *args):
        request = {"version": 1, "operation": operation, "space": space, "args": args}
        raw = self._transport(json.dumps(request).encode("utf-8"))
        if not isinstance(raw, bytes):
            raise StorageError("storage transport must return bytes")
        try:
            reply = json.loads(raw)
        except (ValueError, RecursionError) as error:
            raise StorageError("malformed storage protocol response") from error
        if not isinstance(reply, dict) or type(reply.get("version")) is not int or reply["version"] != 1:
            raise StorageError("unknown storage protocol version")
        if "conflict" in reply:
            conflict = reply["conflict"]
            if not isinstance(conflict, list) or len(conflict) != 2 or "value" in reply:
                raise StorageError("storage protocol response has an invalid conflict")
            raise Conflict(*(self._revision(r, absent=True) for r in conflict))
        if "value" not in reply:
            raise StorageError("storage protocol response is missing its value")
        return reply["value"]

    def read(self, space, key):
        result = self._call("read", space, key)
        return None if result is None else self._record(result, Model(space[0]))

    def write(self, space, key, payload, expected):
        return self._revision(self._call("write", space, key, payload, expected))

    def remove(self, space, key, expected):
        result = self._call("remove", space, key, expected)
        if type(result) is not bool:
            raise StorageError("storage protocol response has an invalid deletion result")
        return result

    def scan(self, space, after, prefix, limit):
        rows = self._call("scan", space, after, prefix, limit)
        if not isinstance(rows, list) or len(rows) > limit:
            raise StorageError("storage protocol response has an invalid scan result")
        checked = []
        previous = after
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                raise StorageError("storage protocol response has an invalid scan row")
            try:
                key = _identifier(row[0])
            except ValueError as error:
                raise StorageError("storage protocol response has an invalid key") from error
            if key <= previous or not key.startswith(prefix):
                raise StorageError("storage scan result does not match key ordering or prefix")
            checked.append((key, *self._record(row[1:], Model(space[0]))))
            previous = key
        return checked


@dataclass(frozen=True)
class _Provider:
    open: Callable[[Placement, Mapping[str, Any]], Adapter]
    placements: frozenset[Placement]


class Registry:
    """Opt-in provider registration; an unavailable placement never falls back."""
    def __init__(self):
        self._providers: dict[str, _Provider] = {}

    def register(self, name: str, factory: Callable[[Placement, Mapping[str, Any]], Adapter],
                 *, placements: set[Placement]) -> None:
        name = _identifier(name)
        if name in self._providers:
            raise ValueError(f"provider already registered: {name}")
        supported = frozenset(Placement(place) for place in placements)
        if not supported or not callable(factory):
            raise ValueError("provider must have a factory and at least one placement")
        self._providers[name] = _Provider(factory, supported)

    def open(self, provider: str, placement: Placement, model: Model, namespace: str,
             **options: Any) -> Store:
        _identifier(namespace)
        model, placement = Model(model), Placement(placement)
        registered = self._providers.get(provider)
        if registered is None or placement not in registered.placements:
            raise CapabilityError(f"provider {provider!r} is not registered for {placement.value}")
        adapter = registered.open(placement, options)
        try:
            return Store(adapter, model, namespace)
        except Exception:
            adapter.close()
            raise


def default_registry() -> Registry:
    registry = Registry()
    registry.register("memory", lambda _place, _config: MemoryAdapter(),
                      placements={Placement.LOCAL})
    registry.register("sqlite", lambda _place, config: SQLiteAdapter(config["path"]),
                      placements={Placement.LOCAL})
    return registry
