"""Route a synthetic delivery discrepancy through a review workflow."""

import json
from pathlib import Path
import sys

from sdk.storage.kwikmart_storage import SQLiteAdapter
from sdk.supply.operations import receive
from sdk.workflow import ActionRegistry, Runner, Workflow


WORKFLOW = Workflow({
    "version": 1,
    "id": "receiving-review",
    "nodes": [
        {"id": "delivery", "kind": "trigger", "config": {"event": "delivery.received"}},
        {"id": "draft", "kind": "action", "action": "receiving.draft.v1"},
        {"id": "complete", "kind": "branch", "config": {"path": ["short_cases"], "equals": 0}},
        {"id": "review", "kind": "approval"},
        {"id": "record", "kind": "action", "action": "receiving.reviewed.v1"},
    ],
    "edges": [
        {"from": "delivery", "to": "draft"},
        {"from": "draft", "to": "complete"},
        {"from": "complete", "port": "false", "to": "review"},
        {"from": "review", "port": "approved", "to": "record"},
    ],
})


def draft(context, inputs, config):
    delivery = inputs["delivery"]
    result = receive(delivery["expected_cases"], delivery["accepted_cases"],
                     delivery["units_per_case"], case_cost_cents=1450)
    return {"accepted_units": result.accepted_units, "short_cases": result.short_cases,
            "claim_cents": result.claim_cents}


def reviewed(context, inputs, config):
    return {**inputs["review"], "status": "reviewed_draft"}


def main(path: Path):
    registry = ActionRegistry()
    registry.register("receiving.draft.v1", "receiving.draft", draft, replay_safe=True)
    registry.register("receiving.reviewed.v1", "receiving.review", reviewed, replay_safe=True)
    scope = {"store_id": "demo", "run_id": "delivery-18"}
    event = {"expected_cases": 12, "accepted_cases": 10, "units_per_case": 6}
    adapter = SQLiteAdapter(str(path))
    try:
        runner = Runner(adapter, registry)

        def run_delivery():
            return runner.run(WORKFLOW, **scope, actor="receiver", event=event,
                              event_type="delivery.received",
                              grants=("receiving.draft", "receiving.review"))

        result = run_delivery()
        if result.status == "waiting":
            print(f"waiting for {result.active_node}")
            runner.decide(WORKFLOW, **scope, node_id="review", reviewer="lead",
                          approved=True, grants=("workflow.approve",))
            result = run_delivery()
        print(json.dumps(result.steps["record"]["output"], sort_keys=True))
    finally:
        adapter.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} DATABASE")
    main(Path(sys.argv[1]))
