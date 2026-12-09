# Route by the state being changed

| Task | Start with | Depends on, when relevant |
|---|---|---|
| Move or adjust stock; GFR vs GNFR | @kwikmart-inventory-ledger | @kwikmart-sdk-contracts |
| Receipt against PO / vendor discrepancy | @kwikmart-receiving-claims | @kwikmart-inventory-ledger |
| Move backroom stock / propose supplier order / categorize | @kwikmart-stocking-reorder | @kwikmart-inventory-ledger |
| Lot hold or release | @kwikmart-lot-recall | @kwikmart-pos-checkout |
| Sensor incident / freshness disposition | @kwikmart-cold-chain / @kwikmart-fresh-disposition | @kwikmart-lot-recall |
| Count variance, transfer, shelf reset, substitution | The corresponding feature skill | @kwikmart-inventory-ledger or @kwikmart-pos-checkout |
| Provider and extension boundaries | @kwikmart-sdk-contracts | @kwikmart-storage-adapters / @kwikmart-security-sdk |
| Client offline path / model assistance | @kwikmart-wasm-offline / @kwikmart-decision-support | Actual command owner |
| Cut a release | @kwikmart-release-evidence | Skills for affected boundaries |

## Working ownership model

Use as a design hypothesis, not a statement of code already implemented. Follow verified repository contracts if they differ and surface the tradeoff. The Inventory Engine owns physical quantities, while POS owns basket, payment state and durable sale references. Receiving owns PO receipt and claim workflow; it requests ledger entries rather than writing balances directly. Stocking, forecasts, planograms, and transfer suggestions can propose changes, not bypass authorization. A recalled or otherwise held lot is not available for sale. A Storage Adapter implements persistence guarantees, not the business state machine. Camera recordings and employee cases do not belong in ordinary inventory or sales data.
