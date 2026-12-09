"""Integrator-owned v1 contract for optional transactional KV + outbox.

This is separate from the portable Adapter/RemoteAdapter contract: never
simulate a transaction with sequential portable writes or register this as a
live LAN/cloud provider. One trusted host process owns the emulator database
on local disk. The host authenticates the tenant and decides which clients may
read/write; clients receive a tenant-bound Journal, not an arbitrary tenant
selector per command. Providers must preserve atomicity and strong reads.

Public module: ``kwikmart_storage.journal`` exports ``Journal``,
``SQLiteJournalProvider`` (from ``._journal_sqlite``), and the types/errors
below. Journal APIs:

* ``Journal(provider, *, tenant)`` requires the exact ``CAPABILITY`` in
  provider.capabilities or raises existing storage CapabilityError. Validate
  tenant with the existing storage ``_identifier``. Provider lifecycle is
  caller-owned, so Journal never closes it.
* ``put(key, value, *, expected, operation_id, topic, event) -> Receipt``:
  expected=0 means key must be absent; positive expected must match; no
  unconditional writes. Validate ints (exclude bool) through signed 64-bit
  inclusive, and IDs/key/topic through storage ``_identifier``. Canonicalize
  both payloads through existing storage ``_payload``. Atomically put the KV
  record, append one outbox event, and retain command evidence. Use the event
  sequence as record revision for the successful put (same seq returned in
  Receipt.revision, prepended to event). Per-tenant operation ID covers all
  keys. Exact canonical replay returns the original receipt even if the key
  has advanced, without an extra event; differing payload, topic, expected
  revision or key under same ID raises OperationConflict. Replay check comes
  before revision check. A new revision mismatch raises existing Conflict.
* ``get(key) -> Record | None`` uses existing Storage Record with detached
  decoded JSON. ``events(*, after=0, limit=100) -> tuple[Event, ...]`` returns
  strictly increasing sequence order for the tenant, exclusive cursor,
  limit 1..1000 (bool invalid), gap tolerant. No global access, delete,
  subscriber ack, delivery guarantee or retention policy in this slice.

Backend API (canonical inputs):

* ``SQLiteJournalProvider(path)`` exposes ``capabilities`` (frozenset),
  ``commit(tenant, operation_id, key, expected, payload, topic, event_payload)
  -> Receipt``, ``read(tenant, key) -> (revision, payload) | None``,
  ``scan(tenant, after, limit) -> iterable of (sequence, operation_id, key,
  topic, event_payload)``. All payloads here are canonical JSON *text*.
  The wrapper validates inputs; a backend is an internal trusted boundary.
* Use a dedicated fresh or compatible SQLite database, with a distinct
  explicit schema-version record. Refuse an unsupported or unrecognized
  nonempty schema without changing it. Concurrency: use an actual SQLite
  write transaction for checking/replaying, appending, and upserting. Lock
  shared connection use, use parameter binding and close cleanly. Event
  sequence is monotone across acknowledged commits; tenant scans can have gaps.
* Provide idempotent ``close()`` and context-manager support. Inject no public
  test hooks. Storage/transport failure can leave outcome unknown: retry the
  exact same canonical command to discover whether it committed. Do not mask
  a revision conflict as a timeout. No async/background behavior.

SQLite recovery is local emulator evidence only. A host must recover the
consumer checkpoint alongside the data or deduplicate by tenant/operation ID;
restoring an older snapshot alone cannot undo effects that escaped its outbox.
"""
from dataclasses import dataclass
from typing import Any

from . import StorageError

CAPABILITY = "kwikmart.storage.transactional-outbox.v1"
MAX_SQLITE_INT = (1 << 63) - 1


class OperationConflict(StorageError):
    """The operation ID has already committed different canonical evidence."""


@dataclass(frozen=True)
class Receipt:
    operation_id: str
    key: str
    revision: int


@dataclass(frozen=True)
class Event:
    sequence: int
    operation_id: str
    key: str
    topic: str
    value: Any
