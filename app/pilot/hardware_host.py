"""Offline host for configured checkout jobs and trusted simulator callbacks."""

import json
from time import monotonic
from uuid import uuid4

from . import checkout
from .database import write
from .hardware_execution import AdmissionError, AttemptKey, HardwareExecutor, Observation, State, _deadline
from .orders import identifier


class OfflineHardwareHost:
    """One SQLite connection and one control thread; one executor per fixture.

    routes, grants and fixtures are trusted startup configuration, not request
    fields. A route assigns one exact original job (including its payload) to
    a fixture. Grants are (store, lane, device, operation) tuples. Fixture
    callbacks accept DeviceIntent and return normalized SDK AdapterResult.
    """

    def __init__(self, db, *, routes, grants, fixtures):
        self._db = db
        self._routes = {}
        for intent in routes:
            checkout._intent_scope(intent)
            if intent.job_id in self._routes:
                raise ValueError("duplicate hardware route")
            self._routes[intent.job_id] = intent
        self._grants = frozenset(grants)
        self._fixtures = dict(fixtures)
        # Multiple operations on a fixture share its slot. Aliases for the
        # same callback object must also share the slot.
        self._workers = {}
        self._active = {}
        self._closed = False

    def _authorize(self, intent, operation):
        scope = (intent.store_id, intent.lane_id, intent.device_id)
        fixture = self._fixtures.get(scope)
        if (*scope, operation) not in self._grants or not callable(fixture):
            raise PermissionError("missing exact offline fixture grant or binding")
        return fixture

    def _route(self, job_id):
        intent = self._routes.get(identifier(job_id, "job ID"))
        if intent is None:
            raise PermissionError("missing offline route for this job")
        return intent

    def dispatch(self, *, job_id, actor, timeout):
        """Dispatch one configured original job, never the whole sale."""
        intent = self._route(job_id)
        fixture = self._authorize(intent, intent.kind)
        return self._dispatch(intent, fixture, actor, timeout, receipt_unit=1)

    def _view(self, intent):
        return checkout.device_job(self._db, store_id=intent.store_id, lane_id=intent.lane_id,
                                   device_id=intent.device_id, job_id=intent.job_id)

    def _dispatch(self, intent, fixture, actor, timeout, *, receipt_unit):
        _deadline(timeout)  # Reject bad waits before binding or claiming.
        identifier(actor, "actor")
        if self._closed:
            raise RuntimeError("offline hardware host is closed")
        # This check precedes binding so a copy cannot be routed as an original.
        row = checkout._device_row(self._db, checkout._intent_scope(intent), allow_unbound=True)
        if intent.kind == "receipt" and row["unit"] != receipt_unit:
            raise PermissionError("receipt copy requires separate reprint authorization")
        current = checkout.bind_device_job(self._db, intent)
        if current.attempt is not None or current.status != "pending":
            return current  # Includes unresolved durable claims after restart.
        slot = id(fixture)
        if slot in self._active:
            raise AdmissionError("fixture still has an unacknowledged attempt")
        if slot not in self._workers:
            self._workers[slot] = HardwareExecutor()
        worker = self._workers[slot]
        key = checkout.claim_device_job(self._db, intent, actor=actor)
        if key is None:
            return self._view(intent)
        try:
            worker.submit(key, lambda _: fixture(intent))
        except AdmissionError:
            return checkout.record_device_observation(
                self._db, Observation(key, State.NOT_DISPATCHED, "admission-rejected", True),
            )
        self._active[slot] = key
        return self.poll(key, timeout=timeout)

    def poll(self, key, *, timeout):
        """Persist evidence for an owned attempt; never issue a second call."""
        for slot, active in self._active.items():
            if key == active:
                worker = self._workers[slot]
                observation = worker.wait(active, timeout)
                current = checkout.record_device_observation(self._db, observation)
                if observation.final:
                    worker.acknowledge(observation)
                    del self._active[slot]
                return current
        raise KeyError("attempt is not retained by this host")

    def pending_evidence(self):
        """Keys to poll, including after a failed evidence write or shutdown."""
        return tuple(self._active.values())

    def close(self, timeout):
        """Stop admission. Keep the host alive to collect outstanding evidence."""
        deadline = _deadline(timeout)
        self._closed = True
        results = [worker.close(max(0, deadline - monotonic())) for worker in self._workers.values()]
        return all(results)

    def reprint_receipt(self, *, original, approval_id, actor, timeout):
        """Explicit offline copy, at most one per original, on the same printer.

        The caller must be trusted to request a copy; this does not consume any
        training review or training follow-up ID. May print a duplicate if the
        original already printed. Never releases a bag or changes sale state.
        """
        _deadline(timeout)
        if self._closed:
            raise RuntimeError("offline hardware host is closed")
        if type(original) is not AttemptKey:
            raise ValueError("expected the original receipt attempt key")
        intent = self._route(original.job_id)
        fixture = self._authorize(intent, "receipt-reprint")
        approval_id = identifier(approval_id, "approval ID")
        actor = identifier(actor, "actor")
        if approval_id.startswith("training-"):
            raise ValueError("training follow-ups cannot be dispatched")
        with write(self._db):
            job = self._view(intent)
            if (job.intent != intent or job.intent.kind != "receipt" or job.unit != 1
                    or job.attempt != original or job.observation is None or not job.observation.final):
                raise ValueError("reprint requires the exact original receipt and final execution evidence")
            key = (intent.store_id, job.sale_id)
            detail = {"approval_id": approval_id, "original_job": intent.job_id,
                      "original_attempt": original.attempt_id}
            prior = self._db.execute(
                """SELECT actor, detail FROM checkout_events WHERE store = ? AND sale_id = ?
                   AND action = 'offline-receipt-copy'""", key,
            ).fetchone()
            if prior is not None:
                recorded = json.loads(prior["detail"])
                copy_id = recorded.pop("job_id")
                if detail != recorded or actor != prior["actor"]:
                    raise ValueError("conflicting receipt copy approval")
            else:
                copy_id = f"job-{uuid4().hex}"
            copy = checkout.DeviceIntent(intent.store_id, intent.lane_id, intent.device_id,
                                         copy_id, "receipt", b"COPY\n" + intent.payload)
            checkout._intent_scope(copy)
            if prior is None:
                # Unit 1 is the original receipt. Reserve unit 2 for the one
                # offline copy, already bound so legacy simulation cannot run it.
                self._db.execute(
                    """INSERT INTO fulfillment_jobs (store, sale_id, kind, unit, status, job_id,
                                                    lane_id, device_id, device_payload)
                       VALUES (?, ?, 'receipt', 2, 'pending', ?, ?, ?, ?)""",
                    (*key, copy_id, copy.lane_id, copy.device_id, copy.payload),
                )
                checkout._record(self._db, key, "offline-receipt-copy", actor, job_id=copy_id, **detail)
        return self._dispatch(copy, fixture, actor, timeout, receipt_unit=2)
