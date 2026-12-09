---
name: kwikmart-storage-adapters
description: "Implement KwikMart Storage Adapter SDK, local or LAN persistence, cloud vendors, and SQL/NoSQL/key-value conformance."
---

# Storage adapters

- Treat local, LAN, AWS/Azure and smaller hosted vendors as deployment choices, not different product semantics. Describe the minimum consistency, ordering, concurrency, and transaction guarantees per feature. Expose optional capabilities; fail unsupported correctness-critical calls instead of silently implementing weaker semantics.
- Write the contract and adapter conformance cases before the provider implementation: tenant/store keys, precise quantities, compare-and-set or equivalent concurrency control, query/pagination behavior, errors, safe retries, migrations, backup and restore, and metrics without secrets.
- If an adapter cannot atomically record the authoritative mutation and its outbox, feature-gate that path or document an equivalent design with a recovery test. Test a real local backend plus fakes or emulators for cloud; do not make real provider calls by default.
- Cover timeout after commit, conflicting writes, tenant isolation, restart, non-destructive upgrade/rollback, and restore at the documented recovery point.
