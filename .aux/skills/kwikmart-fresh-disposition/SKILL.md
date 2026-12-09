---
name: kwikmart-fresh-disposition
description: "Build fresh markdown suggestions, donation eligibility, waste recording, and shelf-life disposition workflows."
---

# Fresh markdown, donation, and waste

- Make price suggestions distinct from price publication. Use lot/date/location and explain the rule that triggered a markdown; record who approved a price and its effective interval. Preserve sale price snapshots on receipts.
- Model sellable, markdown eligible, donation review, donated, disposed, and regulatory/recall holds without reducing them to a single flag. Product policy and site approval decide eligibility; a held or non-eligible item must not be suggested for donation or sale.
- Record completed donation or disposal as a separate movement with quantity, reason, and handover receipt reference where warranted. Prevent the same quantity from changing disposition twice under retries or concurrent actions.
- Test timezone/date-boundary cases, partial lots, stale approvals, and a recall arriving after a suggestion but before checkout or handoff. No live donation requests and no custody claims based only on a recommendation.
