---
name: kwikmart-security-sdk
description: "Design KwikMart Security SDK isolation, defensive network/offline controls, CCTV adapters, and recording spool retention."
---

# Modular security and review

- Keep Security SDK capabilities and process/storage boundaries separate from ordinary SDK plugins. Design for device authentication, least privilege, encrypted transfer where available, store-scoped roles, log integrity, and controlled offline access.
- For CCTV, separate acquisition adapter, local recording spool, and an optional incident-review feed. Enforce quotas, retention, access auditing, playback/export permissions, encryption and deletion policy. External sharing is a separate authorized operation.
- Treat automated observations as unverified, never as identification or a finding of theft. Send minimally necessary evidence to a trained human reviewer; no face matching, profiling, automatic accusation or punitive action. Test using synthetic streams or authorized non-person footage.
- Verify denial across stores, restart with disk pressure, clock loss or disconnect, corrupt recording segments, redaction/export controls, and retention expiry. Document what the camera integration cannot verify; never promise absolute security.
