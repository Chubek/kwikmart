"""Post local training receipts for trusted operators.

Actor and reviewer IDs are self-reported. A distinct reviewer is required to
close a line, but the pilot does not authenticate or authorize either identity.
"""

import json
from datetime import datetime, timezone

from sdk.supply.operations import receive

from .database import write
from .inventory import backroom
from .orders import count, identifier


def receive_receipt(
    connection,
    inventory_bridge,
    *,
    store,
    operation_id,
    po,
    sku,
    uom,
    lot,
    location,
    accepted_cases,
    rejected_cases,
    close,
    expected_revision,
    actor,
    reviewer=None,
) -> dict:
    """Record a receipt and return the saved outcome for exact retries."""
    store = identifier(store, "store")
    operation_id = identifier(operation_id, "operation_id")
    po = identifier(po, "po")
    sku = identifier(sku, "sku")
    uom = identifier(uom, "uom")
    lot = identifier(lot, "lot")
    location = identifier(location, "location")
    actor = identifier(actor, "actor")
    if reviewer is not None:
        reviewer = identifier(reviewer, "reviewer")
    accepted_cases = count(accepted_cases, "accepted_cases")
    rejected_cases = count(rejected_cases, "rejected_cases")
    expected_revision = count(expected_revision, "expected_revision")
    if type(close) is not bool:
        raise ValueError("close must be a boolean")

    payload = json.dumps(
        {
            "po": po,
            "sku": sku,
            "uom": uom,
            "lot": lot,
            "location": location,
            "accepted_cases": accepted_cases,
            "rejected_cases": rejected_cases,
            "close": close,
            "expected_revision": expected_revision,
            "actor": actor,
            "reviewer": reviewer,
        },
        sort_keys=True,
    )
    operation_key = (store, operation_id)
    order_key = (store, po, sku)
    with write(connection):
        previous = connection.execute(
            "SELECT payload, result FROM operations WHERE store = ? AND operation_id = ?",
            operation_key,
        ).fetchone()
        if previous is not None:
            if previous[0] != payload:
                raise ValueError("operation ID conflict: the receipt payload has changed")
            return json.loads(previous[1])
        if connection.execute(
            "SELECT 1 FROM inventory_actions WHERE store = ? AND operation_id = ?", operation_key
        ).fetchone():
            raise ValueError("operation ID conflict: already used for an inventory action")
        if connection.execute(
            "SELECT 1 FROM sales WHERE store = ? AND sale_id = ?", operation_key
        ).fetchone():
            raise ValueError("operation ID conflict: already used for a sale")

        if close and (reviewer is None or reviewer == actor):
            raise ValueError("closing the order line requires a reviewer distinct from the actor")

        order = connection.execute(
            """
            SELECT o.expected_cases, o.units_per_case, o.case_cost_cents,
                   o.accepted_cases, o.rejected_cases, o.closed, o.revision, i.kind, i.uom
            FROM orders AS o
            JOIN items AS i ON i.store = o.store AND i.sku = o.sku
            WHERE o.store = ? AND o.po = ? AND o.sku = ?
            """,
            order_key,
        ).fetchone()
        if order is None:
            raise ValueError("unknown purchase order line")
        (
            expected, units_per_case, case_cost, prior_accepted, prior_rejected,
            closed, revision, kind, order_uom,
        ) = order
        if revision != expected_revision:
            raise ValueError("order revision does not match expected_revision")
        if closed:
            raise ValueError("purchase order line is already closed")
        if uom != order_uom:
            raise ValueError("receipt UOM does not match the order line")

        next_revision = count(revision + 1, "next revision")
        total_accepted = count(prior_accepted + accepted_cases, "cumulative accepted cases")
        total_rejected = count(prior_rejected + rejected_cases, "cumulative rejected cases")
        delivered = count(total_accepted + total_rejected, "cumulative delivered cases")
        accepted_units = count(accepted_cases * units_per_case, "accepted units")
        short_cases = overage_cases = claim_cents = outstanding_cases = 0
        if close:
            draft = receive(
                expected,
                total_accepted,
                units_per_case,
                rejected_cases=total_rejected,
                case_cost_cents=case_cost,
            )
            short_cases = draft.short_cases
            overage_cases = draft.overage_cases
            claim_cents = count(draft.claim_cents, "claim cents")
        else:
            outstanding_cases = max(0, expected - delivered)

        entries = [
            (movement_id, quantity)
            for movement_id, quantity in connection.execute(
                """
                SELECT operation_id, quantity FROM movements
                WHERE store = ? AND sku = ? ORDER BY seq
                """,
                (store, sku),
            )
        ]
        if accepted_units:
            entries.append((operation_id, accepted_units))
        backroom_units = backroom(inventory_bridge, kind, sku, entries) if entries else 0
        backroom_units -= connection.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM refills WHERE store = ? AND sku = ?",
            (store, sku),
        ).fetchone()[0]

        connection.execute(
            """
            INSERT INTO receipts
                (store, operation_id, po, sku, lot, location, accepted_cases, rejected_cases,
                 accepted_units, actor, reviewer, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                store, operation_id, po, sku, lot, location, accepted_cases, rejected_cases,
                accepted_units, actor, reviewer, datetime.now(timezone.utc).isoformat(),
            ),
        )
        if accepted_units:
            connection.execute(
                """
                INSERT INTO movements (store, operation_id, sku, lot, location, quantity)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (store, operation_id, sku, lot, location, accepted_units),
            )
        if close and (short_cases or total_rejected or overage_cases):
            connection.execute(
                """
                INSERT INTO discrepancies
                    (store, operation_id, short_cases, rejected_cases, overage_cases)
                VALUES (?, ?, ?, ?, ?)
                """,
                (store, operation_id, short_cases, total_rejected, overage_cases),
            )
        if claim_cents:
            connection.execute(
                "INSERT INTO claims (store, operation_id, claim_cents, status) VALUES (?, ?, ?, ?)",
                (store, operation_id, claim_cents, "draft"),
            )
        connection.execute(
            """
            UPDATE orders SET accepted_cases = ?, rejected_cases = ?, closed = ?, revision = ?
            WHERE store = ? AND po = ? AND sku = ?
            """,
            (total_accepted, total_rejected, close, next_revision, *order_key),
        )
        result = {
            "accepted_units": accepted_units,
            "short_cases": short_cases,
            "outstanding_cases": outstanding_cases,
            "claim_cents": claim_cents,
            "backroom_units": backroom_units,
            "revision": next_revision,
            "receipt_id": operation_id,
            "movement_id": operation_id if accepted_units else None,
            "closed": close,
        }
        connection.execute(
            "INSERT INTO operations (store, operation_id, payload, result) VALUES (?, ?, ?, ?)",
            (*operation_key, payload, json.dumps(result)),
        )
        return result
