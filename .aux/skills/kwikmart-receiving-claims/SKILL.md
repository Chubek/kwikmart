---
name: kwikmart-receiving-claims
description: "Build receiving, purchase-order matching, delivery variances, lot intake, and supplier credit-claim drafts."
---

# Receiving and supplier claims

- Match to the intended purchase-order line and vendor pack, not a text description. Normalize units before comparing; preserve the original count/UOM and expected, delivered, accepted, rejected, and outstanding quantities separately. Clear unapproved substitutions or unknown lots into review rather than silently making them sellable.
- For each accepted receipt version, post one idempotent physical receipt and record the discrepancy with supplier, PO line, and evidence references. A partial shipment is not necessarily a shortage until the store closes the line or applies the agreed shortage policy.
- Keep claims as drafts until a separate authorized send/approval. Reference corrections explicitly; do not make a claim itself add stock or auto-create a credit. Use synthetic purchase documents and no live vendor calls in tests.
- Read [the receiving fixture](references/partial-receipt.json). Verify closing a 12-case line with 10 accepted cases yields 10 cases on hand and one shortage claim for 2, the same retry changes neither, and changed content under the original key conflicts. Test pack conversion, an open backorder, damaged stock, unauthorized approval, and correction/reversal.
