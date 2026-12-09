---
name: kwikmart-transfers
description: "Design inter-store stock balancing, transfer suggestions, shipping and receiving, and in-transit reconciliation."
---

# Inter-store balancing

- Suggest transfers using available (not just physical) source stock, destination demand/space, outstanding replenishment, inventory already en route, travel cost and remaining shelf life on arrival. Keep suggestions separate from authorized transfers.
- Use source reservation -> dispatch -> in-transit -> destination receiving with explicit identities and partial receipts. At dispatch, reduce source physical stock; at destination, add only accepted units and decrement in-transit. Do not count the same units as available at both stores.
- Record loss, damage and cancelled reservations independently. Destination may not read other stores' full ledger simply because it receives a shipment. Preserve lot lineage and holds across transfer.
- Verify duplicate dispatch and receipt, partial destination receipt, a held pallet, delay beyond allowed shelf life, and reconciliation of source + transit + destination totals.
