"""Durable checkout with local, idempotent payment and device simulators."""

import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .database import write
from .hardware_execution import AdapterResult, AdapterStatus, AttemptKey, Observation, State
from .orders import count, identifier
from .stock import _read, _snapshot


def _now():
    return datetime.now(timezone.utc).isoformat()


def _key(store, sale_id):
    return identifier(store, "store"), identifier(sale_id, "sale_id")


def _sale(db, key):
    sale = db.execute("SELECT * FROM sales WHERE store = ? AND sale_id = ?", key).fetchone()
    if sale is None:
        raise ValueError("unknown sale")
    return sale


def _record(db, key, action, actor, **detail):
    db.execute(
        """INSERT INTO checkout_events (store, sale_id, action, actor, detail, recorded_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (*key, action, actor, json.dumps(detail), _now()),
    )


def _view(db, key):
    sale = _sale(db, key)
    tender = db.execute(
        "SELECT cents, status, updated_at FROM tenders WHERE store = ? AND sale_id = ?", key
    ).fetchone()
    jobs = db.execute(
        """SELECT kind, unit, status, job_id FROM fulfillment_jobs
           WHERE store = ? AND sale_id = ? ORDER BY kind, unit""", key,
    )
    allocations = db.execute(
        """SELECT sku, lot, location, quantity, status FROM checkout_allocations
           WHERE store = ? AND sale_id = ? ORDER BY sku, lot, location""", key,
    )
    refund = db.execute(
        "SELECT cents, reviewer, reason, recorded_at FROM simulated_refunds WHERE store = ? AND sale_id = ?",
        key,
    ).fetchone()
    events = db.execute(
        """SELECT action, actor, detail, recorded_at FROM checkout_events
           WHERE store = ? AND sale_id = ? AND action NOT IN ('hardware-claim', 'hardware-observation')
           ORDER BY seq""", key,
    )
    return {
        "store": key[0], "sale_id": key[1], "status": sale["status"],
        "quote": json.loads(sale["quote"]), "tender": dict(tender) if tender else None,
        "jobs": [dict(row) for row in jobs], "allocations": [dict(row) for row in allocations],
        "refund": dict(refund) if refund else None,
        "events": [{**dict(row), "detail": json.loads(row["detail"])} for row in events],
    }


def show_sale(db, *, store, sale_id):
    key = _key(store, sale_id)
    return _read(db, lambda: _view(db, key))


def _quote(bridge, sale_id, scans, discount, bags, fee):
    lines = [f"{sale_id} {discount} {bags} {fee}"]
    lines.extend(f"{tag} {sku} {cents}" for tag, sku, _, _, cents in scans)
    try:
        native = subprocess.run(
            [Path(bridge).resolve(strict=True)], input="\n".join(lines) + "\n",
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"could not compute POS quote: {error}") from error
    if native.returncode == 2:
        raise ValueError("POS quote rejected; check tags, prices and fees")
    if native.returncode or not re.fullmatch(r"(?:[0-9]{1,19} ){4}[0-9]{1,2}\n", native.stdout):
        raise RuntimeError("POS bridge returned an invalid quote")
    names = ("merchandise_cents", "discount_cents", "bag_cents", "due_cents", "units")
    quote = {name: count(int(value), name) for name, value in zip(names, native.stdout.split())}
    return {**quote, "bags": bags, "currency": "USD", "tax_cents": 0}


def prepare_sale(db, bridge, *, store, sale_id, actor, scans, discount_cents=0,
                 bags=0, bag_fee_cents=0):
    key = _key(store, sale_id)
    actor = identifier(actor, "actor")
    discount_cents = count(discount_cents, "discount_cents")
    bags = count(bags, "bags")
    bag_fee_cents = count(bag_fee_cents, "bag_fee_cents")
    if bags > 32 or (bags == 0 and bag_fee_cents):
        raise ValueError("bag fees require an entitlement of 1–32 bags")
    if not 1 <= len(scans) <= 256:
        raise ValueError("expected 1–256 resolved tag observations")
    tags = {}
    observations = []
    for tag, sku, lot, location, cents in scans:
        tag = identifier(tag, "tag")
        product = (
            identifier(sku, "SKU"), identifier(lot, "lot"), identifier(location, "shelf location"),
            count(cents, "unit cents"),
        )
        if tags.setdefault(tag, product) != product:
            raise ValueError("conflicting tag; attendant review required")
        observations.append((tag, *product))
    payload = json.dumps({
        "actor": actor, "tags": tags, "discount_cents": discount_cents, "bags": bags,
        "bag_fee_cents": bag_fee_cents,
    }, sort_keys=True)
    with write(db):
        previous = db.execute(
            "SELECT payload FROM sales WHERE store = ? AND sale_id = ?", key
        ).fetchone()
        if previous is not None:
            if previous["payload"] != payload:
                raise ValueError("sale ID conflict: the basket or quote terms changed")
            return _view(db, key)
        if db.execute(
            """SELECT 1 FROM operations WHERE store = ? AND operation_id = ?
               UNION ALL SELECT 1 FROM inventory_actions WHERE store = ? AND operation_id = ?""",
            key * 2,
        ).fetchone():
            raise ValueError("sale ID conflict: already used for a stock or receipt operation")
        quote = _quote(bridge, key[1], observations, discount_cents, bags, bag_fee_cents)
        if quote["units"] != len(tags):
            raise RuntimeError("POS quote and tag allocations disagree")
        requirements = Counter((sku, lot, location) for sku, lot, location, _ in tags.values())
        snapshots = {sku: _snapshot(db, store, sku) for sku in {row[0] for row in requirements}}
        for (sku, lot, location), quantity in requirements.items():
            kind, _, positions, _ = snapshots[sku]
            position = positions.get((lot, "shelf", location))
            if kind != "gfr" or position is None or position["available"] < quantity:
                raise ValueError("insufficient eligible shelf stock; attendant review required")
        db.execute(
            "INSERT INTO sales VALUES (?, ?, ?, ?, 'prepared', ?)",
            (*key, payload, json.dumps(quote), _now()),
        )
        db.executemany(
            """INSERT INTO checkout_allocations
               (store, sale_id, sku, lot, location, quantity, status)
               VALUES (?, ?, ?, ?, ?, ?, 'active')""",
            [(*key, *item, quantity) for item, quantity in requirements.items()],
        )
        _record(db, key, "prepare", actor, due_cents=quote["due_cents"], units=quote["units"])
        return _view(db, key)


def _set_sale(db, key, status):
    db.execute("UPDATE sales SET status = ? WHERE store = ? AND sale_id = ?", (status, *key))


def _release(db, key):
    db.execute(
        """UPDATE checkout_allocations SET status = 'released'
           WHERE store = ? AND sale_id = ? AND status IN ('active', 'review')""", key,
    )


def cancel_sale(db, *, store, sale_id, actor):
    key = _key(store, sale_id)
    actor = identifier(actor, "actor")
    with write(db):
        state = _sale(db, key)["status"]
        if state not in ("prepared", "cancelled"):
            raise ValueError("cannot cancel a sale after tender intent; reconcile it first")
        if state == "prepared":
            _set_sale(db, key, "cancelled")
            _release(db, key)
            _record(db, key, "cancel", actor)
        return _view(db, key)


def refund_blocked_sale(db, *, store, sale_id, reviewer, reason):
    """Reimburse a confirmed synthetic charge that cannot fulfill its sale."""
    key = _key(store, sale_id)
    reviewer, reason = identifier(reviewer, "reviewer"), identifier(reason, "reason")
    with write(db):
        sale = _sale(db, key)
        if sale["status"] not in ("reconcile", "refunded"):
            raise ValueError("sale has no confirmed tender awaiting reconciliation")
        if reviewer == json.loads(sale["payload"])["actor"]:
            raise ValueError("blocked sale refund requires a separate reviewer")
        previous = db.execute(
            "SELECT reviewer, reason FROM simulated_refunds WHERE store = ? AND sale_id = ?", key
        ).fetchone()
        if previous is not None:
            if tuple(previous) != (reviewer, reason):
                raise ValueError("refund conflicts with the original approval")
        else:
            effect = db.execute(
                """SELECT cents FROM simulated_tenders
                   WHERE store = ? AND sale_id = ? AND status = 'confirmed'""", key,
            ).fetchone()
            if effect is None:
                raise RuntimeError("confirmed payment evidence is missing")
            db.execute("INSERT INTO simulated_refunds VALUES (?, ?, ?, ?, ?, ?)",
                       (*key, effect["cents"], reviewer, reason, _now()))
    with write(db):
        if _sale(db, key)["status"] != "refunded":
            _release(db, key)
            _set_sale(db, key, "refunded")
            _record(db, key, "refund", reviewer, reason=reason)
        return _view(db, key)


def checkout_queue(db, *, store):
    store = identifier(store, "store")

    def show():
        return [_view(db, (store, row["sale_id"])) for row in db.execute(
            """SELECT sale_id FROM sales AS s
               WHERE store = ? AND (status IN ('awaiting', 'reconcile') OR EXISTS (
                 SELECT 1 FROM fulfillment_jobs AS j WHERE j.store = s.store
                 AND j.sale_id = s.sale_id AND j.status <> 'done'
               )) ORDER BY sale_id""", (store,),
        )]

    return _read(db, show)


def _blocked(db, key):
    return db.execute(
        """SELECT 1 FROM checkout_allocations
           WHERE store = ? AND sale_id = ? AND status = 'review' LIMIT 1""", key,
    ).fetchone() is not None


def settle_sale(db, *, store, sale_id, actor, expected_cents, simulate):
    key = _key(store, sale_id)
    actor = identifier(actor, "actor")
    expected_cents = count(expected_cents, "expected_cents")
    if simulate not in ("confirmed", "declined", "lost", "unavailable"):
        raise ValueError("invalid payment simulation")
    with write(db):
        sale = _sale(db, key)
        if json.loads(sale["quote"])["due_cents"] != expected_cents:
            raise ValueError("approved amount differs from the frozen quote")
        if sale["status"] == "prepared":
            if _blocked(db, key):
                raise ValueError("stock is under review; cancel the sale before taking payment")
            db.execute(
                "INSERT INTO tenders VALUES (?, ?, ?, 'pending', ?)", (*key, expected_cents, _now()),
            )
            _set_sale(db, key, "awaiting")
            _record(db, key, "tender-intent", actor, cents=expected_cents)
        elif sale["status"] != "awaiting":
            return _view(db, key)

    # The simulator owns a separate committed effect. Never dispatch a
    # differently keyed charge on retry, even if the previous reply was lost.
    can_query = simulate != "unavailable"
    if simulate != "unavailable":
        with write(db):
            if _sale(db, key)["status"] == "awaiting":
                effect = db.execute(
                    "SELECT 1 FROM simulated_tenders WHERE store = ? AND sale_id = ?", key
                ).fetchone()
                if effect is None and not _blocked(db, key):
                    outcome = "declined" if simulate == "declined" else "confirmed"
                    db.execute("INSERT INTO simulated_tenders VALUES (?, ?, ?, ?)",
                               (*key, expected_cents, outcome))
                    can_query = simulate != "lost"
    return _apply_tender(db, key, actor, query=can_query)


def reconcile_sale(db, *, store, sale_id, actor):
    return _apply_tender(db, _key(store, sale_id), identifier(actor, "actor"), query=True)


def _apply_tender(db, key, actor, *, query):
    with write(db):
        sale = _sale(db, key)
        if sale["status"] != "awaiting":
            return _view(db, key)
        effect = db.execute(
            "SELECT status FROM simulated_tenders WHERE store = ? AND sale_id = ?", key
        ).fetchone() if query else None
        outcome = effect["status"] if effect else "unknown"
        # The local simulator's effect journal is authoritative while reachable.
        # Its dispatcher uses the same lock and checks that the sale is awaiting.
        if query and effect is None and _blocked(db, key):
            outcome = "cancelled"
        if db.execute(
            """UPDATE tenders SET status = ?, updated_at = ?
               WHERE store = ? AND sale_id = ? AND status <> ?""",
            (outcome, _now(), *key, outcome),
        ).rowcount:
            _record(db, key, "tender-result", actor, status=outcome)
        if outcome in ("declined", "cancelled"):
            _release(db, key)
            _set_sale(db, key, outcome)
        elif outcome == "confirmed":
            if _blocked(db, key):
                _set_sale(db, key, "reconcile")
                _record(db, key, "handoff-blocked", actor, reason="stock-under-review")
            else:
                db.execute(
                    """UPDATE checkout_allocations SET status = 'sold'
                       WHERE store = ? AND sale_id = ? AND status = 'active'""", key,
                )
                bags = json.loads(sale["quote"])["bags"]
                jobs = [("receipt", 1)]
                jobs += [(kind, unit) for unit in range(1, bags + 1)
                         for kind in ("bag-print", "bag-dispense")]
                db.executemany(
                    """INSERT INTO fulfillment_jobs (store, sale_id, kind, unit, status, job_id)
                       VALUES (?, ?, ?, ?, 'pending', ?)""",
                    [(*key, *job, f"job-{uuid4().hex}") for job in jobs],
                )
                _set_sale(db, key, "committed")
                _record(db, key, "commit-sale", actor)
        return _view(db, key)


def fulfill_sale(db, *, store, sale_id, actor, job, unit, simulate):
    key = (*_key(store, sale_id), identifier(job, "job"), count(unit, "unit", minimum=1))
    actor = identifier(actor, "actor")
    if simulate not in ("done", "lost", "timeout", "reconcile"):
        raise ValueError("invalid device simulation")
    with write(db):
        row = db.execute(
            """SELECT status, lane_id FROM fulfillment_jobs
               WHERE store = ? AND sale_id = ? AND kind = ? AND unit = ?""", key,
        ).fetchone()
        if row is None:
            raise ValueError("unknown fulfillment job")
        if row["lane_id"] is not None:
            raise ValueError("hardware-bound job cannot use simulated fulfillment")
        status = row["status"]
        if status == "pending" and simulate in ("done", "lost"):
            # Keep the job uncertain across the effect/acknowledgement boundary.
            _mark_job(db, key, "unknown")
            _record(db, key[:2], "job-dispatch", actor, job=job, unit=unit)
        elif simulate != "reconcile":
            if status == "pending" and simulate == "timeout":
                _record(db, key[:2], "job-timeout", actor, job=job, unit=unit)
            return {"job": job, "unit": unit, "status": status}
    if status == "pending" and simulate in ("done", "lost"):
        with write(db):
            db.execute("INSERT INTO simulated_device_effects VALUES (?, ?, ?, ?)", key)
        if simulate == "lost":
            return {"job": job, "unit": unit, "status": "unknown"}
    with write(db):
        effect = db.execute(
            """SELECT 1 FROM simulated_device_effects
               WHERE store = ? AND sale_id = ? AND kind = ? AND unit = ?""", key,
        ).fetchone()
        if effect is not None and _mark_job(db, key, "done"):
            _record(db, key[:2], "job-confirmed", actor, job=job, unit=unit)
        current = db.execute(
            """SELECT status FROM fulfillment_jobs
               WHERE store = ? AND sale_id = ? AND kind = ? AND unit = ?""", key,
        ).fetchone()[0]
        return {"job": job, "unit": unit, "status": current}


@dataclass(frozen=True)
class DeviceIntent:
    store_id: str
    lane_id: str
    device_id: str
    job_id: str
    kind: str
    payload: bytes | int


@dataclass(frozen=True)
class DeviceJob:
    intent: DeviceIntent
    sale_id: str
    unit: int
    status: str
    attempt: AttemptKey | None
    observation: Observation | None
    claimed_by: str | None
    claimed_at: str | None
    evidence_source: str | None
    recorded_at: str | None


def _device_scope(store_id, lane_id, device_id, job_id):
    scope = tuple(identifier(value, label) for value, label in zip(
        (store_id, lane_id, device_id, job_id), ("store", "lane", "device", "job"),
    ))
    if any(len(value) > 63 for value in scope):
        raise ValueError("hardware scope identifiers may not exceed 63 ASCII characters")
    return scope


def _intent_scope(intent):
    if type(intent) is not DeviceIntent:
        raise TypeError("expected a DeviceIntent")
    scope = _device_scope(intent.store_id, intent.lane_id, intent.device_id, intent.job_id)
    payload = intent.payload
    if intent.kind in ("receipt", "bag-print"):
        if (type(payload) is not bytes or not 1 <= len(payload) <= 4096
                or any(not (32 <= byte <= 126 or byte in (10, 13)) for byte in payload)):
            raise ValueError("print intent requires 1–4096 plain ASCII bytes (CR/LF allowed)")
    elif intent.kind == "bag-dispense":
        if type(payload) is not int or payload != 1:
            raise ValueError("each bag-dispense job authorizes exactly one bag")
    else:
        raise ValueError("unsupported fulfillment kind")
    return scope


def _device_row(db, scope, *, allow_unbound=False):
    store, lane, device, job_id = scope
    row = db.execute(
        """SELECT j.*, a.attempt_id, a.actor, a.claimed_at, a.state, a.reason, a.final,
                  a.adapter_status, a.confirmed, a.evidence_source, a.recorded_at
           FROM fulfillment_jobs AS j LEFT JOIN hardware_attempts AS a USING (job_id)
           WHERE j.store = ? AND j.job_id = ?""", (store, job_id),
    ).fetchone()
    if row is None or ((row["lane_id"], row["device_id"]) != (lane, device)
                       and not (allow_unbound and row["lane_id"] is None)):
        raise ValueError("unknown job or conflicting hardware scope")
    return row


def _device_view(row):
    scope = (row["store"], row["lane_id"], row["device_id"], row["job_id"])
    attempt = AttemptKey(*scope, row["attempt_id"]) if row["attempt_id"] else None
    observation = None
    if row["state"] is not None:
        result = None if row["adapter_status"] is None else AdapterResult(
            AdapterStatus(row["adapter_status"]), row["confirmed"],
        )
        observation = Observation(attempt, State(row["state"]), row["reason"], bool(row["final"]), result)
    return DeviceJob(
        DeviceIntent(*scope, row["kind"], row["device_payload"]), row["sale_id"], row["unit"],
        row["status"], attempt, observation, row["actor"], row["claimed_at"],
        row["evidence_source"], row["recorded_at"],
    )


def device_job(db, *, store_id, lane_id, device_id, job_id):
    """Read one bound hardware job. The host must authorize the requested scope."""
    scope = _device_scope(store_id, lane_id, device_id, job_id)
    return _device_view(_device_row(db, scope))


def bind_device_job(db, intent):
    """Freeze a trusted host's routing decision and exact SDK payload on an existing job."""
    scope = _intent_scope(intent)
    with write(db):
        row = _device_row(db, scope, allow_unbound=True)
        if row["kind"] != intent.kind:
            raise ValueError("conflicting hardware job kind")
        if row["lane_id"] is not None:
            _match_device_intent(row, intent)
            return _device_view(row)
        if row["status"] != "pending" or _sale(db, (row["store"], row["sale_id"]))["status"] != "committed":
            raise ValueError("hardware binding requires a pending job on a committed sale")
        db.execute(
            """UPDATE fulfillment_jobs SET lane_id = ?, device_id = ?, device_payload = ?
               WHERE job_id = ?""", (intent.lane_id, intent.device_id, intent.payload, intent.job_id),
        )
        return _device_view(_device_row(db, scope))


def _match_device_intent(row, intent):
    if (row["kind"], row["device_payload"]) != (intent.kind, intent.payload):
        raise ValueError("conflicting hardware job kind or payload")


def claim_device_job(db, intent, *, actor):
    """Commit the exclusive claim before submit. None gives no dispatch permission."""
    scope = _intent_scope(intent)
    actor = identifier(actor, "actor")
    with write(db):
        row = _device_row(db, scope)
        _match_device_intent(row, intent)
        if row["attempt_id"] is not None or not db.execute(
            "UPDATE fulfillment_jobs SET status = 'unknown' WHERE job_id = ? AND status = 'pending'",
            (intent.job_id,),
        ).rowcount:
            return None
        attempt = AttemptKey(*scope, f"attempt-{uuid4().hex}")
        db.execute(
            "INSERT INTO hardware_attempts (job_id, attempt_id, actor, claimed_at) VALUES (?, ?, ?, ?)",
            (intent.job_id, attempt.attempt_id, actor, _now()),
        )
        _record(db, (row["store"], row["sale_id"]), "hardware-claim", actor,
                lane_id=intent.lane_id, device_id=intent.device_id, job_id=intent.job_id,
                attempt_id=attempt.attempt_id)
        return attempt


def _validate_observation(intent, observation):
    result = observation.result
    if result is None:
        # Bounded host-generated reasons only. Do not retain free-text adapter errors.
        expected = {
            (State.NOT_DISPATCHED, True): ("deadline", "cancel-request", "shutdown", "admission-rejected"),
            (State.UNCERTAIN, False): ("deadline", "cancel-request", "shutdown"),
            (State.UNCERTAIN, True): ("adapter-raised", "invalid-result"),
        }
        if observation.reason not in expected.get((observation.state, observation.final), ()):
            raise ValueError("invalid host observation")
        return "host-admission" if observation.reason == "admission-rejected" else "executor"
    if type(result) is not AdapterResult or not observation.final or observation.reason != "sdk-result":
        raise ValueError("invalid SDK observation")
    status = result.status
    expected_state = {
        AdapterStatus.INVALID: State.NOT_DISPATCHED,
        AdapterStatus.UNSUPPORTED: State.NOT_DISPATCHED,
        AdapterStatus.UNCERTAIN: State.UNCERTAIN,
    }.get(status, State.RETURNED)
    requested = intent.payload if intent.kind == "bag-dispense" else 0
    if (observation.state is not expected_state or result.confirmed > requested
            or (status is AdapterStatus.OK and result.confirmed != requested)
            or (status is AdapterStatus.PARTIAL and not 0 < result.confirmed < requested)):
        raise ValueError("SDK observation does not match the immutable intent")
    return "executor"


def record_device_observation(db, observation):
    """Persist trusted evidence; acknowledge the executor only after this call commits."""
    if (type(observation) is not Observation or type(observation.key) is not AttemptKey
            or type(observation.state) is not State or type(observation.final) is not bool):
        raise ValueError("expected a scoped hardware observation")
    attempt = observation.key
    scope = _device_scope(attempt.store_id, attempt.lane_id, attempt.device_id, attempt.job_id)
    with write(db):
        row = _device_row(db, scope)
        view = _device_view(row)
        if view.attempt is None or view.attempt != attempt:
            raise ValueError("observation does not match the claimed attempt")
        source = _validate_observation(view.intent, observation)
        if view.observation:
            if not observation.final or view.observation == observation:
                return view
            if view.observation.final:
                raise ValueError("conflicting final hardware observation")
        result = observation.result
        db.execute(
            """UPDATE hardware_attempts SET state = ?, reason = ?, final = ?, adapter_status = ?,
                      confirmed = ?, evidence_source = ?, recorded_at = ? WHERE attempt_id = ?""",
            (observation.state.value, observation.reason, observation.final,
             int(result.status) if result else None, result.confirmed if result else None,
             source, _now(), attempt.attempt_id),
        )
        if result and result.status is AdapterStatus.OK:
            db.execute("UPDATE fulfillment_jobs SET status = 'done' WHERE job_id = ?", (attempt.job_id,))
        _record(db, (row["store"], row["sale_id"]), "hardware-observation", view.claimed_by,
                lane_id=attempt.lane_id, device_id=attempt.device_id, job_id=attempt.job_id,
                attempt_id=attempt.attempt_id, source=source, state=observation.state.value,
                reason=observation.reason, final=observation.final,
                adapter_status=result.status.name if result else None,
                confirmed=result.confirmed if result else None)
        return _device_view(_device_row(db, scope))


def _mark_job(db, key, status):
    return db.execute(
        """UPDATE fulfillment_jobs SET status = ?
           WHERE store = ? AND sale_id = ? AND kind = ? AND unit = ? AND status <> ?""",
        (status, *key, status),
    ).rowcount
