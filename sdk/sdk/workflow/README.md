# Workflow SDK

`sdk.workflow` runs n8n-style node graphs inside a KwikMart host. A host
supplies an event and store context. The graph routes JSON between registered
actions, pauses for a review when needed, and checkpoints each step through
the Storage SDK. Use `MemoryAdapter` for fixtures or `SQLiteAdapter` on local
disk to resume after a process restart.

## Run a receiving review

From the repository root, using a fresh local database:

```sh
db=$(mktemp)
PYTHONPATH=sdk python3 -B sdk/sdk/workflow/examples/receiving_review.py "$db"
PYTHONPATH=sdk python3 -B sdk/sdk/workflow/examples/receiving_review.py "$db"
```

In the first invocation, the example drafts a shortage from 10 accepted
cases out of 12, pauses at `review`, records the lead's decision, and prints
the reviewed 2,900-cent draft. The second invocation returns the same
result without invoking either action again. This example does not post
inventory or send a supplier claim.

## Graph definition

A workflow object has `version: 1`, `id`, `nodes`, and `edges`. A node has
an `id`, a `kind`, and optional `config`. Edges have `from`, `to`, and an
optional `port` defaulting to `out`.

| Kind | Configuration | Output ports |
|---|---|---|
| `trigger` | `config.event` names the event accepted by the graph. Use `manual` with the default runner event type. | `out` carries the event object |
| `action` | `action` names a callable installed by the host; `config` is passed to the callable. | `out` carries the resulting object |
| `branch` | `config.path` is a list of object keys into the single parent output. `config.equals` is the JSON value to compare. Missing fields take the false branch. | `true` or `false`, carrying the original object |
| `approval` | One upstream node. The host supplies a decision for this node. | `approved` or `rejected`, carrying the original object |

A graph has one trigger and no cycles. Fan-out can activate several
downstream nodes. Fan-in waits for its parents to be processed and runs once
with the active inputs, keyed by parent ID; a node with no active inputs is
skipped. Put an approval on **every** path to an action that requires it.
Graphs are limited to 64 nodes and 256 edges. Node configuration, event
inputs, and action outputs are JSON objects limited to 8 KiB each.

## Host integration

1. Register a callable with `ActionRegistry.register(name, capability, handler)`.
   It receives `(invocation, inputs, config)` and returns a JSON object. Use
   `invocation.store_id` to scope domain calls. Version action names (for
   example `receiving.draft.v1`) and retain their semantics for existing runs.
2. Construct `Runner(adapter, registry)`. Call `run(workflow, store_id=...,
   run_id=..., actor=..., event=..., event_type=..., grants=...)`. The run ID
   is scoped to the store and bound to the exact definition, event and actor.
   The host should use a stable event identity for repeat deliveries.
3. If the run is `waiting`, call `decide` with the waiting `node_id`, a
   separate reviewer, the decision, and `workflow.approve`. Call `run` again
   with the original event to continue. `get(store_id=..., run_id=...)`
   returns the current checkpoint, including skipped nodes and decisions.

The host authenticates the store, actors and reviewers and supplies
capability grants. A grant is checked before invoking an action. Actions
are trusted in-process code; the SDK provides no code execution node, HTTP
listener, cron scheduler, visual editor or bundled external connectors.
Handlers must implement their own I/O timeouts. Avoid putting credentials
or unnecessary personal data in events and outputs; checkpoints store them.

### Failures and replay

The runner writes `running` with compare-and-set before calling an action.
Concurrent callers cannot claim the same checkpoint. `complete` runs and
recorded approvals are replayed from storage. `failed` runs retry only when
the host passes `retry_failed=True` and the registered action declares
`replay_safe=True`. The invocation's `operation_key` is stable across
attempts; a side-effecting handler must use it with its own idempotency
or reconciliation boundary. A successful external effect and its local
checkpoint are separate commits.

If a process stops during an action, the checkpoint stays `running`.
After independently establishing that the original executor has stopped,
the host can call `recover_interrupted` with the observed revision and
`workflow.recover`. This marks the action failed without guessing its
external outcome. An unsafe action still cannot retry.

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/workflow/tests -v
```
