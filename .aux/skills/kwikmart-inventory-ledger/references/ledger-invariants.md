# Suggested accounting invariants

| Operation on 10 sellable units | On hand | Other effect |
|---|---:|---|
| Reserve 3 | 10 | Available is 7, assuming no other holds or constraints |
| Place a hold on the whole lot | 10 | Available becomes 0, not -3; reservations still exist but cannot authorize sale |
| Move 4 between bins in the same store | 10 | From-bin -4, to-bin +4 as one movement |
| Dispatch 4 to another store (after approved hold release) | 6 | In-transit +4, destination still unchanged |
| Destination accepts 3 of 4 | Source stays 6 | Destination +3, in-transit still 1 until reconciled |

Model holds and reservations without double-counting overlapping unavailable quantities. State whether movement of held goods is permitted between quarantined bins. For retries, persist command identity and a deterministic input fingerprint with the first outcome. A repeat with identical input returns that outcome. A key reused with changed input must conflict.
