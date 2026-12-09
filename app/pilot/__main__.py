"""Command-line entry point for the local receiving training pilot."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing

from . import checkout, database, hardware_reconciliation, orders, receiving, stock
from .hardware_execution import AttemptKey


def _stock_commands(commands):
    fields = {
        "show-stock": (),
        "trace-lot": ("lot",),
        "plan-refill": ("lot", "source", "destination", "target"),
        "refill": ("lot", "source", "destination", "target", "quantity", "expected_revision"),
        "place-hold": ("lot", "reason"),
        "release-hold": ("lot", "reason"),
        "reserve": ("lot", "area", "location", "quantity"),
        "release-reservation": ("reservation_id",),
        "propose-reorder": ("demand", "lead", "review", "safety", "on_order", "pack"),
        "propose-category": ("description",),
    }
    for name, options in fields.items():
        parser = commands.add_parser(name)
        if name not in ("show-stock", "trace-lot", "plan-refill", "propose-reorder", "propose-category"):
            options += ("operation_id", "actor")
        for field in ("store", "sku", *options):
            parser.add_argument(
                "--" + field.replace("_", "-"), required=True,
                type=int if field in (
                    "target", "quantity", "expected_revision", "demand", "lead",
                    "review", "safety", "on_order", "pack",
                ) else str,
            )
        parser.set_defaults(stock_command=True)


def _checkout_commands(commands):
    prepare = commands.add_parser("prepare-sale", help="quote and allocate a resolved RFID basket")
    settle = commands.add_parser("settle-sale", help="approve a quote and run synthetic tender")
    reconcile = commands.add_parser("reconcile-sale", help="look up the original tender result")
    show = commands.add_parser("show-sale", help="show checkout and fulfillment state")
    cancel = commands.add_parser("cancel-sale", help="release stock before tender starts")
    refund = commands.add_parser("refund-blocked-sale", help="reconcile a confirmed, blocked sale")
    fulfill = commands.add_parser("fulfill-sale", help="run or reconcile one simulated device job")
    queue = commands.add_parser("checkout-queue", help="list pending checkout and device work")
    queue.set_defaults(checkout_command=True)
    queue.add_argument("--store", required=True)
    for parser in (prepare, settle, reconcile, show, cancel, refund, fulfill):
        parser.set_defaults(checkout_command=True)
        parser.add_argument("--store", required=True)
        parser.add_argument("--sale-id", required=True)
    for parser in (prepare, settle, reconcile, cancel, fulfill):
        parser.add_argument("--actor", required=True)
    prepare.add_argument(
        "--scan", dest="scans", action="append", required=True, nargs=5,
        metavar=("TAG", "SKU", "LOT", "SHELF", "CENTS"),
        help="one resolved RFID observation; repeat for each read",
    )
    prepare.add_argument("--discount-cents", type=int, default=0)
    prepare.add_argument("--bags", type=int, default=0)
    prepare.add_argument("--bag-fee-cents", type=int, default=0)
    refund.add_argument("--reviewer", required=True)
    refund.add_argument("--reason", required=True)
    settle.add_argument("--expected-cents", type=int, required=True)
    settle.add_argument("--simulate", choices=("confirmed", "declined", "lost", "unavailable"),
                        default="confirmed")
    fulfill.add_argument("--job", choices=("receipt", "bag-print", "bag-dispense"), required=True)
    fulfill.add_argument("--unit", type=int, default=1)
    fulfill.add_argument("--simulate", choices=("done", "lost", "timeout", "reconcile"),
                         default="done")


_CHECKOUT_COMMANDS = {
    "show-sale": checkout.show_sale,
    "settle-sale": checkout.settle_sale,
    "cancel-sale": checkout.cancel_sale,
    "reconcile-sale": checkout.reconcile_sale,
    "fulfill-sale": checkout.fulfill_sale,
    "refund-blocked-sale": checkout.refund_blocked_sale,
    "checkout-queue": checkout.checkout_queue,
}


_HARDWARE_REVIEW_COMMANDS = {
    "show-device-review": hardware_reconciliation.show_review,
    "record-device-review": hardware_reconciliation.record_review,
    "authorize-device-followup": hardware_reconciliation.authorize_followup,
}
_HARDWARE_SCOPE_OPTIONS = ("store", "lane", "device", "job-id", "attempt-id")


def _hardware_review_commands(commands):
    help_text = (
        "show scoped training evidence and spool status",
        "record evidence from a training exercise",
        "record a training follow-up only; does not dispatch",
    )
    for (name, help_message) in zip(_HARDWARE_REVIEW_COMMANDS, help_text):
        command = commands.add_parser(name, help=help_message)
        for field in _HARDWARE_SCOPE_OPTIONS:
            command.add_argument(f"--{field}", required=True)
        command.add_argument("--simulate", action="store_true", required=True,
                             help="use a training database and fixture evidence only")
        if name != "show-device-review":
            command.add_argument("--review-id", required=True)
        if name == "record-device-review":
            command.add_argument("--reviewer", required=True, help="self-reported training reviewer")
            command.add_argument("--source", required=True,
                                 choices=("training-inspection", "simulated-readback"))
            command.add_argument("--evidence-ref", required=True, help="opaque fixture reference")
            command.add_argument("--finding", required=True,
                                 choices=("uncertain", "confirmed", "not-delivered"))
        elif name == "authorize-device-followup":
            command.add_argument("--authorization-id", required=True)
            command.add_argument("--approver", required=True, help="self-reported training approver")
            command.add_argument("--action", required=True, choices=("reprint", "bag-remainder"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.pilot",
        description="Local KwikMart pilot for training only.",
    )
    parser.add_argument("--db", required=True, help="path to the pilot database")
    parser.add_argument(
        "--inventory-bridge", help="inventory bridge executable; required for receive"
    )
    parser.add_argument("--pos-bridge", help="POS quote executable; required for prepare-sale")
    commands = parser.add_subparsers(dest="command", required=True)

    seed = commands.add_parser("seed-order", help="seed a synthetic purchase order line")
    receive = commands.add_parser("receive", help="record a receipt against a purchase order line")
    show = commands.add_parser("show-order", help="show a purchase order line")
    backup = commands.add_parser("backup", help="create a checked snapshot on local disk")
    backup.add_argument("--output", required=True)
    for command in (seed, receive, show):
        command.add_argument("--store", required=True)
        command.add_argument("--po", required=True)
        command.add_argument("--sku", required=True)

    seed.add_argument("--kind", required=True)
    seed.add_argument("--uom", required=True)
    seed.add_argument("--expected-cases", type=int, required=True)
    seed.add_argument("--units-per-case", type=int, required=True)
    seed.add_argument("--case-cost-cents", type=int, required=True)

    receive.add_argument("--operation-id", required=True)
    receive.add_argument("--uom", required=True)
    receive.add_argument("--lot", required=True)
    receive.add_argument("--location", required=True)
    receive.add_argument("--accepted-cases", type=int, required=True)
    receive.add_argument("--rejected-cases", type=int, required=True)
    receive.add_argument("--expected-revision", type=int, required=True)
    receive.add_argument("--actor", required=True, help="self-reported training actor")
    receive.add_argument("--close", action="store_true", help="close the purchase order line")
    receive.add_argument("--reviewer", help="self-reported training reviewer")
    _stock_commands(commands)
    _checkout_commands(commands)
    _hardware_review_commands(commands)

    args = parser.parse_args(argv)
    if args.command in ("receive", "propose-reorder", "propose-category") and not args.inventory_bridge:
        parser.error(f"--inventory-bridge is required for {args.command}")
    if args.command == "prepare-sale" and not args.pos_bridge:
        parser.error("--pos-bridge is required for prepare-sale")

    try:
        with closing(database.connect(args.db)) as conn:
            if args.command == "backup":
                result = database.backup(conn, args.output)
            elif args.command in _HARDWARE_REVIEW_COMMANDS:
                options = vars(args).copy()
                for field in ("db", "inventory_bridge", "pos_bridge", "command"):
                    del options[field]
                key = AttemptKey(*(options.pop(field.replace("-", "_")) for field in _HARDWARE_SCOPE_OPTIONS))
                result = _HARDWARE_REVIEW_COMMANDS[args.command](conn, key=key, **options)
            elif getattr(args, "checkout_command", False):
                options = vars(args).copy()
                for field in ("db", "inventory_bridge", "pos_bridge", "command", "checkout_command"):
                    del options[field]
                if args.command == "prepare-sale":
                    options["scans"] = [(*row[:4], int(row[4])) for row in args.scans]
                    result = checkout.prepare_sale(conn, args.pos_bridge, **options)
                else:
                    result = _CHECKOUT_COMMANDS[args.command](conn, **options)
            elif getattr(args, "stock_command", False):
                options = vars(args).copy()
                for field in ("db", "inventory_bridge", "pos_bridge", "command", "stock_command"):
                    del options[field]
                if args.command == "show-stock":
                    result = stock.show_stock(conn, **options)
                elif args.command == "trace-lot":
                    result = stock.trace_lot(conn, **options)
                elif args.command == "plan-refill":
                    result = stock.plan_refill(conn, **options)
                elif args.command == "propose-reorder":
                    result = stock.propose_reorder(conn, args.inventory_bridge, **options)
                elif args.command == "propose-category":
                    result = stock.propose_category(conn, args.inventory_bridge, **options)
                else:
                    result = stock.apply_action(conn, args.command, **options)
            elif args.command == "seed-order":
                result = orders.seed_order(
                    conn,
                    store=args.store,
                    po=args.po,
                    sku=args.sku,
                    kind=args.kind,
                    uom=args.uom,
                    expected_cases=args.expected_cases,
                    units_per_case=args.units_per_case,
                    case_cost_cents=args.case_cost_cents,
                )
            elif args.command == "receive":
                result = receiving.receive_receipt(
                    conn,
                    args.inventory_bridge,
                    store=args.store,
                    po=args.po,
                    sku=args.sku,
                    operation_id=args.operation_id,
                    uom=args.uom,
                    lot=args.lot,
                    location=args.location,
                    accepted_cases=args.accepted_cases,
                    rejected_cases=args.rejected_cases,
                    expected_revision=args.expected_revision,
                    actor=args.actor,
                    close=args.close,
                    reviewer=args.reviewer,
                )
            else:
                result = orders.get_order(conn, store=args.store, po=args.po, sku=args.sku)
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
