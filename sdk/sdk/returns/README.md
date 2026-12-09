# Receipt-linked returns and deposit refunds

`sdk.returns` is a Python 3.10+ standard-library SDK for recording return evidence
and refund intents. One [Storage SDK](../storage/) KV record per authoritative
`<store_id>/<sale_id>` in `kwikmart.returns.v1` keeps the sale, its return cases,
and command history under one revision. Use `SQLiteAdapter` on local disk for
durable evidence, or `MemoryAdapter` for nonpersistent fixtures. See
[`contract.py`](contract.py) for the public contract and record shape.

## Record a deposit return and reconcile the original attempt

Run from the repository root. This fixture uses a temporary SQLite file and a
synthetic provider lookup. The receipt contains separate merchandise and deposit
lines for the same SKU. Of four deposits sold at 65 CAD minor units each, one was
already refunded. The clerk requests the three remaining units, the inspector
accepts two, and a different actor approves a 130-minor-unit intent on the
original tender. The provider outcome is initially unknown.

```sh
PYTHONPATH=sdk python3 -B - <<'PY'
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from sdk.returns import Coordinator, entitlement
from sdk.storage.kwikmart_storage import SQLiteAdapter

sale = dict(store_id="store-a", sale_id="sale-101")
return_id = "return-1"
sold_at = datetime(2030, 1, 1, tzinfo=timezone.utc)


def record(api, kind, before, command_id, actor, minute, **fields):
    return api.command(
        kind, **sale, return_id=return_id, command_id=command_id, actor=actor,
        at=sold_at + timedelta(days=1, minutes=minute),
        expected_revision=before.revision, grants={f"returns.{kind}"}, **fields,
    )


with TemporaryDirectory() as directory:
    path = str(Path(directory) / "returns.sqlite")
    with closing(SQLiteAdapter(path)) as adapter:
        api = Coordinator(adapter)
        registered = api.register(
            **sale, receipt_id="receipt-101", tender_id="tender-101",
            currency="CAD", captured_minor=1960, sold_at=sold_at,
            lines=[
                dict(line_id="drink-line", sku="drink", kind="merchandise",
                     sold_units=4, unit_refund_minor=425),
                dict(line_id="deposit-line", sku="drink", kind="deposit",
                     sold_units=4, unit_refund_minor=65, prior_refunded_units=1),
            ],
            grants={"returns.register"},
        )
        requested = record(api, "request", registered, "cmd-request", "clerk-1", 1,
                           line_id="deposit-line", requested_units=3)
        inspected = record(api, "inspect", requested, "cmd-inspect", "inspector-1", 2,
                           accepted_units=2, restock_units=0)
        approved = record(api, "approve", inspected, "cmd-approve", "manager-1", 3)
        intent = approved.data["cases"][return_id]["intent"]
        assert (intent["amount_minor"], intent["currency"], intent["tender_id"]) == (
            130, "CAD", "tender-101",
        )
        unknown = dict(attempt_id=intent["attempt_id"], outcome="unknown")
        pending = record(api, "resolve", approved, "cmd-unknown", "reconciler-1", 4,
                         **unknown)
        # Fixture only: the provider eventually reports success for this attempt.
        fixture_lookup = {intent["attempt_id"]: "provider-ref-101"}

    with closing(SQLiteAdapter(path)) as adapter:
        api = Coordinator(adapter)
        loaded = api.get(**sale, grants={"returns.read"})
        assert loaded == pending
        assert loaded.data["cases"][return_id]["status"] == "unknown"
        # Simulate a lost SDK reply: retry the exact command, even with its old revision.
        replay = record(api, "resolve", approved, "cmd-unknown", "reconciler-1", 4,
                        **unknown)
        assert replay == loaded
        attempt = loaded.data["cases"][return_id]["intent"]["attempt_id"]
        # A new observation gets a new command ID, but uses the original attempt ID.
        final = record(api, "resolve", loaded, "cmd-confirmed", "reconciler-1", 5,
                       attempt_id=attempt, outcome="confirmed",
                       provider_reference=fixture_lookup[attempt])
        assert final.data["cases"][return_id]["status"] == "refunded"
        assert final.data["history"] == [
            "cmd-request", "cmd-inspect", "cmd-approve", "cmd-unknown", "cmd-confirmed",
        ]
        assert entitlement.remaining_units(final.data, "deposit-line") == 1
        assert entitlement.remaining_units(final.data, "drink-line") == 4
        print("recorded confirmation: 130 CAD minor units; 1 deposit unit remaining")
PY
```

