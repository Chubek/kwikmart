# Shrink SDK

`sdk.shrink` records count evidence, reconciles supported movements and
persists proposals, approvals and ledger-owner receipts. It never writes
inventory balances. Use Python 3.10+ with `PYTHONPATH=sdk`.

The host provides a cutoff book balance, a count time and complete movement
evidence. Event quantities are signed **base units**: sales, outgoing
transfers, waste and damage are negative; returns and incoming transfers are
positive; corrections may have either sign. Posted events after the count and
through the cutoff roll the book balance back to the count time. Unposted
events at or before the count may explain a variance, without overshooting it.
Events after cutoff are ignored and flagged. An unexplained residual is not a
theft determination.

`Coordinator.open_count` records scope, counter role, cutoff, quantity, UOM,
pack size, optional recount reference and events. Supply any known stale-count
or scale issues in `data_quality`; unresolved events and pack mismatches are
also flagged. Resolve those issues in a new count before proposing an
adjustment. The SDK cannot establish whether the supplied event list is
complete, whether a scale is accurate, or whether the cutoff is current.

`propose` records a nonzero residual and supporting reference. `approve`
requires a different actor. Grants are `shrink.count`, `shrink.read`,
`shrink.propose`, `shrink.approve`, and `shrink.record_posting`; the trusted
host must authenticate actors and provide scoped grants. Approval is evidence,
not authority to mutate inventory. Send the approved proposal to the inventory
ledger owner, which must authorize, validate current balances, and apply an
idempotent correction. `record_posting` only records a host-supplied receipt
and balance; it does not verify the ledger or perform a correction. Hosts must
reconcile receipts and retries with the ledger owner.

Run tests from the repository root:

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/shrink/tests -v
```
