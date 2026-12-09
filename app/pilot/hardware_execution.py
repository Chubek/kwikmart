"""Single-slot host wait boundary for the synchronous checkout hardware SDK.

The spool must authorize and durably claim each immutable intent before submit.
This executor neither schedules retries nor resolves physical effects. See
hardware_execution.md for the persistence and teardown contract.
"""

from dataclasses import dataclass
from enum import Enum, IntEnum
from math import isfinite
from threading import Condition, Thread, TIMEOUT_MAX
from time import monotonic
from typing import Callable, Optional


@dataclass(frozen=True)
class AttemptKey:
    store_id: str
    lane_id: str
    device_id: str
    job_id: str
    attempt_id: str


class AdapterStatus(IntEnum):
    # kwik_hardware.h: statuses from the validated SDK helpers, not raw callbacks.
    OK = 0
    INVALID = 1
    UNSUPPORTED = 2
    UNAVAILABLE = 3
    UNCERTAIN = 4
    PARTIAL = 5


@dataclass(frozen=True)
class AdapterResult:
    status: AdapterStatus
    confirmed: int = 0

    def __post_init__(self):
        if (type(self.status) is not AdapterStatus or type(self.confirmed) is not int
                or not 0 <= self.confirmed <= 0xFFFFFFFF
                or (self.confirmed and self.status in (
                    AdapterStatus.INVALID, AdapterStatus.UNSUPPORTED, AdapterStatus.UNAVAILABLE
                ))):
            raise ValueError("invalid normalized hardware result")


class State(Enum):
    NOT_DISPATCHED = "not-dispatched"
    UNCERTAIN = "uncertain"
    RETURNED = "returned"


@dataclass(frozen=True)
class Observation:
    key: AttemptKey
    state: State
    reason: str
    final: bool  # Execution observation is final; physical effect may still be unknown.
    result: Optional[AdapterResult] = None


@dataclass
class _Slot:
    key: AttemptKey
    invoke: Callable[[AttemptKey], AdapterResult]
    started: bool = False
    outcome: Optional[Observation] = None


class AdmissionError(RuntimeError):
    """Submission not accepted; says nothing about any earlier dispatch."""


def _deadline(timeout: float) -> float:
    if not (0 <= timeout <= TIMEOUT_MAX and isfinite(timeout)):
        raise ValueError("expected a finite nonnegative host wait within TIMEOUT_MAX")
    return monotonic() + timeout


class HardwareExecutor:
    """One worker per adapter instance (not per capability); no backlog."""

    def __init__(self):
        self._changed = Condition()
        self._slot: Optional[_Slot] = None
        self._closed = False
        self._worker = Thread(target=self._run, name="hardware-adapter", daemon=True)
        self._worker.start()

    def submit(self, key: AttemptKey, invoke: Callable[[AttemptKey], AdapterResult]) -> None:
        """Hand off an authorized, uniquely claimed attempt and its owned call."""
        if type(key) is not AttemptKey or not callable(invoke):
            raise TypeError("expected an AttemptKey and a synchronous adapter call")
        with self._changed:
            if self._closed or self._slot is not None:
                raise AdmissionError("hardware executor is closed or has an unacknowledged attempt")
            self._slot = _Slot(key, invoke)
            self._changed.notify_all()

    def wait(self, key: AttemptKey, timeout: float) -> Observation:
        """Wait for evidence; on expiry, prevent dispatch only if still pending."""
        deadline = _deadline(timeout)
        with self._changed:
            slot = self._find(key)
            while slot.outcome is None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return self._stop_pending(slot, "deadline")
                self._changed.wait(min(remaining, TIMEOUT_MAX))
            return slot.outcome

    def cancel_pending(self, key: AttemptKey) -> Observation:
        """Withdraw pending work. A running callback cannot be cancelled here."""
        with self._changed:
            return self._stop_pending(self._find(key), "cancel-request")

    def acknowledge(self, outcome: Observation) -> None:
        """Release capacity only after the caller has durably handled the final evidence."""
        with self._changed:
            slot = self._find(outcome.key)
            if slot.outcome is None or slot.outcome is not outcome:
                raise ValueError("expected this attempt's final execution observation")
            self._slot = None
        # Keep a reference to the old slot until after unlocking.

    def close(self, timeout: float) -> bool:
        """Stop accepting work; return whether the worker exited within the wait.

        A False result means the adapter and its buffers must remain live.
        Evidence remains readable and acknowledgeable after close.
        """
        deadline = _deadline(timeout)
        with self._changed:
            self._closed = True
            if self._slot is not None:
                self._stop_pending(self._slot, "shutdown")
            self._changed.notify_all()
        self._worker.join(min(TIMEOUT_MAX, max(0.0, deadline - monotonic())))
        return not self._worker.is_alive()

    def _find(self, key: AttemptKey) -> _Slot:
        if self._slot is None or self._slot.key != key:
            raise KeyError("no retained evidence for this attempt")
        return self._slot

    def _stop_pending(self, slot: _Slot, reason: str) -> Observation:
        if slot.outcome is not None:
            return slot.outcome
        if slot.started:
            return Observation(slot.key, State.UNCERTAIN, reason, final=False)
        slot.outcome = Observation(slot.key, State.NOT_DISPATCHED, reason, final=True)
        self._changed.notify_all()
        return slot.outcome

    def _ready(self) -> bool:
        slot = self._slot
        return self._closed or (slot is not None and not slot.started and slot.outcome is None)

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(self._ready)
                if self._closed:
                    return
                slot = self._slot
                assert slot is not None
                # Commit to invocation under the same lock as pending cancellation.
                slot.started = True
            outcome = self._invoke(slot)
            with self._changed:
                slot.outcome = outcome
                self._changed.notify_all()
            del slot  # Do not keep callback-owned objects in an idle worker.

    @staticmethod
    def _invoke(slot: _Slot) -> Observation:
        try:
            result = slot.invoke(slot.key)
        except BaseException:
            # Even SystemExit from an adapter must not silently lose the attempt.
            # No exception text or payload is copied into execution evidence.
            return Observation(slot.key, State.UNCERTAIN, "adapter-raised", final=True)
        if type(result) is not AdapterResult:
            return Observation(slot.key, State.UNCERTAIN, "invalid-result", final=True)
        if result.status in (AdapterStatus.INVALID, AdapterStatus.UNSUPPORTED):
            # The SDK helpers emit these only for pre-callback rejection.
            state = State.NOT_DISPATCHED
        elif result.status is AdapterStatus.UNCERTAIN:
            state = State.UNCERTAIN
        else:
            state = State.RETURNED
        return Observation(slot.key, state, "sdk-result", final=True, result=result)
