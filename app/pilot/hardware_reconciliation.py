"""Scoped training review of claimed spool jobs; never invokes or admits hardware."""

from uuid import uuid4

from . import checkout
from .database import write
from .hardware_execution import AdapterStatus, AttemptKey, State
from .orders import identifier
from .stock import _read


def _job(db, key, simulate):
    if simulate is not True:
        raise ValueError("hardware reconciliation is training-only; simulation is required")
    if type(key) is not AttemptKey:
        raise ValueError("expected a scoped attempt key")
    identifier(key.attempt_id, "attempt ID")
    job = checkout.device_job(db, store_id=key.store_id, lane_id=key.lane_id,
                              device_id=key.device_id, job_id=key.job_id)
    if job.attempt != key:
        raise ValueError("review does not match the claimed attempt")
    return job


def _scope(job):
    return {**vars(job.attempt), "kind": job.intent.kind, "unit": job.unit,
            "sale_id": job.sale_id, "simulation": True}


def _reviews(db, key):
    return [dict(row) for row in db.execute(
        """SELECT review_id, reviewer, source, evidence_ref, finding, recorded_at
           FROM hardware_reviews WHERE attempt_id = ? ORDER BY seq""", (key.attempt_id,),
    )]


def _followup(db, key):
    row = db.execute(
        """SELECT review_id, authorization_id, approver, followup_id, action, recorded_at
           FROM hardware_training_followups WHERE attempt_id = ?""", (key.attempt_id,),
    ).fetchone()
    return dict(row) if row else None


def _assessment(job, reviews):
    findings = {review["finding"] for review in reviews}
    observation = job.observation
    if observation:
        if observation.state is State.NOT_DISPATCHED and observation.final:
            findings.add("not-delivered")
        if observation.result and (observation.result.status is AdapterStatus.OK
                                   or observation.result.confirmed > 0):
            findings.add("confirmed")
    if {"confirmed", "not-delivered"} <= findings:
        return "conflict"
    if "confirmed" in findings:
        return "confirmed"
    if "not-delivered" in findings and observation and observation.final:
        return "not-delivered"
    return "uncertain"


def _authorization(job, record):
    if record is None:
        return None
    return {**_scope(job), **record, "dispatchable": False,
            "bag_quantity": 1 if record["action"] == "bag-remainder" else None}


def show_review(db, *, key, simulate):
    def show():
        job = _job(db, key, simulate)
        reviews = _reviews(db, key)
        assessment = _assessment(job, reviews)
        observation = job.observation
        result = observation.result if observation else None
        confirmed_bags = None
        if job.intent.kind == "bag-dispense":
            if assessment == "confirmed" or (result and result.confirmed):
                confirmed_bags = 1
            elif assessment == "not-delivered":
                confirmed_bags = 0
        return {
            **_scope(job), "spool_status": job.status, "assessment": assessment,
            "confirmed_bags": confirmed_bags,
            "executor_evidence": None if observation is None else {
                "state": observation.state.value, "reason": observation.reason,
                "final": observation.final, "source": job.evidence_source,
                "recorded_at": job.recorded_at, "status": result.status.name if result else None,
                "confirmed": result.confirmed if result else None,
            },
            "reviews": reviews, "followup": _authorization(job, _followup(db, key)),
        }

    return _read(db, show)


def record_review(db, *, key, simulate, review_id, reviewer, source, evidence_ref, finding):
    """Append training evidence. A review ID within an attempt is an idempotency key."""
    review_id = identifier(review_id, "review ID")
    reviewer = identifier(reviewer, "reviewer")
    evidence_ref = identifier(evidence_ref, "evidence reference")
    if source not in ("training-inspection", "simulated-readback"):
        raise ValueError("invalid training evidence source")
    if finding not in ("uncertain", "confirmed", "not-delivered"):
        raise ValueError("invalid review finding")
    if finding == "not-delivered" and source != "simulated-readback":
        raise ValueError("non-delivery requires positive simulated readback")
    fields = dict(review_id=review_id, reviewer=reviewer, source=source,
                  evidence_ref=evidence_ref, finding=finding)
    with write(db):
        job = _job(db, key, simulate)
        row = db.execute(
            "SELECT * FROM hardware_reviews WHERE attempt_id = ? AND review_id = ?",
            (key.attempt_id, review_id),
        ).fetchone()
        if row is not None:
            if any(row[field] != value for field, value in fields.items()):
                raise ValueError("conflicting reuse of review ID")
            recorded_at = row["recorded_at"]
        else:
            if finding == "not-delivered" and not (job.observation and job.observation.final):
                raise ValueError("record final execution evidence before the zero-delivery readback")
            recorded_at = checkout._now()
            db.execute(
                """INSERT INTO hardware_reviews
                   (attempt_id, review_id, reviewer, source, evidence_ref, finding, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (key.attempt_id, *fields.values(), recorded_at),
            )
        return {**_scope(job), **fields, "recorded_at": recorded_at}


def authorize_followup(db, *, key, simulate, review_id, authorization_id, approver, action):
    """Record one simulated entitlement, not a spool job or permission to dispatch."""
    fields = dict(review_id=identifier(review_id, "review ID"),
                  authorization_id=identifier(authorization_id, "authorization ID"),
                  approver=identifier(approver, "approver"), action=action)
    if action not in ("reprint", "bag-remainder"):
        raise ValueError("invalid training follow-up action")
    with write(db):
        job = _job(db, key, simulate)
        existing = _followup(db, key)
        if existing:
            if any(existing[field] != value for field, value in fields.items()):
                raise ValueError("attempt already has a different training follow-up")
            return _authorization(job, existing)
        reviews = _reviews(db, key)
        review = next((row for row in reviews if row["review_id"] == review_id), None)
        if review is None:
            raise ValueError("follow-up requires a review of this exact attempt")
        assessment = _assessment(job, reviews)
        if assessment in ("confirmed", "conflict"):
            raise ValueError("confirmed or conflicting evidence blocks a follow-up")
        if action == "reprint":
            if job.intent.kind not in ("receipt", "bag-print"):
                raise ValueError("reprint requires a print job")
        elif (job.intent.kind != "bag-dispense" or assessment != "not-delivered"
              or (review["source"], review["finding"]) != ("simulated-readback", "not-delivered")
              or approver == review["reviewer"]):
            raise ValueError("bag remainder requires final execution evidence, positive simulated "
                             "non-delivery readback and a separate approver")
        record = {**fields, "followup_id": f"training-{uuid4().hex}", "recorded_at": checkout._now()}
        db.execute(
            """INSERT INTO hardware_training_followups
               (attempt_id, review_id, authorization_id, approver, action, followup_id, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""", (key.attempt_id, *record.values()),
        )
        return _authorization(job, record)
