"""In-memory workforce workflows with explicit human review.

Actor IDs must be supplied by a trusted caller after authentication.
No payroll, employee surveillance, or legal entitlement rules are included.
"""
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from threading import RLock
import re
from uuid import uuid4

if __package__:
    from ._common import clean_text, identifier, instant
else:
    from _common import clean_text, identifier, instant


@dataclass(frozen=True)
class Shift:
    employee: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Decision:
    id: str
    employee: str
    kind: str
    value: int | Decimal
    detail: tuple[date, date] | str
    state: str = "pending"
    reviewer: str | None = None


@dataclass(frozen=True)
class Report:
    id: str
    subject: str | None
    reporter: str | None = field(repr=False)
    narrative: str = field(repr=False)
    queue: str
    assignee: str | None = field(default=None, repr=False)


class Workforce:
    def __init__(self, *, schedulers=(), reviewers=(), report_officers=(),
                 incident_queue="hr_confidential"):
        self._schedulers = frozenset(map(identifier, schedulers))
        self._reviewers = frozenset(map(identifier, reviewers))
        self._officers = frozenset(map(identifier, report_officers))
        self._queue = identifier(incident_queue)
        self._shifts = {}
        self._decisions = {}
        self._reports = {}
        self._leave_remaining = {}
        self._lock = RLock()

    @staticmethod
    def _authorize(actor, allowed):
        if identifier(actor) not in allowed:
            raise PermissionError("actor is not assigned to this workflow")

    def assign_shift(self, actor, employee, start, end):
        self._authorize(actor, self._schedulers)
        employee, start, end = identifier(employee), instant(start), instant(end)
        if start >= end:
            raise ValueError("shift end must follow the start")
        with self._lock:
            assignments = self._shifts.setdefault(employee, [])
            if any(start < shift.end and shift.start < end for shift in assignments):
                raise ValueError("employee shifts overlap")
            shift = Shift(employee, start, end)
            assignments.append(shift)
            return shift

    def shifts(self, actor, employee):
        employee = identifier(employee)
        if identifier(actor) != employee:
            self._authorize(actor, self._schedulers)
        with self._lock:
            return tuple(sorted(self._shifts.get(employee, ()), key=lambda s: s.start))

    def set_leave_balance(self, actor, employee, kind, days):
        self._authorize(actor, self._reviewers)
        employee = identifier(employee)
        if actor == employee:
            raise PermissionError("cannot set your own leave balance")
        if kind not in {"maternity", "paternity", "parental"}:
            raise ValueError("unknown leave category")
        if type(days) is not int or days < 0:
            raise ValueError("leave balance must be nonnegative whole days")
        with self._lock:
            self._leave_remaining[(employee, kind)] = days

    def request_leave(self, actor, kind, first, last):
        employee = identifier(actor)
        if kind not in {"maternity", "paternity", "parental"}:
            raise ValueError("unknown leave category")
        if type(first) is not date or type(last) is not date or first > last:
            raise ValueError("valid inclusive calendar dates required")
        proposal = Decision(uuid4().hex, employee, kind, (last-first).days + 1, (first, last))
        with self._lock:
            self._decisions[proposal.id] = (employee, proposal)
        return proposal

    def propose_pay(self, actor, employee, *, kind, amount, currency):
        self._authorize(actor, self._reviewers)
        employee = identifier(employee)
        if actor == employee:
            raise PermissionError("cannot propose your own pay change")
        if kind not in {"raise", "bonus"}:
            raise ValueError("expected raise or bonus")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise ValueError("amount must be a positive finite Decimal")
        if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
            raise ValueError("three-letter currency identifier required")
        with self._lock:
            proposal = Decision(uuid4().hex, employee, kind, amount, currency)
            self._decisions[proposal.id] = (actor, proposal)
        return proposal

    def decisions(self, actor, *, pending_only=False):
        """Reviewers can inspect proposals; others see only their own."""
        identity = identifier(actor)
        with self._lock:
            return tuple(decision for _, decision in self._decisions.values()
                         if (identity in self._reviewers or decision.employee == identity)
                         and (not pending_only or decision.state == "pending"))

    def review(self, actor, decision_id, *, approved):
        self._authorize(actor, self._reviewers)
        if type(approved) is not bool:
            raise ValueError("explicit approval or rejection required")
        with self._lock:
            requester, decision = self._decisions[identifier(decision_id)]
            if actor in (requester, decision.employee):
                raise PermissionError("review requires an independent human")
            if decision.state != "pending":
                raise ValueError("decision already reviewed")
            if approved and isinstance(decision.detail, tuple):
                first, last = decision.detail
                for _, other in self._decisions.values():
                    if (other.employee == decision.employee and other.state == "approved"
                            and isinstance(other.detail, tuple)
                            and first <= other.detail[1] and other.detail[0] <= last):
                        raise ValueError("leave overlaps an approved request")
                key = decision.employee, decision.kind
                remaining = self._leave_remaining.get(key, 0)
                if decision.value > remaining:
                    raise ValueError("insufficient configured leave balance")
                self._leave_remaining[key] = remaining - decision.value
            decision = replace(decision, state="approved" if approved else "rejected",
                               reviewer=actor)
            self._decisions[decision.id] = (requester, decision)
            return decision

    def submit_report(self, narrative, *, reporter=None, subject=None):
        """Return a receipt ID only; do not score, adjudicate, or notify."""
        if reporter is not None:
            reporter = identifier(reporter)
        if subject is not None:
            subject = identifier(subject)
        report = Report(uuid4().hex, subject, reporter, clean_text(narrative, limit=4000),
                        self._queue)
        with self._lock:
            self._reports[report.id] = report
        return report.id

    def intake_queue(self, actor):
        """Officer-only list of case IDs; no narratives or names in the listing."""
        self._authorize(actor, self._officers)
        with self._lock:
            return tuple(r.id for r in self._reports.values()
                         if actor not in (r.subject, r.reporter)
                         and r.assignee in (None, actor))

    def claim_report(self, actor, report_id):
        """Routes to a human officer; reporters and subjects cannot claim their case."""
        self._authorize(actor, self._officers)
        with self._lock:
            report = self._reports.get(identifier(report_id))
            if report is None or actor in (report.subject, report.reporter) or report.assignee not in (None, actor):
                raise PermissionError("case not available to this officer")
            report = replace(report, assignee=actor)
            self._reports[report.id] = report
            return report
