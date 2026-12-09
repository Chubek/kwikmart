# Transactional KV and outbox (v1)

The journal is an optional storage contract for a host that needs to change a
JSON record and record an outbox event in the **same transaction**. It is not
part of the [portable storage API](README.md). Use
`kwikmart_storage.journal.Journal` with a provider advertising the exact
`kwikmart.storage.transactional-outbox.v1` capability; otherwise construction
raises `kwikmart_storage.CapabilityError`. Do not emulate this transaction with
sequential `Store` or `RemoteAdapter` writes. The reference
`SQLiteJournalProvider` is a server-local emulator, not a deployed LAN or cloud
service or a portable wire protocol.

## Commands and reads

- `Journal(provider, tenant=...)` binds a journal to one tenant. The host owns
  the provider lifecycle. Use the provider as a context manager or call its
  idempotent `close()` after all journals using it have stopped.
- `put(key, value, expected=..., operation_id=..., topic=..., event=...)`
  atomically writes the KV value, appends one event, and retains the command
  evidence. `expected=0` requires an absent key; a positive value must match the
  current revision. There is no unconditional write. The returned `Receipt`
  contains `operation_id`, `key`, and `revision`. This revision is the sequence
  of the event appended by that write. New commits advance the sequence in
  this database history; a replay does not.
- Operation IDs are unique **per tenant across all keys**. An exact canonical
  replay returns the original receipt without changing the current record or
  appending another event, even if the record has advanced. For a committed ID,
  changing the key, expected revision, topic, record value, or event value raises
  `OperationConflict`. This check precedes the revision check. For a new ID a
  stale precondition raises `kwikmart_storage.Conflict(expected, actual)`, where
  `actual=0` means absence.
- After an ambiguous storage or transport failure, retain and retry the **same
  command** with the same tenant and operation ID, including the original
  `expected`. Do not fetch a new revision or change IDs to resolve an unknown
  outcome. A definite revision conflict is not a timeout; resolve it at the
  application level before forming a new command. Replay evidence is only as
  current as the database being used; an older restore can lose it.
- `get(key)` returns a `Record` with detached decoded JSON, or `None` for an
  absent key. A stored JSON null is a record whose `value` is `None`.
- `events(after=0, limit=100)` returns a tuple of tenant-local results in
  strictly increasing sequence order. Each `Event` has `sequence`,
  `operation_id`, `key`, `topic`, and the decoded event as `value`. `after` is
  exclusive. Advance to the sequence of the last event actually processed,
  not by adding the number of events read. Sequences can have gaps within a
  tenant. An empty page means no more events visible to that read; successive
  reads need not share a snapshot.

Tenant, key, operation ID and topic must be nonempty valid Unicode strings
without NUL and at most 1024 UTF-8 bytes. `expected` and `after` are integers
from 0 through `2**63 - 1`; `limit` is an integer from 1 through 1000. Booleans
are not valid for these integer arguments. Each payload has a separate 1 MiB
canonical JSON limit and a maximum nesting depth of 64. Use acyclic JSON
values with string object keys and finite numbers. Replay compares canonical
JSON, so object insertion order does not matter, but `true`, `1`, and `1.0`
are distinct.

## Host responsibilities and compatibility

Run one trusted host process against a dedicated database on local disk, not a
shared LAN mount. The host derives the tenant from authenticated context and
authorizes reads and writes before handing out a tenant-bound journal or
calling it on a client's behalf. Do not expose the provider's raw tenant
arguments or trust a tenant selector supplied per command. The SDK does not
supply authentication, client transport, or authorization. Restrict database,
sidecar, and backup access, and keep sensitive payloads out of diagnostics.

Use a new database or an explicitly compatible journal database. The provider
uses a distinct schema-version record and must reject unsupported or
unrecognized nonempty schemas without modifying them. A portable
`SQLiteAdapter` database is not a journal database. Do not edit the schema
marker to force an open or assume that a newer database can be downgraded.
Test schema and consumer payload compatibility on an isolated copy before
cutover; if the version or expected state cannot be verified, stop. The v1
capability does not version the application-defined event bodies or topics.
Keep revisions and cursors scoped to their database history; tokens cached
before a restore or provider replacement are not safe to reuse blindly.
Another provider must preserve atomic writes and strong reads, not merely
return the same types.

There is no global scan, delete, acknowledgement API, background delivery,
retention policy, or promise of exactly-once effects. The host must plan for
outbox and command-evidence growth; deleting that evidence by hand can break
replay. A consumer should keep its own durable checkpoint per tenant and
consumer and advance it only after the effect is durable. Where possible,
commit the effect and checkpoint together; otherwise make redelivery safe,
for example by durably deduplicating on `(tenant, operation_id)` in the
receiving system. A failure between effect and checkpoint can replay the
same event.

