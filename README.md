# KwikMart

KwikMart is an extensible supermarket logistics project. This scaffold runs
offline: it builds the existing SDKs, checks the Tilly kernel headers, and
exercises receiving, inventory and checkout with synthetic data. It does not
deploy a store server or contact a payment provider.

## Build and test

On Linux, use CMake 3.21+, Make, C11 and C++17 compilers, and Python 3.10+
with SQLite support. The default build needs no libstone checkout,
credentials, or network access.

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

If you have WABT and Node, add `-DKWIKMART_WASM_TESTS=ON` to the configure
command to test the read-only WASM refill widget.

## Run the Tilly application

Use trusted Linux x86-64 builds of Tilly and Cephyr, plus a host C compiler.
The optional libstone checkout is pinned at `vendored/libstone`. Initialize
that submodule only if you need it: `git submodule update --init --depth 1
vendored/libstone`. An existing libstone checkout or installation works too.

From the KwikMart root:

```sh
export TILLY_KERNEL_PATH="$PWD/kernels"
export TILLY_CEPHYR=/absolute/path/to/cephyr
export TILLY_ALLOW_NATIVE_KERNELS=1
/absolute/path/to/tilly marble check
/absolute/path/to/tilly marble run
```

The fixture prints three lines: `60` accepted units, `12` recommended order
units, and `258` cents for the checkout line. These are independent input
snapshots. The application does not mutate inventory or authorize payments.
After changing the Tilly entry point or manifest, run `tilly marble install`
and review the resulting `Marble.lock` diff.
Tilly's kernel loader runs native C in-process; only opt in for a trusted
program, kernel directories, and toolchain.

To include both the Marble application and native import smoke tests in
CTest, configure with both tool paths:

```sh
cmake --preset dev -DKWIKMART_TILLY=/absolute/path/to/tilly \
  -DKWIKMART_CEPHYR=/absolute/path/to/cephyr
cmake --build --preset dev
ctest --preset dev
```

## Where to work

| Path | Responsibility |
| --- | --- |
| [`app/`](app/) | Tilly entry point and application workflows |
| [`kernels/`](kernels/) | Pure C11 calculation headers and the Tilly import manifest |
| [`sdk/`](sdk/) | C, C++, Python and WASM SDKs, adapter boundaries and examples |
| [`tests/`](tests/) | Application integration checks |
| [`docs/architecture.md`](docs/architecture.md) | Rules for adding modules and moving from fixtures to live operations |

The default CI builds the native SDKs and runs their Python and C/C++ tests
without fetching libstone. The optional local tests are what verify Tilly and
Cephyr. Extra toolchain manifests at the root are reserved and aren't part of
this build.
