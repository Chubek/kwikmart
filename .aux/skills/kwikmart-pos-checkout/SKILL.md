---
name: kwikmart-pos-checkout
description: "Build checkout/POS SDK extensions for RFID, payment, returns, receipt printing, bag vending, and bag imprint spooling."
---

# Checkout, RFID, and peripheral effects

- Treat RFID reads as observations, not sales or proof of wrongdoing. Reconcile basket lines with scan/weight/manual confirmation as supported. Handle repeated tags, missing and cross-lane reads, and stale holds with a clear attendant path before proceeding.
- Keep basket, priced quote, tender attempt, committed order, inventory posting, and device jobs distinct. Use integer minor units with currency, versioned tax/discount rules, explicit returns linkage, and provider idempotency/status reconciliation. Do not retain raw card data. An ambiguous timeout is not a decline or permission to charge again.
- Bag entitlement comes from confirmed items and store rules, with a priced opt-in for eco bags; separate entitlement, dispense attempt, and physical acknowledgement. Receipt printing and store-configured bag printing are independent spool jobs. A reprint must not replay dispense or payment.
- Use fakes for RFID, payment, printer and dispenser. Cover mixed basket reconciliation, payment success with lost response, jam after one bag, eco-bag cancellation, and reconnect with durable pending jobs. Read [effect boundaries](references/checkout-effects.md) for a crash/retry matrix.
