"""Local SQLite backend for the transactional KV and outbox journal."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import json
from os import PathLike
import sqlite3
from threading import Lock
from typing import Iterator

from . import Conflict, StorageError
from ._journal_contract import CAPABILITY, OperationConflict, Receipt

_SCHEMA_VERSION = 1
# The outbox row also retains the canonical command evidence for replay.
_SCHEMA = {
    "kwikmart_journal_meta": ("table", """CREATE TABLE kwikmart_journal_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL
    )"""),
    "kwikmart_journal_events": ("table", """CREATE TABLE kwikmart_journal_events (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant TEXT NOT NULL,
        operation_id TEXT NOT NULL,
        key TEXT NOT NULL,
        write_evidence TEXT NOT NULL,
        topic TEXT NOT NULL,
        event_payload TEXT NOT NULL,
        UNIQUE (tenant, operation_id)
    )"""),
    "kwikmart_journal_event_cursor": ("index", """CREATE INDEX kwikmart_journal_event_cursor
        ON kwikmart_journal_events (tenant, sequence)"""),
    "kwikmart_journal_records": ("table", """CREATE TABLE kwikmart_journal_records (
        tenant TEXT NOT NULL,
        key TEXT NOT NULL,
        revision INTEGER NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (tenant, key)
    )"""),
}


class SQLiteJournalProvider:
    """A caller-owned connection to a dedicated local journal database."""

    capabilities = frozenset({CAPABILITY})

    def __init__(self, path: str | PathLike[str]):
        self._lock = Lock()
        try:
            self._db: sqlite3.Connection | None = sqlite3.connect(
                path, timeout=5.0, isolation_level=None, check_same_thread=False
            )
        except sqlite3.Error as error:
            raise StorageError("could not open SQLite journal") from error
        try:
            with self._connection() as db:
                db.execute("PRAGMA synchronous = FULL")
            with self._transaction() as db:
                self._initialize(db)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        # Check under the same write lock that protects initialization, so two
        # openers cannot both decide that the database is fresh.
        catalog = db.execute("SELECT name, type, sql FROM sqlite_master").fetchall()
        if not catalog:
            if any(db.execute(f"PRAGMA {pragma}").fetchone()[0]
                   for pragma in ("application_id", "user_version")):
                raise StorageError("unrecognized SQLite journal schema")
            for _, ddl in _SCHEMA.values():
                db.execute(ddl)
            db.execute("INSERT INTO kwikmart_journal_meta VALUES (1, ?)",
                       (_SCHEMA_VERSION,))
            return

        schema = {name: (kind, ddl) for name, kind, ddl in catalog
                  if not name.startswith("sqlite_")}
        if schema.get("kwikmart_journal_meta") != _SCHEMA["kwikmart_journal_meta"]:
            raise StorageError("unrecognized SQLite journal schema")
        versions = db.execute("SELECT id, version FROM kwikmart_journal_meta").fetchall()
        if versions != [(1, _SCHEMA_VERSION)]:
            raise StorageError("unsupported or missing SQLite journal schema version")
        # Check definitions, not just names: a trigger or missing constraint
        # could otherwise change the semantics of an acknowledged commit.
        if schema != _SCHEMA:
            raise StorageError("unrecognized SQLite journal schema")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._db is None:
                raise StorageError("SQLite journal is closed")
            try:
                yield self._db
            except sqlite3.Error as error:
                raise StorageError("SQLite journal operation failed") from error

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    try:
                        db.execute("ROLLBACK")
                    except sqlite3.Error:
                        # Do not let a failed rollback expose uncommitted state
                        # or replace the original exception.
                        self._db = None
                        with suppress(sqlite3.Error):
                            db.close()
                raise

    def commit(self, tenant: str, operation_id: str, key: str, expected: int,
               payload: str, topic: str, event_payload: str) -> Receipt:
        # Keep payload as text inside the evidence, so JSON values that compare
        # equal after decoding (such as 1 and 1.0) remain distinct commands.
        evidence = json.dumps([expected, payload], separators=(",", ":"))
        with self._transaction() as db:
            prior = db.execute("""
                SELECT sequence, key, write_evidence, topic, event_payload
                FROM kwikmart_journal_events WHERE tenant = ? AND operation_id = ?
            """, (tenant, operation_id)).fetchone()
            if prior is not None:
                if prior[1:] != (key, evidence, topic, event_payload):
                    raise OperationConflict("operation ID has different command evidence")
                return Receipt(operation_id, key, prior[0])

            record = db.execute("""
                SELECT revision FROM kwikmart_journal_records WHERE tenant = ? AND key = ?
            """, (tenant, key)).fetchone()
            actual = 0 if record is None else record[0]
            if expected != actual:
                raise Conflict(expected, actual)

            event = db.execute("""
                INSERT INTO kwikmart_journal_events
                    (tenant, operation_id, key, write_evidence, topic, event_payload)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (tenant, operation_id, key, evidence, topic, event_payload))
            revision = event.lastrowid
            assert revision is not None  # The event sequence is the inserted rowid.
            db.execute("""
                INSERT INTO kwikmart_journal_records (tenant, key, revision, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (tenant, key) DO UPDATE SET
                    revision = excluded.revision, payload = excluded.payload
            """, (tenant, key, revision, payload))
            return Receipt(operation_id, key, revision)

    def read(self, tenant: str, key: str) -> tuple[int, str] | None:
        with self._connection() as db:
            return db.execute("""
                SELECT revision, payload FROM kwikmart_journal_records WHERE tenant = ? AND key = ?
            """, (tenant, key)).fetchone()

    def scan(self, tenant: str, after: int, limit: int) -> list[tuple[int, str, str, str, str]]:
        with self._connection() as db:
            return db.execute("""
                SELECT sequence, operation_id, key, topic, event_payload
                FROM kwikmart_journal_events WHERE tenant = ? AND sequence > ?
                ORDER BY sequence LIMIT ?
            """, (tenant, after, limit)).fetchall()

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def __enter__(self) -> SQLiteJournalProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
