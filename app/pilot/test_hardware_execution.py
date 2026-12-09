"""Deterministic synchronous adapter fixtures; no devices or timing sleeps."""

from dataclasses import replace
from threading import Event
import unittest

from .hardware_execution import (
    AdapterResult, AdapterStatus, AdmissionError, AttemptKey, HardwareExecutor, State,
)


KEY = AttemptKey("store-1", "lane-2", "device-3", "job-4", "attempt-5")
OK = AdapterResult(AdapterStatus.OK)
# Watchdog for accidental fixture deadlocks, not a synchronization mechanism.
WATCHDOG = 5


class BlockingAdapter:
    def __init__(self, result=OK):
        self.entered = Event()
        self.release = Event()
        self.calls = []
        self.result = result

    def __call__(self, key):
        self.calls.append(key)
        self.entered.set()
        if not self.release.wait(WATCHDOG):
            raise AssertionError("fixture did not release callback")
        return self.result


class ParkedExecutor(HardwareExecutor):
    """Keep the worker outside the dispatch lock until a test opens the gate."""

    def __init__(self):
        self.release = Event()
        super().__init__()

    def _run(self):
        if self.release.wait(WATCHDOG):
            super()._run()


class HardwareExecutionTests(unittest.TestCase):
    def make_executor(self, executor_type=HardwareExecutor):
        executor = executor_type()
        self.addCleanup(lambda: self.assertTrue(executor.close(WATCHDOG)))
        if isinstance(executor, ParkedExecutor):
            self.addCleanup(executor.release.set)
        return executor

    def start_blocked_call(self, executor, result=OK):
        adapter = BlockingAdapter(result)
        self.addCleanup(adapter.release.set)
        executor.submit(KEY, adapter)
        self.assertTrue(adapter.entered.wait(WATCHDOG))
        return adapter

    def test_deadline_before_dispatch_prevents_the_call(self):
        executor = self.make_executor(ParkedExecutor)
        calls = []
        executor.submit(KEY, lambda key: calls.append(key) or OK)
        outcome = executor.wait(KEY, 0)
        self.assertEqual((outcome.key, outcome.state, outcome.reason, outcome.final),
                         (KEY, State.NOT_DISPATCHED, "deadline", True))
        executor.release.set()
        self.assertTrue(executor.close(WATCHDOG))
        self.assertIs(executor.wait(KEY, 0), outcome)
        self.assertEqual(calls, [])

    def test_explicit_cancellation_before_dispatch(self):
        executor = self.make_executor(ParkedExecutor)
        calls = []
        executor.submit(KEY, lambda key: calls.append(key) or OK)
        outcome = executor.cancel_pending(KEY)
        self.assertEqual((outcome.state, outcome.reason, outcome.final),
                         (State.NOT_DISPATCHED, "cancel-request", True))
        executor.acknowledge(outcome)
        another = replace(KEY, job_id="job-6", attempt_id="attempt-7")
        executor.submit(another, lambda key: calls.append(key) or OK)
        executor.release.set()
        self.assertIs(executor.wait(another, WATCHDOG).result, OK)
        self.assertEqual(calls, [another])

    def test_hang_expires_wait_and_blocks_reentry_until_late_evidence_is_handled(self):
        executor = self.make_executor()
        adapter = self.start_blocked_call(executor)
        timeout = executor.wait(KEY, 0.01)
        self.assertEqual((timeout.key, timeout.state, timeout.reason, timeout.final),
                         (KEY, State.UNCERTAIN, "deadline", False))
        self.assertIsNone(timeout.result)
        another = replace(KEY, attempt_id="attempt-6")
        for key in (KEY, another, replace(another, job_id="job-6")):
            with self.assertRaises(AdmissionError):
                executor.submit(key, adapter)
        with self.assertRaises(ValueError):
            executor.acknowledge(timeout)
        self.assertEqual(adapter.calls, [KEY])
        adapter.release.set()
        late = executor.wait(KEY, WATCHDOG)
        self.assertEqual((late.key, late.state, late.final, late.result),
                         (KEY, State.RETURNED, True, OK))
        # Simulate a durable write failing: reread the same evidence, don't redispatch.
        with self.assertRaises(AdmissionError):
            executor.submit(another, adapter)
        with self.assertRaises(ValueError):
            executor.acknowledge(replace(late))
        self.assertIs(executor.wait(KEY, 0), late)
        executor.acknowledge(late)
        self.assertEqual(adapter.calls, [KEY])

    def test_teardown_does_not_cancel_running_call_and_keeps_late_partial(self):
        executor = self.make_executor()
        partial = AdapterResult(AdapterStatus.PARTIAL, confirmed=1)
        adapter = self.start_blocked_call(executor, partial)
        cancelled = executor.cancel_pending(KEY)
        self.assertEqual((cancelled.state, cancelled.reason, cancelled.final),
                         (State.UNCERTAIN, "cancel-request", False))
        self.assertFalse(executor.close(0))
        self.assertEqual(executor.wait(KEY, 0).state, State.UNCERTAIN)
        adapter.release.set()
        self.assertTrue(executor.close(WATCHDOG))
        late = executor.wait(KEY, 0)
        self.assertEqual((late.key, late.final, late.result), (KEY, True, partial))
        executor.acknowledge(late)
        with self.assertRaises(AdmissionError):
            executor.submit(replace(KEY, job_id="new-job"), adapter)
        self.assertEqual(adapter.calls, [KEY])

    def test_teardown_withdraws_pending_call_and_keeps_proof(self):
        executor = self.make_executor(ParkedExecutor)
        calls = []
        executor.submit(KEY, lambda key: calls.append(key) or OK)
        self.assertFalse(executor.close(0))
        executor.release.set()
        self.assertTrue(executor.close(WATCHDOG))
        outcome = executor.wait(KEY, 0)
        self.assertEqual((outcome.key, outcome.state, outcome.reason, outcome.final),
                         (KEY, State.NOT_DISPATCHED, "shutdown", True))
        self.assertEqual(calls, [])

    def test_wrong_scope_or_attempt_cannot_collect_or_cancel(self):
        executor = self.make_executor()
        adapter = self.start_blocked_call(executor)
        for field in ("store_id", "lane_id", "device_id", "job_id", "attempt_id"):
            with self.subTest(field=field):
                wrong_key = replace(KEY, **{field: "wrong"})
                with self.assertRaises(KeyError):
                    executor.wait(wrong_key, 0)
                with self.assertRaises(KeyError):
                    executor.cancel_pending(wrong_key)
        adapter.release.set()
        self.assertIs(executor.wait(KEY, WATCHDOG).result, OK)

    def test_sdk_status_is_retained_and_distinguished_from_host_deadline(self):
        for status, state in (
            (AdapterStatus.INVALID, State.NOT_DISPATCHED),
            (AdapterStatus.UNSUPPORTED, State.NOT_DISPATCHED),
            (AdapterStatus.UNAVAILABLE, State.RETURNED),
            (AdapterStatus.UNCERTAIN, State.UNCERTAIN),
        ):
            with self.subTest(status=status):
                executor = self.make_executor()
                result = AdapterResult(status)
                executor.submit(KEY, lambda key: result)
                outcome = executor.wait(KEY, WATCHDOG)
                self.assertEqual((outcome.state, outcome.reason, outcome.final, outcome.result),
                                 (state, "sdk-result", True, result))

    def test_bad_adapter_evidence_is_final_uncertainty(self):
        def raises_after_possible_effect(key):
            raise RuntimeError("never record raw adapter text")

        for invoke, reason in ((raises_after_possible_effect, "adapter-raised"),
                               (lambda key: None, "invalid-result")):
            with self.subTest(reason=reason):
                executor = self.make_executor()
                executor.submit(KEY, invoke)
                outcome = executor.wait(KEY, WATCHDOG)
                self.assertEqual((outcome.key, outcome.state, outcome.reason, outcome.final),
                                 (KEY, State.UNCERTAIN, reason, True))
                self.assertIsNone(outcome.result)
                self.assertNotIn("raw adapter text", repr(outcome))

    def test_invalid_waits_do_not_cancel_pending_work(self):
        executor = self.make_executor(ParkedExecutor)
        executor.submit(KEY, lambda key: OK)
        for timeout in (-1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    executor.wait(KEY, timeout)
                with self.assertRaises(ValueError):
                    executor.close(timeout)
        executor.release.set()
        self.assertIs(executor.wait(KEY, WATCHDOG).result, OK)


if __name__ == "__main__":
    unittest.main()
