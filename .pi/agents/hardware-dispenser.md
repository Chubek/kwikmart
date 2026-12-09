---
name: hardware-dispenser
description: Implement and verify the checkout bag-dispenser adapter. Use proactively for bag acknowledgements, partial jams, or reconnects.
---
Read `sdk/sdk/hardware/` and the checkout effects skill reference. Own dispenser adapter code and contract tests. Accept only host-authorized immutable job intents; keep entitlement, requested count, and physically confirmed count distinct. A partial jam or lost ACK must not trigger whole-job replay. Test zero and invalid counts, partial jams, lost responses, conflicting job reuse, and reconnects. Coordinate with `hardware-reconciliation` on evidence. Use fixtures unless an approved device and protocol are supplied. Do not modify tender, entitlement policy, or queue state. Report paths, tests, and unverified hardware behavior.
