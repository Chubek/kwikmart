"""Synthetic purchase order lines and their current receiving balances."""

import re
import sqlite3

from .database import write


_IDENTIFIER = re.compile(r"[A-Za-z0-9._-]{1,64}")
_MIN_INTEGER = -(1 << 63)
_MAX_INTEGER = (1 << 63) - 1


def identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{label} must be 1–64 ASCII letters, digits, dots, underscores or hyphens")
    return value


def count(value: object, label: str, minimum: int = 0) -> int:
    lower_bound = max(minimum, _MIN_INTEGER)
    if type(value) is not int or not lower_bound <= value <= _MAX_INTEGER:
        raise ValueError(f"{label} must be an integer between {lower_bound} and {_MAX_INTEGER}")
    return value


def seed_order(
    connection: sqlite3.Connection,
    *,
    store: str,
    po: str,
    sku: str,
    kind: str,
    uom: str,
    expected_cases: int,
    units_per_case: int,
    case_cost_cents: int,
) -> dict:
    """Create an order line or return its current state for an identical seed."""
    store = identifier(store, "store")
    po = identifier(po, "po")
    sku = identifier(sku, "sku")
    uom = identifier(uom, "uom")
    if not isinstance(kind, str) or kind not in ("gfr", "gnfr"):
        raise ValueError("kind must be gfr or gnfr")
    expected_cases = count(expected_cases, "expected_cases")
    units_per_case = count(units_per_case, "units_per_case", minimum=1)
    case_cost_cents = count(case_cost_cents, "case_cost_cents")

    with write(connection):
        connection.execute(
            """INSERT INTO items (store, sku, kind, uom) VALUES (?, ?, ?, ?)
               ON CONFLICT (store, sku) DO NOTHING""",
            (store, sku, kind, uom),
        )
        item = connection.execute(
            "SELECT kind, uom FROM items WHERE store = ? AND sku = ?",
            (store, sku),
        ).fetchone()
        if (item["kind"], item["uom"]) != (kind, uom):
            raise ValueError("SKU already exists with a different kind or UOM")

        connection.execute(
            """INSERT INTO orders (store, po, sku, expected_cases, units_per_case, case_cost_cents)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (store, po, sku) DO NOTHING""",
            (store, po, sku, expected_cases, units_per_case, case_cost_cents),
        )
        order = get_order(connection, store=store, po=po, sku=sku)
        if (order["expected_cases"], order["units_per_case"], order["case_cost_cents"]) != (
            expected_cases, units_per_case, case_cost_cents
        ):
            raise ValueError("order line already exists with different terms")
        return order


def get_order(connection: sqlite3.Connection, *, store: str, po: str, sku: str) -> dict:
    """Read order state and store/SKU backroom stock in the same SQL snapshot."""
    key = (identifier(store, "store"), identifier(po, "po"), identifier(sku, "sku"))
    row = connection.execute(
        """SELECT o.store, o.po, o.sku, i.kind, i.uom,
                  o.expected_cases, o.units_per_case, o.case_cost_cents,
                  o.accepted_cases, o.rejected_cases, o.closed, o.revision,
                  (SELECT COALESCE(SUM(m.quantity), 0)
                   FROM movements AS m
                    WHERE m.store = o.store AND m.sku = o.sku)
                   - (SELECT COALESCE(SUM(r.quantity), 0)
                      FROM refills AS r
                      WHERE r.store = o.store AND r.sku = o.sku) AS backroom_units
           FROM orders AS o
           JOIN items AS i ON i.store = o.store AND i.sku = o.sku
           WHERE o.store = ? AND o.po = ? AND o.sku = ?""",
        key,
    ).fetchone()
    if row is None:
        raise ValueError("order line not found")
    order = dict(row)
    order["closed"] = bool(order["closed"])
    return order
