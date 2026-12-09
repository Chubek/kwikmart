# KwikMart

KwikMart is an offline supermarket logistics project with a Python store pilot
and C and C++ SDKs. It exercises receiving, inventory, and checkout with
synthetic data.

## Build and test

On Linux, use CMake 3.21+, Make, C11 and C++17 compilers, and Python 3.10+
with SQLite support. The build and tests run without network access.

```sh
cmake --preset dev
cmake --build --preset dev --parallel
ctest --preset dev
cmake --build --preset dev --target kwikmart-demo
```

The last command runs the Python receiving draft, C++ inventory ledger, and C
POS fixture together. The simulated checkout verifies duplicate RFID and
ledger entries aren't counted twice. Expected result:
`received=60 sold=2 stock=58 total_cents=258`.

The [local store pilot](docs/store-pilot.md) runs the workbook capstone through a
SQLite-backed CLI: receive and replay a delivery, then recover a checkout after
simulated tender and receipt failures. The [receiving walkthrough](docs/receiving-pilot.md)
covers partial delivery and claim drafts in more detail.

## Where to work

| Path | Responsibility |
| --- | --- |
| [`app/`](app/) | Python pilot CLI and native inventory and checkout bridges |
| [`kernels/`](kernels/) | Standalone C11 calculation headers and tests |
| [`sdk/`](sdk/) | C, C++, and Python SDKs, adapter contracts, and examples |
| [`tests/`](tests/) | Application integration checks |
| [`docs/architecture.md`](docs/architecture.md) | Rules for adding modules and moving from fixtures to live operations |
