# Planogram and Shelf Reset SDK

`sdk.planogram` stores versioned shelf layouts and ordered reset evidence. The
[contract](contract.py) defines the pure layout, task and label functions and
`Coordinator`'s durable API. The coordinator uses one Storage SDK KV record per
`<store_id>/<fixture_id>` in `kwikmart.planogram.v1`. Use `MemoryAdapter` for
fixtures or `SQLiteAdapter` on local disk when evidence must survive a restart.

## Layouts and reset order

`register` seeds a host-confirmed physical baseline without generating work.
Plans give fixture width, blocked spans and SKU slots in integer millimeters. A
slot occupies `[start_mm, start_mm + unit_width_mm * facings)`. Spans may touch
but cannot overlap or extend outside the fixture. Slot IDs are unique within a
layout; the same SKU can appear in multiple slots. `layout.normalize` validates
and sorts the geometry and converts aware datetimes to UTC text. Submit the
original datetime-valued plan shape to `register` and `start`; `reset.tasks`
takes normalized plans for the same fixture.

`start` publishes a strictly higher version (gaps are allowed) and captures its
work list. A new target must be effective at the supplied `at`, cannot be
scheduled earlier than the current version's effective time, and cannot start
while the previous reset is unfinished. Plans and their task lists are retained:
to roll back, publish the old geometry under a new version, not by editing
history. `active_version` is the latest **planned** layout, not proof that the
physical fixture matches it. Inspect the reset's `status` and `completed` list
for progress; an empty work list completes immediately.

Confirm tasks in the captured order: all removals using old geometry, then all
placements using new geometry, then labels for every target slot, including
unchanged slots. Each phase follows the corresponding physical position, then
slot ID. A move is a removal followed by a placement, so swaps do not ask an
operator to place into a position before it has been cleared. Confirmation
records the command ID, task ID, version, actor, UTC time and, for labels, the
verified label payload. Each `completed` entry is a command ID in task order.

## Price provenance and stale labels

Layouts contain no prices. `labels.draft` takes a label task and a trusted price
snapshot: matching `sku`, positive `revision`, nonnegative integer
`amount_minor`, three uppercase ASCII currency letters, `approved=True`, and an
aware `effective_at` at or before `at`. Drafting does not print anything. The
payload includes the price revision and effective instant, so even a revision
change with no amount change can invalidate a pending printout.

For a **new** label confirmation, fetch the authoritative current price and
supply it as `current_price` along with the actual `label` payload. Confirm only
after the host has verified the physical result and checked the current price.
The SDK recomputes the draft and requires an exact match, including field types.
A stale payload conflicts without advancing the reset. Reconcile or replace the
physical label, verify it, and retry with the fresh payload. An invalid,
unapproved or not-yet-effective snapshot is not a valid basis for confirmation.
Only the accepted payload is retained, not the input snapshot. The SDK cannot
independently tell whether the host supplied the latest price.

## Revisions, replay and host boundaries

| Method | Required grant | Replay behavior |
| --- | --- | --- |
| `register` | `planogram.register` | Same canonical baseline returns the current observation, even after progress. A changed baseline conflicts. |
| `start` | `planogram.start` | Same previously started version and canonical plan return the current observation, even after later versions. Changed content conflicts. The baseline is not a started reset. |
| `confirm` | `planogram.confirm` | Same fixture-local command ID, version, task, actor, UTC instant and label return the current observation without another write or price check. Changed evidence under that ID conflicts. |
| `get` | `planogram.read` | Returns the current observation, or `None` for an unregistered fixture. |

Use the observation's opaque positive `revision` as `expected_revision` for a
new `start` or `confirm`. New writes use compare-and-swap; on `Conflict`, reload
and check what has already happened before taking further action. An exact
replay can use the original, now stale revision. A new command cannot confirm
an old version or skip ahead. Confirmation time must not precede reset start.

The host authenticates the actor and authorizes the store and fixture scope
separately from these operation grants, which are checked before storage access.
The SDK does not move stock, post inventory, set prices, submit printer jobs or
manage device retries. Replaying a confirmation acknowledges existing evidence;
it does not repeat physical work. If a print succeeded but no confirmation was
recorded, reconcile the shelf and any host-side print job before trying again.
Planogram revisions cannot make pricing, physical work and evidence recording
one atomic operation. History shares one record, and the Storage SDK caps its
JSON payload at 1 MiB. Before publishing, `start` checks that all completion
records can fit. Actor and command IDs are limited to 128 characters after
ASCII JSON escaping (excluding quotes), and price revisions and amounts must
fit signed 64-bit integers. A fixture with too much history may refuse new work;
this API has no pruning or cancellation operation.

