from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest

from sdk.storage.kwikmart_storage import MemoryAdapter, SQLiteAdapter
from sdk.workflow import ActionRegistry, CapabilityError, RunConflict, Runner, Workflow


def graph(*nodes, edges):
    return {
        "version": 1,
        "id": "test-flow",
        "nodes": [{"id": "start", "kind": "trigger", "config": {"event": "manual"}}, *nodes],
        "edges": edges,
    }


def action(node_id):
    return {"id": node_id, "kind": "action", "action": node_id}


def edge(source, target, port="out"):
    return {"from": source, "to": target, "port": port}


SCOPE = {"store_id": "store-a", "run_id": "delivery-18"}
START = {**SCOPE, "actor": "receiver", "event": {"short": 2}, "grants": ("supply.draft",)}


class WorkflowTest(unittest.TestCase):
    def test_graph_validation_rejects_bad_versions_ports_and_cycles(self):
        baseline = graph(action("first"), edges=[edge("start", "first")])
        for update in (
            {"version": True}, {"version": 2},
            {"edges": [edge("start", "first", "true")]},
            {"edges": [edge("start", "first"), edge("first", "first")]},
            {"edges": [edge("start", "unknown")]},
            {"nodes": [*baseline["nodes"], action("first")]},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                Workflow(deepcopy(baseline) | update)

    def test_branch_and_fan_in_use_only_active_parent_outputs(self):
        workflow = Workflow(graph(
            {"id": "if", "kind": "branch", "config": {"path": ["short"], "equals": 0}},
            action("match"), action("other"), action("always"), action("merge"),
            edges=[edge("start", "if"), edge("if", "match", "true"), edge("if", "other", "false"),
                   edge("start", "always"), edge("match", "merge"), edge("other", "merge"),
                   edge("always", "merge")],
        ))
        registry = ActionRegistry()
        for node in ("match", "other", "always", "merge"):
            registry.register(node, "supply.draft", lambda context, inputs, config: inputs)
        runner = Runner(MemoryAdapter(), registry)
        for value, executed, skipped in ((0, "match", "other"), (False, "other", "match")):
            with self.subTest(value=value):
                result = runner.run(workflow, **(START | {"run_id": executed, "event": {"short": value}}))
                self.assertEqual(result.status, "complete")
                self.assertEqual(result.steps[skipped]["status"], "skipped")
                self.assertEqual(set(result.steps["merge"]["output"]), {"always", executed})

    def test_sqlite_restart_approval_and_replay_through_action(self):
        workflow = Workflow(graph(
            action("draft"), {"id": "review", "kind": "approval"}, action("publish"),
            edges=[edge("start", "draft"), edge("draft", "review"),
                   edge("review", "publish", "approved")],
        ))
        calls = []

        def handler(context, inputs, config):
            calls.append((context.store_id, context.node_id))
            return next(iter(inputs.values()))

        registry = ActionRegistry()
        for node in ("draft", "publish"):
            registry.register(node, "supply.draft", handler)

        with ExitStack() as stack:
            directory = stack.enter_context(TemporaryDirectory())
            path = str(Path(directory) / "workflow.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                waiting = Runner(adapter, registry).run(workflow, **START)
            finally:
                adapter.close()
            self.assertEqual((waiting.status, waiting.active_node), ("waiting", "review"))

            adapter = SQLiteAdapter(path)
            stack.callback(adapter.close)
            runner = Runner(adapter, registry)
            decision = {**SCOPE, "node_id": "review", "reviewer": "lead", "approved": True,
                        "grants": ("workflow.approve",)}
            with self.assertRaises(CapabilityError):
                runner.decide(workflow, **(decision | {"grants": ()}))
            with self.assertRaises(CapabilityError):
                runner.decide(workflow, **(decision | {"reviewer": "receiver"}))
            self.assertIsNone(runner.get(store_id="store-b", run_id=SCOPE["run_id"]))
            runner.decide(workflow, **decision)
            complete = runner.run(workflow, **START)
            self.assertEqual(complete.steps["publish"]["output"], {"short": 2})
            self.assertEqual(runner.run(workflow, **START), complete)
            self.assertEqual(runner.decide(workflow, **decision), complete)
            self.assertEqual(calls, [("store-a", "draft"), ("store-a", "publish")])
            with self.assertRaises(RunConflict):
                runner.run(workflow, **(START | {"event": {"short": 1}}))
            with self.assertRaises(RunConflict):
                runner.decide(workflow, **(decision | {"approved": False}))
            rejected_start = START | {"run_id": "rejected"}
            self.assertEqual(runner.run(workflow, **rejected_start).status, "waiting")
            runner.decide(workflow, **(decision | {"run_id": "rejected", "approved": False}))
            rejected = runner.run(workflow, **rejected_start)
            self.assertEqual(rejected.steps["publish"]["status"], "skipped")
            self.assertEqual(calls, [
                ("store-a", "draft"), ("store-a", "publish"), ("store-a", "draft"),
            ])

    def test_capability_gate_and_failed_action_retry_keep_stable_key(self):
        workflow = Workflow(graph(action("draft"), edges=[edge("start", "draft")]))
        calls = []

        def handler(context, inputs, config):
            calls.append(context)
            if context.attempt == 1:
                raise RuntimeError("private provider error")
            return {"ok": True}

        registry = ActionRegistry()
        registry.register("draft", "supply.draft", handler, replay_safe=True)
        runner = Runner(MemoryAdapter(), registry)
        with self.assertRaises(CapabilityError):
            runner.run(workflow, **(START | {"grants": ()}))
        self.assertEqual(calls, [])
        failed = runner.run(workflow, **START)
        self.assertEqual(failed.steps["draft"]["error"], "action_failed")
        self.assertNotIn("private", str(failed))
        self.assertEqual(runner.run(workflow, **START), failed)
        with self.assertRaises(ValueError):
            runner.run(workflow, **START, retry_failed="false")
        self.assertEqual(len(calls), 1)
        self.assertEqual(runner.run(workflow, **START, retry_failed=True).status, "complete")
        self.assertEqual([call.attempt for call in calls], [1, 2])
        self.assertEqual(calls[0].operation_key, calls[1].operation_key)

    def test_concurrent_replay_does_not_invoke_claimed_node(self):
        workflow = Workflow(graph(action("draft"), edges=[edge("start", "draft")]))
        entered, release = Event(), Event()
        completed = []

        def handler(context, inputs, config):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("worker wait timed out")
            return {"ok": True}

        registry = ActionRegistry()
        registry.register("draft", "supply.draft", handler)
        adapter = MemoryAdapter()
        thread = Thread(target=lambda: completed.append(Runner(adapter, registry).run(workflow, **START)))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(Runner(adapter, registry).run(workflow, **START).status, "running")
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0].status, "complete")

    def test_explicit_interruption_recovery_does_not_allow_unsafe_retry(self):
        workflow = Workflow(graph(action("draft"), edges=[edge("start", "draft")]))
        registry = ActionRegistry()

        def interrupted(context, inputs, config):
            raise SystemExit()

        registry.register("draft", "supply.draft", interrupted)
        runner = Runner(MemoryAdapter(), registry)
        with self.assertRaises(SystemExit):
            runner.run(workflow, **START)
        interrupted_run = runner.get(**SCOPE)
        self.assertEqual(interrupted_run.status, "running")
        failed = runner.recover_interrupted(
            workflow, **SCOPE, expected_revision=interrupted_run.revision, grants=("workflow.recover",),
        )
        self.assertEqual(failed.steps["draft"]["error"], "interrupted")
        with self.assertRaises(RunConflict):
            runner.run(workflow, **START, retry_failed=True)
