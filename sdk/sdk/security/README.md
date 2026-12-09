# Modular Security SDK

A separate adapter API for CCTV, local tape spooling, and a shoplifting
review queue handoff. The example uses synthetic clips and a fake detector.
It does not identify a customer, establish theft, or trigger enforcement.
Human review belongs in the host application.

Implement `CameraAdapter.next_clip()` and `ReviewDetector.flag_for_review()`
to connect an operator-enrolled camera and a detector. The spool is usable
without any network. It uses SQLite transactions, refuses to silently evict
existing clips, deduplicates retries, and checks clip digests on read.
`make check` exercises the bridge, full-spool behavior and corruption checks.
The configured budget covers payload bytes, not SQLite file overhead.

This bundle does **not** implement ONVIF/RTSP, network authentication,
encrypted storage, regulatory retention, or a trained detector. The database
is for a protected operator-owned directory; a digest does not protect
against an attacker who can rewrite the database and the digest together.

For LAN cameras, the adapter is the trust boundary: restrict it to enrolled
endpoints, authenticate transport using the deployment's camera credentials
and certificate policy, and put cameras on a management network. Do not fetch
URLs supplied by a clip. For offline use, keep capture and review local, set
a storage quota and retention policy, and surface full-disk conditions to an
operator. Never use real customer footage in this sample.
