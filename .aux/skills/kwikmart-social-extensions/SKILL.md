---
name: kwikmart-social-extensions
description: "Build social media management plugins, platform adapters, editorial approvals, publishing queues, and marketing report imports."
---

# Social media extensions

- Split draft, review, scheduled, attempted, published, cancelled, and uncertain states. Store content version, channel/account, locale, time zone and approval. Re-editing a draft after approval invalidates that approval unless explicitly reviewed.
- Isolate tokens and publishing permissions per account and store. Do not infer rights to images or reuse customer information as promotional content. Fake platform calls during development; approval is required before live publication.
- Handle ambiguous publisher responses by reconciling with provider IDs; avoid duplicate posts. Preserve per-platform capability differences and mark delayed or unavailable analytics rather than estimating them silently.
- Test incorrect account, DST overlap, rate limits, timeout after publish, revoked credentials, stale approval, cancelled publication, and a media validation failure.
