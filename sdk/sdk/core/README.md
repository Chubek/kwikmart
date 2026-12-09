# General KwikMart Platform SDK

`kwikmart_plugin.h` defines a small C ABI for trusted native extensions.
A plugin advertises a version, struct size, ID and capabilities. The host
explicitly grants one operation per call: `KWM_READ` or `KWM_PLAN`.
No production engine or dynamic plugin loader is supplied. This is not a
sandbox: only load code you trust. Run an untrusted extension in an isolated
process or WASM runtime and give it a narrow interface.

The host owns request and response buffers. A callback may not retain buffers
or throw across the C ABI, and cannot return more than its capacity. The
per-call capability describes this public contract; it does not prevent trusted
process code from bypassing the contract. The Security SDK and Maintenance
SDK intentionally do not use this API for privileged actions. `make check`.