## Entitlement, replay, and lost responses

- **Entitlement is per original line, not per SKU.** Imported prior refunds and
  requested units reduce availability. Inspection releases unaccepted units;
  accepted units still count while inspected, approved, unknown, or refunded.
  Rejection, pre-approval cancellation, and definitive decline release the
  case's reservation. `entitlement.refund_minor` prices units at the original
  allocation but does not check or reserve remaining entitlement. The capture
  ceiling covers all sold units at registration, including prior refunds.
- **Lost SDK or storage reply:** resend the same command ID and normalized
  content (including actor and timestamp). With the same operation grant, a
  known replay returns the *current* observation without a write, even if the
  original revision is stale. Changed content under the same ID raises
  `Conflict`. A new command requires a matching positive `expected_revision`;
  storage compare-and-set (CAS) prevents competing writers from spending the
  same entitlement. On a CAS conflict, the coordinator rereads to recognize an
  identical concurrent commit. Otherwise reload, check the current evidence,
  and re-evaluate before retrying. Re-registering the identical sale seed also
  returns current evidence; it never resets progress. Invalid command data,
  over-entitlement, or an illegal transition is a `ValueError`, not permission
  to retry an external effect.
- **Lost payment-provider reply:** the approval must already be durable before
  the host attempts a refund. Keep an ambiguous outcome `unknown` and reconcile
  the persisted intent by its original `attempt_id`, even after a restart. A
  timeout is not a decline or permission to submit a new refund. Use only a
  host/provider retry protocol that guarantees idempotency for that same
  attempt. Record each new observation under a new command ID with the same
  attempt ID. Confirmation or definitive decline requires a verified provider
  reference; if still uncertain, keep the units reserved. There is no
  cancellation or replacement intent after approval.

## Host responsibilities and rollout limits

The coordinator requires the exact operation grant before accessing storage:
`returns.register`, `returns.read`, or `returns.<kind>` (`request`, `inspect`,
`approve`, `resolve`, `cancel`). A missing grant raises `CapabilityError`, even
on a replay. The host authenticates the actor, authorizes the store and sale,
supplies the operation grant, and verifies sale and provider evidence; record
keys are not an access-control boundary. The host also owns cross-sale/provider
deduplication and recovery, including how to find unresolved intents after a
restart (`get` reads by known store and sale). Keep customer personal data and
payment credentials out of opaque IDs, references, and free-text reasons.

Approval records an intent, not a payment. `refunded` records the host's verified
confirmation, not an SDK transfer of funds. Restock units are inspection evidence
only (zero for deposits); no command posts stock, changes a receipt, or calls a
payment provider. The host authorizes and executes any stock movement separately.

Start with synthetic evidence, then restrict any pilot to stores with verifiable
receipt history, known prior refunds, a durable KV CAS adapter, and a provider
that can reconcile the original attempt. V1 supports receipt-linked returns with
one original tender and positive, uniform per-unit refundable allocations in
integer minor units, including historical discounts and tax. It does not cover
receiptless or cross-store returns, split tender, or nonuniform allocations. It
does not discover external refunds or refresh imported prior refunds. Route
unsupported cases to the host's authorized exception process without guessing
entitlement. Pause new approvals and refund dispatch for the affected scope if
sale or refund evidence is missing or contradictory, external refunds cannot be
accounted for, authorization or durable CAS fails, or an ambiguous effect cannot
be reconciled. Test backup and restore with pending intents before rollout and
monitor per-sale record size (the Storage SDK caps payloads at 1 MiB). Preserve
existing records and continue authorized reconciliation by original attempt;
do not clear history, release unknown reservations, or issue replacement
attempts to work around a stop.

## Tests

From the repository root, run the example above and these offline tests:

```sh
# Durable acceptance on real local SQLite only.
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/returns/tests -p test_returns.py -v
# All returns tests: SQLite acceptance, memory-adapter races, and pure checks.
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/sdk/returns/tests -v
```

The SQLite acceptance checks unknown and confirmed evidence after close/reopen,
original-attempt linkage, historical amount and remaining units, replay without a
revision/history change, stale and altered commands, exact grants before storage
access, and separate store keys. Provider results are synthetic; this does not
certify a live provider, host authorization, or stock integration.