## Runnable fixture

From the repository root, run with Python 3.10+ and no third-party packages.
The fixture simulates operator checks and pricing; it does not print labels.

```sh
PYTHONPATH=sdk python3 -B - <<'PY'
from datetime import datetime, timedelta, timezone

from sdk.planogram import Conflict, Coordinator, labels
from sdk.storage.kwikmart_storage import MemoryAdapter

coordinator = Coordinator(MemoryAdapter())
fixture = dict(store_id="store-a", fixture_id="shelf-4")
t0 = datetime(2030, 4, 12, 9, tzinfo=timezone.utc)
t1 = t0 + timedelta(minutes=10)
t2 = t1 + timedelta(minutes=5)
tea = dict(slot_id="tea", sku="sku-tea", start_mm=0, unit_width_mm=100, facings=2)
coffee = dict(slot_id="coffee", sku="sku-coffee", start_mm=600,
              unit_width_mm=100, facings=1)
baseline = dict(version=1, width_mm=1000, effective_at=t0,
                blocked=[[900, 1000]], slots=[tea, coffee])
target = dict(baseline, version=2, effective_at=t1,
              slots=[dict(tea, start_mm=200), coffee])


def read():
    return coordinator.get(**fixture, grants={"planogram.read"})


def rejects(error_type, operation, **kwargs):
    before = read()
    try:
        operation(**kwargs)
    except error_type:
        pass
    else:
        raise AssertionError(f"expected {error_type.__name__}")
    assert read() == before


seed = coordinator.register(**fixture, plan=baseline, grants={"planogram.register"})
start = dict(fixture, plan=target, at=t1, expected_revision=seed.revision,
             grants={"planogram.start"})
# The proposed tea slot ends at 1050 mm on a 1000 mm fixture.
invalid = dict(target, slots=[dict(tea, start_mm=850)])
rejects(ValueError, coordinator.start, **dict(start, plan=invalid))
started = coordinator.start(**start)
reset = started.data["resets"]["2"]
remove, place, tea_label, coffee_label = reset["tasks"]
assert [t["task_id"] for t in reset["tasks"]] == [
    "2:remove:tea", "2:place:tea", "2:label:tea", "2:label:coffee",
]
assert remove["slot"]["start_mm"] == 0 and place["slot"]["start_mm"] == 200


def confirmation(task, observation, at):
    return dict(fixture, version=2, task_id=task["task_id"],
                command_id=f"done:{task['task_id']}", actor="operator-17", at=at,
                expected_revision=observation.revision, grants={"planogram.confirm"})


rejects(Conflict, coordinator.confirm, **confirmation(place, started, t1))
removed = coordinator.confirm(**confirmation(remove, started, t1))
assert removed.data["resets"]["2"]["status"] == "in_progress"
rejects(Conflict, coordinator.start, **dict(start, plan=dict(target, version=3),
                                           expected_revision=removed.revision))
placed = coordinator.confirm(**confirmation(place, removed, t1))

old_price = dict(sku="sku-tea", revision=7, amount_minor=349, currency="CAD",
                 approved=True, effective_at=t1)
old_draft = labels.draft(tea_label, old_price, at=t1)
new_price = dict(old_price, revision=8, amount_minor=379, effective_at=t2)
label_command = confirmation(tea_label, placed, t2)
rejects(Conflict, coordinator.confirm, **label_command,
        label=old_draft, current_price=new_price)
# In production, verify the replacement on the shelf before confirming it.
verified = labels.draft(tea_label, new_price, at=t2)
labelled = coordinator.confirm(**label_command, label=verified, current_price=new_price)
coffee_price = dict(new_price, sku="sku-coffee", revision=4, amount_minor=599)
complete = coordinator.confirm(**confirmation(coffee_label, labelled, t2),
                               label=labels.draft(coffee_label, coffee_price, at=t2),
                               current_price=coffee_price)
assert complete.data["resets"]["2"]["status"] == "complete"
assert complete.data["plans"]["1"] == seed.data["plans"]["1"]
assert complete.data["commands"][label_command["command_id"]]["label"] == verified

# Lost response: replay the same evidence, not the physical work.
assert coordinator.confirm(**label_command, label=verified) == complete
assert coordinator.start(**start) == complete
assert read() == complete
print("Planogram fixture passed: version 2 complete; stale label rejected; replays unchanged.")
PY
```

Run the slice tests from the same directory:

```sh
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/planogram/tests -v
```
