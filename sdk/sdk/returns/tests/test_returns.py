"""Durable Coordinator acceptance tests on local SQLite.

The fixture supplies synthetic sale evidence and reconciliation observations.
It does not call a payment provider or post inventory.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sdk.returns import CapabilityError, Conflict, Coordinator, entitlement
from sdk.returns.contract import attempt_id
from sdk.storage.kwikmart_storage import SQLiteAdapter


SOLD_AT = datetime(2030, 1, 1, 8, tzinfo=timezone(timedelta(hours=-5)))
STORE = "store-a"
SALE = "sale-1"
RETURN = "return-1"
DEPOSIT = "deposit-1"
MERCH = "merch-1"


class Text(str, Enum):
    STORE = STORE
    SALE = SALE
    DEPOSIT = DEPOSIT
    SKU = "drink"
    CAD = "CAD"
    DEPOSIT_KIND = "deposit"
    REQUEST = "request"
    LINE_FIELD = "line_id"
    RETURN = RETURN
    COMMAND = "cmd-request"
    CLERK = "clerk-1"
    UNKNOWN = "unknown"
    REFERENCE = "pending-ref"


class HidesSlash(str):
    def __contains__(self, item):
        return False


def register(api, **overrides):
    fields = dict(
        store_id=STORE, sale_id=SALE, receipt_id="receipt-1", tender_id="tender-1",
        currency="CAD", captured_minor=1600, sold_at=SOLD_AT,
        lines=[
            dict(line_id=MERCH, sku="drink", kind="merchandise",
                 sold_units=3, unit_refund_minor=425),
            dict(line_id=DEPOSIT, sku="drink", kind="deposit",
                 sold_units=5, unit_refund_minor=65, prior_refunded_units=1),
        ],
        grants={"returns.register"},
    )
    return api.register(**(fields | overrides))


def view(api, *, store_id=STORE, grants=frozenset({"returns.read"})):
    return api.get(store_id=store_id, sale_id=SALE, grants=grants)


def send(api, kind, revision, *, step=1, **overrides):
    fields = dict(
        store_id=STORE, sale_id=SALE, return_id=RETURN, command_id=f"cmd-{kind}",
        actor="clerk-1", at=SOLD_AT + timedelta(days=1, minutes=step),
        expected_revision=revision, grants={f"returns.{kind}"},
    )
    return api.command(kind, **(fields | overrides))


class SQLiteReturnsTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "returns.sqlite")

    @contextmanager
    def coordinator(self):
        adapter = SQLiteAdapter(self.path)
        try:
            yield Coordinator(adapter)
        finally:
            adapter.close()

    def assert_capacity(self, observation, *, deposit):
        self.assertEqual(entitlement.remaining_units(observation.data, DEPOSIT), deposit)
        self.assertEqual(entitlement.remaining_units(observation.data, MERCH), 3)

    def test_unknown_survives_reopen_and_reconciles_the_original_attempt(self):
        attempt = attempt_id(STORE, SALE, RETURN)
        unknown = dict(command_id="cmd-unknown", step=4, actor="reconciler-1",
                       attempt_id=attempt, outcome="unknown")
        with self.coordinator() as api:
            seed = register(api)
            self.assert_capacity(seed, deposit=4)  # One of five units was previously refunded.
            requested = send(api, "request", seed.revision, line_id=DEPOSIT, requested_units=4)
            self.assertEqual(requested.data["cases"][RETURN]["status"], "requested")
            self.assert_capacity(requested, deposit=0)

            inspected = send(api, "inspect", requested.revision, step=2, actor="inspector-1",
                             accepted_units=2, restock_units=0)
            self.assertEqual(inspected.data["cases"][RETURN]["status"], "inspected")
            self.assert_capacity(inspected, deposit=2)  # Unaccepted units are reusable.

            approved = send(api, "approve", inspected.revision, step=3, actor="approver-1")
            self.assertEqual(approved.data["cases"][RETURN]["status"], "approved")
            intent = {
                "attempt_id": attempt, "tender_id": "tender-1", "currency": "CAD",
                "amount_minor": 130,  # Two accepted units at the historical 65 minor units.
                "actor": "approver-1", "at": "2030-01-02T13:03:00+00:00",
            }
            self.assertEqual(approved.data["cases"][RETURN]["intent"], intent)
            ambiguous = send(api, "resolve", approved.revision, **unknown)
            self.assertGreater(ambiguous.revision, approved.revision)

        with self.coordinator() as api:
            loaded = view(api)
            self.assertEqual(loaded, ambiguous)
            case = loaded.data["cases"][RETURN]
            self.assertEqual(case["status"], "unknown")
            self.assertEqual(case["intent"], intent)
            self.assertEqual(case["resolution"], {
                "outcome": "unknown", "provider_reference": None,
                "actor": "reconciler-1", "at": "2030-01-02T13:04:00+00:00",
            })
            self.assert_capacity(loaded, deposit=2)
            confirmed = dict(command_id="cmd-confirmed", step=5, actor="reconciler-2",
                             attempt_id=case["intent"]["attempt_id"], outcome="confirmed",
                             provider_reference="ref-1")

            # Known replays use the current observation, not the stale revision, and do not write.
            self.assertEqual(send(api, "resolve", approved.revision, **unknown), loaded)
            self.assertEqual(send(api, "approve", inspected.revision,
                                  step=3, actor="approver-1"), loaded)
            with self.assertRaises(Conflict):
                send(api, "resolve", approved.revision, **confirmed)  # New command, stale revision.
            with self.assertRaises(Conflict):
                send(api, "resolve", loaded.revision,
                     **(unknown | {"provider_reference": "changed-reference"}))
            with self.assertRaises(ValueError):
                send(api, "cancel", loaded.revision, reason="withdrawn")
            with self.assertRaises(ValueError):
                send(api, "resolve", loaded.revision, **(confirmed | {"attempt_id": "other-attempt"}))
            with self.assertRaises(ValueError):
                send(api, "request", loaded.revision, return_id="return-extra",
                     command_id="cmd-extra", line_id=DEPOSIT, requested_units=3)
            self.assertEqual(view(api), loaded)

            refunded = send(api, "resolve", loaded.revision, **confirmed)
            self.assertGreater(refunded.revision, loaded.revision)

        with self.coordinator() as api:
            final = view(api)
            self.assertEqual(final, refunded)
            self.assertEqual(final.data["sale"], seed.data["sale"])
            self.assertEqual(final.data["sale"]["receipt_id"], "receipt-1")
            self.assertEqual(final.data["sale"]["lines"][DEPOSIT]["unit_refund_minor"], 65)
            self.assertEqual(final.data["cases"], {RETURN: {
                "line_id": DEPOSIT, "requested_units": 4, "status": "refunded",
                "inspection": {
                    "accepted_units": 2, "restock_units": 0,
                    "actor": "inspector-1", "at": "2030-01-02T13:02:00+00:00",
                },
                "intent": intent,
                "resolution": {
                    "outcome": "confirmed", "provider_reference": "ref-1",
                    "actor": "reconciler-2", "at": "2030-01-02T13:05:00+00:00",
                },
                "cancellation": None,
            }})
            history = ["cmd-request", "cmd-inspect", "cmd-approve", "cmd-unknown", "cmd-confirmed"]
            self.assertEqual(final.data["history"], history)
            self.assertEqual(set(final.data["commands"]), set(history))
            for command_id, actor, minute, outcome, reference in (
                ("cmd-unknown", "reconciler-1", "04", "unknown", None),
                ("cmd-confirmed", "reconciler-2", "05", "confirmed", "ref-1"),
            ):
                with self.subTest(command_id=command_id):
                    self.assertEqual(final.data["commands"][command_id], {
                        "command_id": command_id, "kind": "resolve", "return_id": RETURN,
                        "actor": actor, "at": f"2030-01-02T13:{minute}:00+00:00",
                        "attempt_id": attempt, "outcome": outcome, "provider_reference": reference,
                    })
            self.assert_capacity(final, deposit=2)
            self.assertEqual(send(api, "resolve", approved.revision, **unknown), final)
            self.assertEqual(send(api, "resolve", loaded.revision, **confirmed), final)
            with self.assertRaises(ValueError):
                send(api, "request", final.revision, return_id="return-extra",
                     command_id="cmd-extra", line_id=DEPOSIT, requested_units=3)
            self.assertEqual(view(api), final)
            # The exact remaining quantity is usable, and the unused command ID can be reused.
            extra = send(api, "request", final.revision, return_id="return-extra",
                         command_id="cmd-extra", line_id=DEPOSIT, requested_units=2)
            self.assert_capacity(extra, deposit=0)

    def test_identifier_validation_uses_underlying_text(self):
        common = dict(
            receipt_id="receipt-1", tender_id="tender-1", currency="CAD",
            captured_minor=1, sold_at=SOLD_AT,
            lines=[dict(line_id="line-1", sku="sku", kind="merchandise",
                        sold_units=1, unit_refund_minor=1)],
            grants={"returns.register"},
        )
        with self.coordinator() as api:
            for field in ("store_id", "sale_id"):
                arguments = common | {"store_id": "store-1", "sale_id": "sale-1",
                                      field: HidesSlash("a/b")}
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "slash"):
                    api.register(**arguments)

    def test_string_enum_sale_evidence_is_stored_as_plain_text(self):
        line = dict(line_id=Text.DEPOSIT, sku=Text.SKU, kind=Text.DEPOSIT_KIND,
                    sold_units=1, unit_refund_minor=65)
        with self.coordinator() as api:
            seed = register(api, store_id=Text.STORE, sale_id=Text.SALE,
                            currency=Text.CAD, lines=[line])
            canonical = dict(line_id=DEPOSIT, sku="drink", kind="deposit",
                             sold_units=1, unit_refund_minor=65)
            self.assertEqual(register(api, lines=[canonical]), seed)
            self.assertIs(type(seed.data["sale"]["currency"]), str)
            self.assertEqual(seed.data["sale"]["lines"][DEPOSIT]["sku"], "drink")
        with self.coordinator() as api:
            self.assertEqual(view(api), seed)

    def test_string_enum_command_replays_as_plain_text_after_reopen(self):
        with self.coordinator() as api:
            seed = register(api)
            requested = send(api, Text.REQUEST, seed.revision, return_id=Text.RETURN,
                             command_id=Text.COMMAND, actor=Text.CLERK, requested_units=1,
                             grants={"returns.request"}, **{Text.LINE_FIELD: Text.DEPOSIT})
            inspected = send(api, "inspect", requested.revision, actor="inspector",
                             accepted_units=1, restock_units=0)
            approved = send(api, "approve", inspected.revision)
            pending = send(api, "resolve", approved.revision,
                           attempt_id=attempt_id(STORE, SALE, RETURN),
                           outcome=Text.UNKNOWN, provider_reference=Text.REFERENCE)
        with self.coordinator() as api:
            self.assertEqual(send(api, "request", seed.revision, line_id=DEPOSIT,
                                  requested_units=1), pending)
            self.assertEqual(send(api, "resolve", approved.revision,
                                  attempt_id=attempt_id(STORE, SALE, RETURN),
                                  outcome="unknown", provider_reference="pending-ref"), pending)
            self.assertEqual(view(api), pending)

    def test_denied_operations_require_exact_grants_before_storage_access(self):
        request = dict(line_id=DEPOSIT, requested_units=1)
        with self.coordinator() as api:
            seed = register(api)
            requested = send(api, "request", seed.revision, **request)

        # Any storage read or write on the closed adapter would fail instead of denying access.
        with self.assertRaises(CapabilityError):
            register(api, grants={"returns.read"})
        with self.assertRaises(CapabilityError):
            view(api, grants=())
        with self.assertRaises(CapabilityError):
            view(api, grants="returns.read")  # A bare string is not a grant collection.
        for kind, fields in (
            ("request", request),  # Exact replay is still subject to the gate.
            ("inspect", dict(accepted_units=1, restock_units=0)),
            ("approve", {}),
            ("resolve", dict(attempt_id=attempt_id(STORE, SALE, RETURN), outcome="unknown")),
            ("cancel", dict(reason="withdrawn")),
        ):
            with self.subTest(kind=kind), self.assertRaises(CapabilityError):
                send(api, kind, seed.revision, grants={"returns.read", "returns.*"}, **fields)

        with self.coordinator() as reopened:
            self.assertEqual(view(reopened), requested)

    def test_same_sale_and_command_ids_are_scoped_by_store(self):
        other = "store-b"
        with self.coordinator() as api:
            seed_a = register(api)
            self.assertIsNone(view(api, store_id=other))
            with self.assertRaises(ValueError):
                send(api, "request", seed_a.revision, store_id=other,
                     line_id=DEPOSIT, requested_units=1)
            seed_b = register(api, store_id=other, tender_id="tender-2")
            first = send(api, "request", seed_a.revision, line_id=DEPOSIT, requested_units=1)
            second = send(api, "request", seed_b.revision, store_id=other,
                          line_id=MERCH, requested_units=2)

        with self.coordinator() as api:
            self.assertEqual(view(api), first)
            self.assertEqual(view(api, store_id=other), second)
            self.assertEqual(first.data["store_id"], STORE)
            self.assertEqual(second.data["store_id"], other)
            self.assertEqual(second.data["sale"]["tender_id"], "tender-2")
            self.assertEqual(first.data["cases"][RETURN]["line_id"], DEPOSIT)
            self.assertEqual(second.data["cases"][RETURN]["line_id"], MERCH)
            self.assertEqual(first.data["history"], ["cmd-request"])
            self.assertEqual(second.data["history"], ["cmd-request"])
            self.assertEqual(register(api), first)  # An identical seed cannot reset progress.
            self.assertEqual(register(api, store_id=other, tender_id="tender-2"), second)
            with self.assertRaises(Conflict):
                register(api, tender_id="tender-2")
            self.assertEqual(view(api), first)
            self.assertEqual(view(api, store_id=other), second)


if __name__ == "__main__":
    unittest.main()
