---
name: kwikmart-sdk-contracts
description: "Design or change a KwikMart SDK contract, adapter manifest, capability model, ABI, or extension host."
---

# Design an extension boundary

- Start from the host-owned use case and failure modes. Specify input/output types, versions, capability grants, lifecycle, time budgets, replay behavior, errors, and who owns persistence. Reuse an existing protocol/ABI before adding one.
- Separate SDK scopes. Keep the Security SDK isolated from ordinary plugins; a storage adapter may persist through its contract but cannot read camera footage, finalize payments, or bypass inventory rules. Scope capabilities by tenant/store, operation, and resource, deny by default, and audit invocation without secrets.
- Keep a small stable surface. If a native ABI is needed, use versioned C-compatible tables, explicit lengths and ownership, and no exceptions across the boundary. Keep language-specific SDK conveniences outside the wire/ABI contract.
- Fail cleanly on unsupported major versions and missing capabilities. Test a fixture plugin against the real host, older optional fields, version disagreement, timeouts, unload behavior, and a denied cross-store request. Document whether execution is isolated; an in-process plugin is not a sandbox.
