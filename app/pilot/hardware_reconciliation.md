# Training-only device reconciliation

Use a disposable pilot database populated by a fixture that binds and claims a
hardware job. The original store, lane, device, job ID and attempt ID are all
required; a legacy `fulfill-sale --simulate lost` job has no scoped attempt and
cannot enter this workflow. The [offline host](hardware_host.md) can create
bindings with configured fixtures; the POS quote bridge does not. Its separate
receipt-copy API does not dispatch these training authorization records.
The CLI requires `--simulate`. Reviewer and approver names are self-reported
training labels, not authenticated identities or grants. Do not use this CLI
on a live or restored lane database.

For example, after a fixture has issued a receipt and lost the ACK, substitute
its exact scope and identifiers (Bash, from the repository root):

```sh
export PYTHONPATH="$PWD:$PWD/sdk"
scope=(--simulate --store shop --lane lane-1 --device printer-1 \
       --job-id "$job_id" --attempt-id "$attempt_id")
python3 -B -m app.pilot --db training.sqlite show-device-review "${scope[@]}"
python3 -B -m app.pilot --db training.sqlite record-device-review "${scope[@]}" \
    --review-id check-1 --reviewer attendant-1 --source training-inspection \
    --evidence-ref tray-check-1 --finding uncertain
python3 -B -m app.pilot --db training.sqlite authorize-device-followup "${scope[@]}" \
    --review-id check-1 --authorization-id approval-1 --approver lead-1 --action reprint
```

A review appends a timestamped finding against the original attempt, with an
opaque fixture reference (no receipt text, card data, or free-form notes).
Retry with the same review ID and identical fields to get the same record; a
changed request with that ID is rejected. Review does not write an SDK result,
mark the spool job `done`, or rearm it. `show-device-review` shows both tracks.
Missing or non-final evidence can leave the outcome uncertain; opposing
findings show `conflict`. Late SDK evidence follows the original spool rules
and is displayed together with, not in place of, earlier reviews. The ordinary
checkout queue still reports the spool's status, not the training assessment.

A training follow-up has a fresh `training-…` ID and is linked to the exact
original attempt and supporting review. It is an authorization record only:
`dispatchable` is always false and the ID cannot be bound or claimed. Identical
retries return the same historical record; a second authorization against the
same attempt is rejected. In particular:

- **Reprint:** an unresolved receipt or bag imprint can have a copy authorized;
  the original may already have printed. A late ACK does not remove history or
  make an authorization dispatchable. Neither the original nor the copy runs
  from this CLI.
- **Bag remainder:** a sale can jam after delivering some bags, but each job
  covers only one ordinal. Inspect each scoped attempt independently. Here
  `confirmed_bags` means the count for the displayed ordinal (`null` if unknown).
  Authorize one bag for a specific undelivered ordinal only with final executor
  evidence, an exact `simulated-readback` review of `not-delivered`, and a separate
  approver and authorization ID. Record the executor's final observation first,
  then check the fixture and record **positive `FINAL/0` readback**. The CLI
  records the reviewer's fixture assertion; it does not query the fixture.
  Absence of an ACK, `UNAVAILABLE/0`, or an empty tray is not positive readback.
  Proven non-dispatch alone is also insufficient
  for the training authorization. Confirmed delivery or conflicting evidence
  blocks authorization; there is no batch retry.

Neither action touches tender, sale allocations, stock posting or simulator
physical effects. Live follow-up dispatch would need authenticated scoped
authorization, trusted evidence, and a new claimable job type in the spool;
these training records are not a migration path to live dispatch.

## Upgrade and verification

Schema v5 adds the review and training follow-up tables. A v4 upgrade preserves
all job IDs, claims, observations and statuses. Before opening an existing
file, stop dispatch and take a checked snapshot with the pre-upgrade pilot's
`backup` command (opening with v5 migrates even for `backup`). No downgrade is
provided. As with v4, a restored snapshot does not account for subsequent
physical effects: stop and reconcile manually before any lane is released.

```sh
PYTHONPATH="$PWD:$PWD/sdk" python3 -B -m unittest app.pilot.test_hardware_reconciliation
ctest --preset dev -R 'app\.(hardware_reconciliation|hardware_spool|pilot_receiving)'
```
