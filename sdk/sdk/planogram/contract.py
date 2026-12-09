"""Integrator-owned v1 interfaces for versioned fixture resets.

One KV record per authoritative ``<store_id>/<fixture_id>``. The host owns
physical work, inventory, effective pricing, printing and authentication.
This SDK retains immutable layouts and ordered task completion evidence.
The initial registered version represents the host's confirmed baseline.

Pure module APIs:

* ``layout.normalize(plan) -> dict`` accepts exactly ``version`` (positive
  int), ``width_mm`` (positive int), ``effective_at`` (aware datetime),
  ``blocked`` (list of [start_mm, end_mm] pairs), ``slots`` (list of dicts
  with exactly ``slot_id, sku, start_mm, unit_width_mm, facings``).
  Half-open spans use integer millimeters, start >= 0, end <= fixture width,
  end > start. A slot ends at start + width * facings. Reject any overlap
  between slots or between slots and blocked zones; blocked zones must not
  overlap each other. Contiguous is fine. Slot IDs unique; repeated SKUs fine.
  Return JSON shape with normalized UTC text, blocked sorted by position,
  slots sorted by (start_mm, slot_id), no aliases to inputs.
* ``reset.tasks(previous, target) -> list[dict]`` takes normalized plans for
  the same fixture, with increasing version (validate). For every removed
  or changed slot, emit remove referencing old geometry; for each added or
  changed slot, emit place referencing new geometry. An unchanged slot emits
  neither. A move is remove + place; emit ALL removes before any places.
  Then emit label for every target slot, including unchanged ones. Each task
  is ``{task_id, kind, slot}`` with slot a copy, and task ID equal to
  ``<target version>:<kind>:<slot_id>``. Within each phase sort by source or
  target position then slot ID. No effect or clock access.
* ``labels.draft(task, price, *, at) -> dict`` for label tasks only; the price
  is a dict with exactly ``sku, revision, amount_minor, currency, approved,
  effective_at``. SKU must match, revision positive int, amount nonnegative
  int (no bool), both integers <= 2**63 - 1, currency three uppercase ASCII letters, approved exactly
  True, effective_at aware datetime <= at (aware datetime). Return
  ``{task_id, sku, price_revision, amount_minor, currency, effective_at}``,
  where effective_at is canonical UTC text. No printer call. The trusted host
  must supply the authoritative current price snapshot at confirmation; the
  SDK cannot verify freshness of caller assertions independently.

Durable public API (``Coordinator(adapter)`` in ``sdk.planogram`` with
``Observation``, ``Conflict``, ``CapabilityError`` re-exported):

* ``register(*, store_id, fixture_id, plan, grants=())`` requires
  ``planogram.register``. Seed the baseline (CAS create), same canonical
  baseline is a no-op even after progress; changed seed conflicts.
* ``start(*, store_id, fixture_id, plan, at, expected_revision, grants=())``
  requires ``planogram.start``. Target version must exceed the most recent
  version (gaps permitted), be effective at ``at`` and have an effective
  timestamp no earlier than the current version. Previous reset must be
  complete. Idempotency key is target version: identical canonical plan
  already started returns current observation, changed content conflicts;
  the original baseline version is not a started reset. Capture the tasks at
  start; if none, immediately mark reset complete. Reject a reset that cannot
  fit its completion evidence within the Storage SDK payload limit. Retain all prior versions
  and resets. Rollback means publishing a new version, not changing history.
* ``confirm(*, store_id, fixture_id, version, task_id, command_id, actor,
  at, expected_revision, label=None, current_price=None, grants=())`` requires
  ``planogram.confirm``. Confirm only the next task for the active version in
  order, never a stale version with a new command. ``at`` aware and no earlier
  than reset start. For labels require proposed payload ``label`` exactly
  equal (types included) to ``labels.draft(task, current_price, at=at)``;
  stale or changed label fails before writing. Nonlabel tasks reject price
  or label. Record only label payload, not the price snapshot. A replay of
  the same command (same version/task/actor/UTC at/label) returns current
  state before CAS and before rechecking price, no new evidence; changed
  content under the same ID conflicts. Actor and command IDs are limited to
  128 characters in ASCII-escaped JSON, excluding quotes. Mark complete after
  the last task.
* ``get(*, store_id, fixture_id, grants=())`` requires ``planogram.read`` and
  returns Observation or None. Other methods return Observation. Check grants
  before storage access. New changes require positive matching revisions;
  use CAS and map Storage Conflict to contract Conflict. Absent fixture is
  ValueError on start/confirm. Malformed input is ValueError. Stale revision,
  version or label, reused identity, out-of-order task or unfinished reset
  conflicts. Require host scope checks independently of exact operation grants.

Canonical state::

    {
      "store_id": str, "fixture_id": str, "baseline_version": int,
      "active_version": int, "plans": {str(version): normalized_plan},
      "resets": {str(version): {"status": "in_progress" | "complete",
                               "started_at": ISO, "tasks": [task, ...],
                               "completed": [command_id, ...]}},
      "commands": {command_id: {"version": int, "task_id": str,
                                 "actor": str, "at": ISO, "label": dict | None}},
    }

Active version names the latest planned layout, not physical completion; the
reset status and completion evidence explain any difference. There is no
printer transport, job retry or stock posting. Never confirm printing before
the host has verified the physical result and checked the current price.
"""
from dataclasses import dataclass
from datetime import timezone
from typing import Any

from ..supply.validate import nonempty, timestamp

SPACE = "kwikmart.planogram.v1"
COMPLETION_ID_LENGTH = 128
MAX_PRICE_INTEGER = 2**63 - 1


class CapabilityError(Exception):
    """The trusted host did not grant the operation."""


class Conflict(Exception):
    """The operation conflicts with current or recorded evidence."""


@dataclass(frozen=True)
class Observation:
    revision: int
    data: dict[str, Any]


def require(grants, capability):
    try:
        granted = not isinstance(grants, (str, bytes)) and capability in grants
    except TypeError:
        granted = False
    if not granted:
        raise CapabilityError(f"requires {capability}")


def identifier(value, label):
    value = nonempty(value, label)
    if "/" in value or any(not char.isprintable() for char in value):
        raise ValueError(f"{label} must be printable and slash-free")
    return value


def iso(value, label):
    value = timestamp(value, label)
    try:
        return value.astimezone(timezone.utc).isoformat()
    except OverflowError as error:
        raise ValueError(f"{label} is outside the UTC range") from error


def fixture_key(store_id, fixture_id):
    return f"{identifier(store_id, 'store ID')}/{identifier(fixture_id, 'fixture ID')}"
