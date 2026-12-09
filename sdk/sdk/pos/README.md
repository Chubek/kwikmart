# POS & automatic checkout SDK

A C11 checkout reference with mock tendering and auto-dispatch. Run
`make check`; run `make && ./demo` for the printed receipt and simulated
bag-release event. The API is `kwik_pos.h`. No dependencies beyond a C11
toolchain and make.

Integrators supply catalog SKU and trusted price values in integer cents. For
RFID, pass a tag ID and catalog match count (exactly one required). A repeated
read is ignored; the same tag with a different SKU/price alerts, as does a
missing or ambiguous catalog match. Resolve alerts through the cashier flow
before proceeding; this module does not operate a physical gate. Manual
scans increment quantity each time, so don't submit the same item both ways.
Scans, bags and a caller-supplied fixed discount are allowed only before
tender; units and totals are checked and the final amount cannot be negative.

Use `km_pos_plan_bags` to estimate the count as packed units divided by
units per bag, rounded up. Supply nonzero capacity and use consistent units;
the result is not a packing or fit guarantee. The optional eco surcharge
is an integer fee per bag; set it to zero for no surcharge. A cashier may
override the estimate with `km_pos_bags` before tender.

Use `km_pos_store_header` to select an optional printable ASCII receipt header
(up to 48 characters), or pass an empty string for the default. The value is
rendered as plain text, never as a template, markup, or raw printer commands.
Compile `kwik_pos.c` as C11 when linking a C++ application to this SDK.

A payment callback that returns RETRY or another uncertain status locks the
cart until the same amount is retried with the same sale ID. A definitive
DECLINED means no charge took place. Once paid, print and bag callbacks run
only for unfinished operations. The receipt is formatted in memory before
the printer callback runs. Zero bags never call the dispenser. Tender,
print, and bag adapters must deduplicate completed or ambiguous operations
by (globally unique sale ID, operation), including across process restarts.
Cart state itself is in-memory and intended for a single-threaded caller;
never re-enter an operation from an adapter callback. IDs use ASCII letters,
digits, dot, underscore and hyphen.

The example uses stdout adapters and no devices, network, or payment rails.
This is not a payment, refunds, inventory, promotions-policy, tax, RFID
reader, printer, dispenser or fiscal system. Persistence and crash recovery,
currency display, voids/refunds, and production device integration are
deliberately left to a separately authorized host.
