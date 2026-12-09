"""Lot stock, shelf refills, holds and allocations for the local pilot."""

import json
from collections import defaultdict
from datetime import datetime, timezone

from . import inventory
from .database import write
from .orders import count, identifier


def _snapshot(db, store, sku):
    kind = db.execute(
        "SELECT kind FROM items WHERE store = ? AND sku = ?", (store, sku)
    ).fetchone()
    if kind is None:
        raise ValueError("unknown SKU")
    key = (store, sku)
    balances = defaultdict(int)
    for lot, area, location, quantity in db.execute(
        """SELECT lot, 'backroom', location, quantity FROM movements WHERE store = ? AND sku = ?
           UNION ALL
           SELECT lot, 'backroom', source, -quantity FROM refills WHERE store = ? AND sku = ?
           UNION ALL
           SELECT lot, 'shelf', destination, quantity FROM refills WHERE store = ? AND sku = ?
           UNION ALL
           SELECT lot, 'shelf', location, -quantity FROM checkout_allocations
           WHERE store = ? AND sku = ? AND status = 'sold'""",
        key * 4,
    ):
        balances[lot, area, location] += quantity
    holds = defaultdict(list)
    for lot, reason in db.execute(
        "SELECT lot, reason FROM lot_holds WHERE store = ? AND sku = ? ORDER BY reason", key
    ):
        holds[lot].append(reason)
    reservations = [dict(row) for row in db.execute(
        """SELECT reservation_id, lot, area, location, quantity, status FROM reservations
           WHERE store = ? AND sku = ? ORDER BY reservation_id""", key,
    )]
    allocated = defaultdict(int)
    for row in reservations:
        if row["status"] == "active":
            allocated[row["lot"], row["area"], row["location"]] += row["quantity"]
    for lot, location, quantity in db.execute(
        """SELECT lot, location, quantity FROM checkout_allocations
           WHERE store = ? AND sku = ? AND status IN ('active', 'review')""", key,
    ):
        allocated[lot, "shelf", location] += quantity

    positions = {}
    for (lot, area, location), on_hand in sorted(balances.items()):
        reserved = allocated[lot, area, location]
        if reserved > on_hand:
            raise RuntimeError("inventory journal contains an invalid stock allocation")
        if on_hand:
            positions[lot, area, location] = {
                "lot": lot, "area": area, "location": location, "on_hand": on_hand,
                "reserved": reserved, "hold_reasons": holds[lot],
                "available": on_hand - reserved if not holds[lot] else 0,
            }
    revision = db.execute(
        """SELECT (SELECT COUNT(*) FROM receipts WHERE store = ? AND sku = ?)
                  + (SELECT COUNT(*) FROM inventory_actions WHERE store = ? AND sku = ?)
                  + (SELECT COUNT(*) FROM checkout_allocations WHERE store = ? AND sku = ?)
                  + (SELECT COUNT(*) FROM checkout_allocations
                     WHERE store = ? AND sku = ? AND status IN ('sold', 'released'))""",
        key * 4,
    ).fetchone()[0]
    return kind[0], revision, positions, reservations


def _read(db, action):
    db.execute("BEGIN")
    try:
        return action()
    finally:
        db.rollback()


def show_stock(db, *, store, sku):
    store, sku = identifier(store, "store"), identifier(sku, "sku")

    def show():
        kind, revision, positions, reservations = _snapshot(db, store, sku)
        return {
            "store": store, "sku": sku, "kind": kind, "revision": revision,
            "positions": list(positions.values()), "reservations": reservations,
        }

    return _read(db, show)


