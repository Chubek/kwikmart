# Checkout crash and retry matrix

| Failure | Expected handling |
|---|---|
| Tender provider times out after potential authorization | Query/reconcile by durable attempt ID; no fresh unconditional charge |
| Sale commits, process dies before publishing | Recover durable intent; ledger consumer deduplicates by sale/line identity |
| Printer completed but ACK was lost | Mark job uncertain unless device can reconcile; explicit reprint is a separate job |
| Bag dispenser jammed after partial delivery | Show confirmed count; do not blindly dispense the whole entitlement again |
| Recall revision arrives for an in-progress basket | Recheck policy before commit; held item cannot be substituted without another check |
| Lane is offline with stale hold data or unknown tender state | Apply the store's conservative mode and show what is pending or blocked |

Test these using simulator controls for delays, duplicate messages and lost response, rather than silently making the fake always succeed.
