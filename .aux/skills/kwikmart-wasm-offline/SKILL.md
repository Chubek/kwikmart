---
name: kwikmart-wasm-offline
description: "Build the KwikMart multi-platform WASM UI, platform bridges, sync conflicts, and offline operator workflows."
---

# WASM client and offline operation

- Find the actual targets before picking tools. Keep platform I/O behind a narrow bridge (browser/webview, host device, storage, and clock); do not promise browser access to arbitrary local drivers or devices.
- Show offline, pending, synced, rejected, and uncertain states distinctly in the UI. Queue durable authorized commands with stable keys and captured versions. Never substitute silent last-write-wins for competing stock movements, recalls, prices, or payments.
- Classify each action: allow offline; queue for authorization/validation; require live checks; or fail closed. Define sync order/cursors and behavior after lost acknowledgement, stale policy, and client/server schema mismatch. Protect local data in the runtime and minimize retained records.
- Run a client smoke test against the actual host or a documented fake, and test reconnect, browser storage unavailable/quota, keyboard-only navigation, readable focus/errors, low bandwidth, and pending device work.
