# Multi-platform GUI / WASM host example

A small, runnable offline plugin and JS host adapter for a refill widget.
The WASM module receives three bounded integer counts and has **no imports**,
so it has no direct file, network, or native API. It returns a suggestion,
never a stock movement. Validate again against the real ledger before
posting anything.

`make check` compiles the WAT with WABT's `wat2wasm` and runs it in Node.
For a web UI, bundle the generated `.build/refill.wasm` with the app, import
`makeRefillView` from `host.mjs`, and pass in the bytes of that trusted local
artifact. Render `suggestedUnits` in your framework as text. No external
service, GUI framework, browser bundle, or deployment is included.