## Replay across a process restart

Run from the repository root with Python 3.10+ and assertions enabled. Both
processes use the same temporary database. The first writes two updates to
one key; the second replays the first command and checks that the current
record and the two events are unchanged.

```sh
(
set -eu
export PYTHONPATH=sdk/sdk/storage
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 -B - "$work/journal.sqlite" <<'PY'
import sys
from kwikmart_storage.journal import Journal, SQLiteJournalProvider

with SQLiteJournalProvider(sys.argv[1]) as provider:
    journal = Journal(provider, tenant="store-1")
    first = journal.put("sku-100", {"on_hand": 4, "unit": "each"}, expected=0,
                        operation_id="receive-1", topic="stock.changed",
                        event={"delta": 4})
    latest = journal.put("sku-100", {"on_hand": 3, "unit": "each"},
                         expected=first.revision, operation_id="sale-1",
                         topic="stock.changed", event={"delta": -1})
    assert 0 < first.revision < latest.revision
PY
python3 -B - "$work/journal.sqlite" <<'PY'
import sys
from kwikmart_storage.journal import Journal, SQLiteJournalProvider

with SQLiteJournalProvider(sys.argv[1]) as provider:
    journal = Journal(provider, tenant="store-1")
    before = journal.events()
    assert [e.operation_id for e in before] == ["receive-1", "sale-1"]
    replay = journal.put("sku-100", {"unit": "each", "on_hand": 4}, expected=0,
                         operation_id="receive-1", topic="stock.changed",
                         event={"delta": 4})
    assert (replay.operation_id, replay.key, replay.revision) == (
        "receive-1", "sku-100", before[0].sequence
    )
    saved = journal.get("sku-100")
    assert saved.value == {"on_hand": 3, "unit": "each"}
    assert saved.revision == before[1].sequence
    assert journal.events() == before
    assert journal.events(after=replay.revision, limit=1) == before[1:]
    other = Journal(provider, tenant="store-2")
    assert other.get("sku-100") is None and other.events() == ()
print("journal restart/replay: OK")
PY
)
```

## Server-local backup and restore

1. **Establish a recovery point.** Stop new writes and pause consumers at a
   known boundary. Drain in-flight commands and consumer work, accounting for
   ambiguous outcomes; persist the last successfully processed sequence for
   each tenant and consumer. Record the database identity, journal version,
   checkpoint set and recovery point together. Close the journal provider and
   keep the system quiescent until both the database and checkpoint copies
   have been captured.
2. **Take a SQLite-aware backup.** On the host, use Python's
   `sqlite3.Connection.backup()` from the source database (open an existing
   file in read-only URI mode so a bad path cannot create an empty source) into
   a new private destination database. Close both connections before publishing
   the backup. Bundle the corresponding consumer checkpoints and any local
   deduplication state needed for recovery. Do not copy just the main file of
   a running SQLite database: committed pages may reside in its WAL. Protect
   the bundle like the live database and retain a previous known-good copy.
3. **Verify before serving.** With the host stopped, restore into a fresh
   private directory on local disk, not on top of an open database or next to
   stale SQLite sidecars. Preserve the current database for investigation.
   Run `PRAGMA integrity_check` on the restored copy (expect `ok`), open it with
   the intended journal provider to check compatibility, and verify known
   records, event order and checkpoint correspondence. Rehearse replay on an
   isolated copy with external delivery disabled. Only switch the host and
   consumers to the restored database and its matched checkpoints after these
   checks and reconciliation succeed.
4. **Reconcile effects outside SQLite.** An older backup omits later commands
   and cannot undo already-delivered effects. A checkpoint from the newer
   history may skip restored or subsequently written events; a matched older
   checkpoint can still redeliver effects applied after the backup. Retain
   downstream deduplication evidence across the rollback or reconcile the
   effects explicitly before resuming consumption. Do not assume a sequence
   value from the lost history identifies the same operation on the restored
   path.

This procedure is for the local emulator. A successful replay fixture is not
validation of a live backup, a production disaster-recovery plan, or any
network provider.

## Conformance

Run storage acceptance from the repository root:

```sh
PYTHONPATH=sdk/sdk/storage python3 -B -m unittest discover -s sdk/sdk/storage/tests -v
```

Check that journal cases are discovered as well as portable storage cases; a
portable-only pass is not journal acceptance.