def trace_lot(db, *, store, sku, lot):
    key = (identifier(store, "store"), identifier(sku, "sku"), identifier(lot, "lot"))

    def trace():
        _, revision, positions, reservations = _snapshot(db, store, sku)
        receipts = db.execute(
            """SELECT operation_id, po, location, accepted_units, actor, recorded_at
               FROM receipts WHERE store = ? AND sku = ? AND lot = ?
               ORDER BY recorded_at, operation_id""", key,
        )
        refills = db.execute(
            """SELECT r.operation_id, source, destination, quantity, a.recorded_at FROM refills AS r
               JOIN inventory_actions AS a ON a.store = r.store AND a.operation_id = r.operation_id
               WHERE r.store = ? AND r.sku = ? AND r.lot = ?
               ORDER BY a.recorded_at, r.operation_id""", key,
        )
        sales = db.execute(
            """SELECT a.sale_id, a.location, a.quantity, a.status AS allocation, s.status AS sale
               FROM checkout_allocations AS a JOIN sales AS s
               ON s.store = a.store AND s.sale_id = a.sale_id
               WHERE a.store = ? AND a.sku = ? AND a.lot = ?
               ORDER BY a.sale_id, a.location""", key,
        )
        return {
            "store": store, "sku": sku, "lot": lot, "revision": revision,
            "positions": [row for row in positions.values() if row["lot"] == lot],
            "reservations": [row for row in reservations if row["lot"] == lot],
            "receipts": [dict(row) for row in receipts],
            "refills": [dict(row) for row in refills],
            "sales": [dict(row) for row in sales],
        }

    return _read(db, trace)


def _refill_quantity(snapshot, lot, source, destination, target):
    kind, _, positions, _ = snapshot
    if kind != "gfr":
        raise ValueError("only GFR items can move to a sales shelf")
    backroom = positions.get((lot, "backroom", source))
    available = backroom["available"] if backroom else 0
    shelf = sum(row["on_hand"] for row in positions.values()
                if row["area"] == "shelf" and row["location"] == destination)
    return min(available, max(0, target - shelf))


def plan_refill(db, *, store, sku, lot, source, destination, target):
    store, sku = identifier(store, "store"), identifier(sku, "sku")
    lot = identifier(lot, "lot")
    source, destination = identifier(source, "source"), identifier(destination, "destination")
    target = count(target, "target")

    def plan():
        snapshot = _snapshot(db, store, sku)
        return {
            "store": store, "sku": sku, "lot": lot, "source": source, "destination": destination,
            "target": target, "expected_revision": snapshot[1],
            "quantity": _refill_quantity(snapshot, lot, source, destination, target),
        }

    return _read(db, plan)


def propose_reorder(db, bridge, *, store, sku, demand, lead, review, safety, on_order, pack):
    assumptions = {
        "demand": count(demand, "demand"), "lead": count(lead, "lead"),
        "review": count(review, "review"), "safety": count(safety, "safety"),
        "on_order": count(on_order, "on_order"), "pack": count(pack, "pack", minimum=1),
    }
    stock = show_stock(db, store=store, sku=sku)
    on_hand = sum(row["on_hand"] for row in stock["positions"])
    result = inventory.reorder(bridge, stock["kind"], sku, on_hand, **assumptions)
    return {
        **result, "store": store, "sku": sku, "revision": stock["revision"], "rule_version": 1,
        "inputs": {**assumptions, "on_hand": on_hand}, "status": "proposed",
    }


def propose_category(db, bridge, *, store, sku, description):
    if not description.strip() or len(description) > 1024 or any(c in description for c in "\r\n\0"):
        raise ValueError("description must be a non-empty single line of at most 1024 characters")
    stock = show_stock(db, store=store, sku=sku)
    result = inventory.categorize(bridge, stock["kind"], description)
    return {
        **result, "store": store, "sku": sku, "revision": stock["revision"], "rule_version": 1,
        "inputs": {"kind": stock["kind"], "description": description}, "status": "proposed",
    }


