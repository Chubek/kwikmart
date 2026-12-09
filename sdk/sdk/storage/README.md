# KwikMart Cloud Storage Adapter SDK

A Python 3.10+ standard-library SDK for hosting KwikMart data **on a local
host, through a LAN provider, or through a SaaS provider**. It ships with a
working local SQLite adapter, a nonpersistent memory adapter, and an
in-process transport fixture for remote-provider development. It does not
ship live AWS, Azure, or LAN network implementations.

```sh
cd sdk/sdk/storage
make check
PYTHONPATH=. python3 -B examples/local_and_fixture.py
```

## Portable API

A store is one logical namespace in one storage model. The same key used in
different models or namespaces denotes different records.

| Model | Stored value | Portable query |
| --- | --- | --- |
| `Model.SQL` | Row represented as a JSON object; key is the primary key | `find_equal(("column",), value)` |
| `Model.DOCUMENT` | JSON object with nested documents and lists | `find_equal(("nested", "field"), value)` |
| `Model.KV` | Any JSON value, including null | Direct key lookup and prefix listing |

All models support `get`, `put`, `delete`, and sorted keyset `list`. This is a
small row/document/key-value contract, **not** portable SQL syntax, joins,
multi-record transactions, arbitrary predicates, or indexed field lookup.
SQLite stores rows in its own SQL schema; document lookup in this reference
implementation scans through records. Pagination and field scans are not
snapshots under concurrent writes.

```python
from kwikmart_storage import Model, Placement, default_registry

registry = default_registry()
with registry.open("sqlite", Placement.LOCAL, Model.SQL, "inventory",
                   path="kwikmart.sqlite") as inventory:
    saved = inventory.put("sku-100", {"on_hand": 4}, expected=0)
    saved = inventory.put(saved.key, {"on_hand": 3}, expected=saved.revision)
    assert inventory.get("sku-100").value["on_hand"] == 3
```

- `expected=None` is an unconditional write or delete. `expected=0` means
  the key must be absent. A positive integer must match the current record's
  revision. A mismatch raises `Conflict(expected, actual)`; absent has
  revision zero. An unconditional or absence-conditional delete of an
  absent key returns false.
- Revisions in the reference providers increase on successful writes and are
  not reused after deletion. Treat them as opaque tokens from one backend;
  a server replacement or migration must not reuse live tokens accidentally.
- A missing record returns `None`; a KV record that stores null still returns
  a `Record` whose value is `None`. Returned document values are copies.
- `list(prefix="", after="", limit=100)` returns a `Page`. Pass
  `page.next_after` with the same model, namespace, and prefix to continue;
  `None` means there is no further result. Prefix matching is literal.
- Names and keys are capped at 1024 UTF-8 bytes; the empty string is reserved
  for list's default prefix and cursor. Payloads are limited to 1 MiB of
  canonical JSON and at most 64 nesting levels. Lookup equality uses
  canonical JSON, distinguishing boolean, integer, floating-point, missing,
  and null values.
- Each registry `open` creates an adapter via its factory; separate default
  memory opens do not share data. Reuse an explicit `MemoryAdapter` across
  stores when sharing it in one process. A `Store.close()` closes its adapter;
  avoid closing one logical store while another still uses that adapter.
- Local SQLite is intended for a local disk, not a shared database file over
  a LAN mount. The enclosing application owns backups and disk permissions.

## Optional transactional journal

Use [`kwikmart_storage.journal`](README.journal.md) when a tenant-scoped
conditional put must atomically record an outbox event and replay evidence.
The SQLite provider uses a dedicated local database. This capability is not
part of the portable `Adapter` or the simulated remote protocol.

## Extend to LAN or hosted services

Register a factory with `Registry.register(name, factory,
placements={Placement.LAN, Placement.SAAS})`. The factory receives
`(placement, options)` and returns an `Adapter` advertising its models. The
registry rejects unsupported placements and models instead of silently
falling back to memory or moving data across providers.

A provider can implement `Adapter` directly or supply a callable
`transport(request: bytes) -> bytes` to `RemoteAdapter`. The latter uses a
version-one UTF-8 JSON frame with `version`, `operation`, `space`, and `args`;
responses contain `version` and either `value` or `conflict: [expected, actual]`.
The operation order after addressing a space is:

| Operation | Arguments | Successful result |
| --- | --- | --- |
| read | key | null, or [revision, JSON text] |
| write | key, JSON text, expected revision | new positive revision |
| remove | key, expected revision | boolean |
| scan | after, prefix, limit | ordered [key, revision, JSON text] rows |

`FixtureTransport` serializes and dispatches these messages in process. Register
it for simulated LAN or SaaS conformance testing, as shown in the example.
No HTTP service, address discovery, credentials, or remote calls are needed.

### KwikMart::AWS and KwikMart::Azure

These names describe extension families, not products registered with this
kit. An integration can provide separate, explicitly named adapters for each
data model it supports:

- **KwikMart::AWS:** map SQL rows via the application's selected SQL service;
  map documents or keys only through an intentionally chosen provider and
  schema with atomic revision preconditions.
- **KwikMart::Azure:** the same contract can be implemented over the selected
  Azure services. Use native transaction or conditional mechanisms only if
  they preserve the exact revision semantics; reject capabilities that do not.
- Neither family is a drop-in equivalent for the other. Partitioning,
  consistency, transactions, error models, quotas, and revision mechanisms
  must be assessed separately; credentials, authorization, TLS, endpoint
  allowlisting, deadlines, request size, and response size belong to the
  concrete integration. A conditional write is not safe to blindly retry
  after an unknown network outcome. Do not emit credentials in diagnostics.

Run the conformance suite for each adapter against fixtures and again against
any live service separately. This package tests reference providers and a
simulated remote transport, not vendor or network integration.