def _refill(db, key, sku, snapshot, *, lot, source, destination, target, quantity,
            expected_revision):
    if expected_revision != snapshot[1]:
        raise ValueError("inventory revision changed; plan the refill again")
    if quantity > _refill_quantity(snapshot, lot, source, destination, target):
        raise ValueError("refill exceeds available stock or shelf target")
    db.execute(
        """INSERT INTO refills (store, operation_id, sku, lot, source, destination, quantity)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (*key, sku, lot, source, destination, quantity),
    )
    return {"moved_units": quantity}


def _place_hold(db, key, sku, snapshot, *, lot, reason):
    store, _ = key
    if not any(row["lot"] == lot for row in snapshot[2].values()):
        raise ValueError("lot has no on-hand stock")
    if not db.execute(
        """INSERT INTO lot_holds (store, sku, lot, reason) VALUES (?, ?, ?, ?)
           ON CONFLICT DO NOTHING""", (store, sku, lot, reason),
    ).rowcount:
        raise ValueError("hold reason is already active")
    affected = db.execute(
        """UPDATE reservations SET status = 'review'
           WHERE store = ? AND sku = ? AND lot = ? AND status = 'active'""", (store, sku, lot),
    ).rowcount
    db.execute(
        """UPDATE checkout_allocations SET status = 'review'
           WHERE store = ? AND sku = ? AND lot = ? AND status = 'active'""", (store, sku, lot),
    )
    return {"lot": lot, "hold_reason": reason, "reservations_in_review": affected}


def _release_hold(db, key, sku, snapshot, *, lot, reason):
    if not db.execute(
        "DELETE FROM lot_holds WHERE store = ? AND sku = ? AND lot = ? AND reason = ?",
        (key[0], sku, lot, reason),
    ).rowcount:
        raise ValueError("hold reason is not active")
    return {"lot": lot, "released_reason": reason}


def _reserve(db, key, sku, snapshot, *, lot, area, location, quantity):
    if snapshot[0] != "gfr":
        raise ValueError("only GFR items are eligible for reservations")
    position = snapshot[2].get((lot, area, location))
    if position is None or position["available"] < quantity:
        raise ValueError("insufficient eligible stock")
    db.execute(
        """INSERT INTO reservations (store, reservation_id, sku, lot, area, location, quantity, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
        (*key, sku, lot, area, location, quantity),
    )
    return {"reservation_id": key[1], "status": "active", "quantity": quantity}


def _release_reservation(db, key, sku, snapshot, *, reservation_id):
    if not db.execute(
        """UPDATE reservations SET status = 'released'
           WHERE store = ? AND sku = ? AND reservation_id = ? AND status IN ('active', 'review')""",
        (key[0], sku, reservation_id),
    ).rowcount:
        raise ValueError("no open reservation with that ID")
    return {"reservation_id": reservation_id, "status": "released"}


_ACTIONS = {
    "refill": _refill,
    "place-hold": _place_hold,
    "release-hold": _release_hold,
    "reserve": _reserve,
    "release-reservation": _release_reservation,
}


def apply_action(db, action, *, store, sku, operation_id, actor, **fields):
    store, sku = identifier(store, "store"), identifier(sku, "sku")
    operation_id, actor = identifier(operation_id, "operation_id"), identifier(actor, "actor")
    for name, value in fields.items():
        if name in ("target", "quantity", "expected_revision"):
            count(value, name, minimum=int(name == "quantity"))
        else:
            identifier(value, name)
    if "area" in fields and fields["area"] not in ("backroom", "shelf"):
        raise ValueError("area must be backroom or shelf")
    payload = json.dumps({"action": action, "sku": sku, "actor": actor, **fields}, sort_keys=True)
    key = (store, operation_id)
    with write(db):
        previous = db.execute(
            "SELECT payload, result FROM inventory_actions WHERE store = ? AND operation_id = ?", key
        ).fetchone()
        if previous is not None:
            if previous["payload"] != payload:
                raise ValueError("operation ID conflict: the inventory payload has changed")
            return json.loads(previous["result"])
        if db.execute(
            "SELECT 1 FROM operations WHERE store = ? AND operation_id = ?", key
        ).fetchone():
            raise ValueError("operation ID conflict: already used for a receipt")
        if db.execute(
            "SELECT 1 FROM sales WHERE store = ? AND sale_id = ?", key
        ).fetchone():
            raise ValueError("operation ID conflict: already used for a sale")
        snapshot = _snapshot(db, store, sku)
        result = _ACTIONS[action](db, key, sku, snapshot, **fields)
        result.update(operation_id=operation_id, revision=snapshot[1] + 1)
        db.execute(
            """INSERT INTO inventory_actions (store, operation_id, sku, payload, result, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (*key, sku, payload, json.dumps(result), datetime.now(timezone.utc).isoformat()),
        )
        return result
