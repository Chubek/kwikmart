"""Durable acceptance evidence for the pickup substitution workflow.

The host owns the customer's order, stock, pricing and payment: these tests
observe the substitution evidence and idempotent requests recorded by the SDK.
No test expects ``propose``, ``pick`` or ``charge`` to write an inventory
balance, change a receipt price or authorize a payment.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sdk.substitutions import CapabilityError, Conflict, Coordinator
from sdk.storage.kwikmart_storage import MemoryAdapter, SQLiteAdapter


T0 = datetime(2030, 1, 1, tzinfo=timezone.utc)
STORE_ID = "store-a"
ORDER_ID = "order-1001"
LINE_ID = "line-1"
ORDERED_SKU = "sku-milk"
CANDIDATE_SKU = "sku-soy"
ORDERED_UNITS = 2
REQUESTED_UNITS = 2
PRICE_CENTS = 350

CREATE = {"substitutions.create"}
PROPOSE = {"substitutions.propose"}
APPROVE = {"substitutions.approve"}
PICK = {"substitutions.pick"}
CHARGE = {"substitutions.charge"}
REJECT = {"substitutions.reject"}
UNAVAILABLE = {"substitutions.unavailable"}
READ = {"substitutions.read"}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def open_request(api, **overrides):
    values = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        ordered_sku=ORDERED_SKU, ordered_units=ORDERED_UNITS,
        ordered_evidence={"contains": ["Milk", "milk"], "may_contain": [],
                          "complete": True},
        requested_units=REQUESTED_UNITS, opt_in=True,
        avoidance_codes=["Peanut"],
        allowed_skus=[CANDIDATE_SKU], max_price_cents=None,
        created_at=at(0), grants=CREATE,
    )
    values.update(overrides)
    return api.open(**values)


def propose(api, revision, *, command_id="cmd-propose", actor="picker-1",
            when=None, candidate_sku=CANDIDATE_SKU,
            evidence=None, **overrides):
    values = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        command_id=command_id, actor=actor, at=at(60) if when is None else when,
        expected_revision=revision, candidate_sku=candidate_sku,
        available_units=REQUESTED_UNITS, price_cents=PRICE_CENTS,
        evidence=evidence if evidence is not None else {
            "contains": ["Soy", "soy"], "may_contain": [], "complete": True,
        },
        grants=PROPOSE,
    )
    values.update(overrides)
    return api.propose(**values)


def generic_propose(api, revision, **overrides):
    fields = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        command_id="cmd-propose", actor="picker-1", at=at(60),
        expected_revision=revision, grants=PROPOSE,
        candidate={"sku": CANDIDATE_SKU, "units": REQUESTED_UNITS,
                   "price_cents": PRICE_CENTS, "evidence": {
                       "contains": ["soy"], "may_contain": [], "complete": True,
                   }},
        safety={"proposable": True, "reasons": [], "differences": {
            "added": ["soy"], "removed": ["milk"], "changed": [], "unknown": False,
        }},
    )
    fields.update(overrides)
    return api.command("propose", **fields)


def approve(api, revision, *, command_id="cmd-approve", actor="manager-1",
            when=None, **overrides):
    values = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        command_id=command_id, actor=actor, at=at(90) if when is None else when,
        expected_revision=revision, grants=APPROVE,
    )
    values.update(overrides)
    return api.approve(**values)


def pick(api, revision, *, command_id="cmd-pick", actor="picker-1",
         when=None, picked_units=REQUESTED_UNITS, **overrides):
    values = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        command_id=command_id, actor=actor, at=at(120) if when is None else when,
        expected_revision=revision, picked_units=picked_units, grants=PICK,
    )
    values.update(overrides)
    return api.pick(**values)


def charge(api, revision, *, command_id="cmd-charge", actor="cashier-1",
           when=None, charged_cents=PRICE_CENTS * REQUESTED_UNITS,
           reference="txn-1", **overrides):
    values = dict(
        store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
        command_id=command_id, actor=actor, at=at(150) if when is None else when,
        expected_revision=revision, charged_cents=charged_cents,
        reference=reference, grants=CHARGE,
    )
    values.update(overrides)
    return api.charge(**values)


def view(api, *, store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID):
    return api.get(store_id=store_id, order_id=order_id, line_id=line_id,
                   grants=READ)


class OperatorWorkflowTest(unittest.TestCase):
    """One observable SQLite-backed workflow: open, propose, replay, charge, restart."""

    def test_open_propose_replay_approve_pick_charge_and_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "substitutions.sqlite")
            adapter = SQLiteAdapter(path)
            try:
                api = Coordinator(adapter)

                # 1. Register the customer's immutable opt-in request.
                created = open_request(api)
                self.assertEqual(created.status, "draft")
                self.assertEqual(created.data["ordered"]["evidence"], {
                    "contains": ["milk"], "may_contain": [], "complete": True,
                })
                self.assertEqual(created.data["request"]["avoidance_codes"],
                                 ["peanut"])
                self.assertEqual(created.data["request"]["allowed_skus"],
                                 [CANDIDATE_SKU])
                self.assertEqual(created.data["request"]["requested_units"],
                                 REQUESTED_UNITS)
                self.assertIsNone(created.data["candidate"])
                self.assertIsNone(created.data["safety"])
                self.assertEqual(created.data["history"], [])
                self.assertEqual(created.data["commands"], {})

                # 2. Propose a safe candidate with complete, non-conflicting evidence.
                proposed = propose(api, created.revision)
                self.assertEqual(proposed.status, "proposed")
                self.assertEqual(proposed.data["candidate"]["sku"], CANDIDATE_SKU)
                self.assertEqual(proposed.data["candidate"]["units"],
                                 REQUESTED_UNITS)
                self.assertEqual(proposed.data["candidate"]["price_cents"],
                                 PRICE_CENTS)
                self.assertEqual(proposed.data["candidate"]["evidence"], {
                    "contains": ["soy"], "may_contain": [], "complete": True,
                })
                self.assertTrue(proposed.data["safety"]["proposable"])
                self.assertEqual(proposed.data["safety"]["reasons"], [])
                self.assertEqual(proposed.data["safety"]["differences"]["added"],
                                 ["soy"])
                self.assertEqual(proposed.data["safety"]["differences"]["removed"],
                                 ["milk"])
                self.assertFalse(proposed.data["safety"]["differences"]["unknown"])
                self.assertEqual(len(proposed.data["history"]), 1)
                self.assertEqual(set(proposed.data["commands"]), {"cmd-propose"})

                # 3. Replaying the identical command is a no-op.
                replayed = propose(api, proposed.revision)
                self.assertEqual(replayed.revision, proposed.revision)
                self.assertEqual(replayed.data, proposed.data)
                self.assertEqual(len(replayed.data["history"]), 1)
                self.assertEqual(set(replayed.data["commands"]), {"cmd-propose"})

                # Reusing the command ID with different content is a conflict.
                with self.assertRaises(Conflict):
                    propose(api, proposed.revision, actor="picker-2")
                unchanged = view(api)
                self.assertEqual(unchanged.revision, proposed.revision)
                self.assertEqual(unchanged.data, proposed.data)

                # 4. Approve, pick exactly the proposed units, and charge the
                # exact candidate price times units; nothing else is debited.
                approved = approve(api, proposed.revision)
                self.assertEqual(approved.status, "approved")
                self.assertEqual(approved.data["approval"]["command_id"],
                                 "cmd-approve")
                self.assertEqual(len(approved.data["history"]), 2)

                picked = pick(api, approved.revision)
                self.assertEqual(picked.status, "picked")
                self.assertEqual(picked.data["pick"]["picked_units"],
                                 REQUESTED_UNITS)
                self.assertEqual(picked.data["pick"]["command_id"], "cmd-pick")
                self.assertEqual(len(picked.data["history"]), 3)

                charged = charge(api, picked.revision)
                self.assertEqual(charged.status, "charged")
                self.assertEqual(charged.data["charge"]["charged_cents"],
                                 PRICE_CENTS * REQUESTED_UNITS)
                self.assertEqual(charged.data["charge"]["reference"], "txn-1")
                self.assertEqual(charged.data["charge"]["command_id"], "cmd-charge")
                self.assertEqual(len(charged.data["history"]), 4)
                self.assertEqual(set(charged.data["commands"]),
                                 {"cmd-propose", "cmd-approve", "cmd-pick",
                                  "cmd-charge"})
                observed = view(api)
                self.assertEqual(observed.revision, charged.revision)
                self.assertEqual(observed.status, "charged")
            finally:
                adapter.close()

            # 7. Close the adapter; a new Coordinator on the same path sees everything.
            adapter = SQLiteAdapter(path)
            try:
                reopened = Coordinator(adapter)
                loaded = view(reopened)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded.revision, observed.revision)
                self.assertEqual(loaded.status, "charged")
                self.assertEqual(loaded.data["candidate"]["sku"], CANDIDATE_SKU)
                self.assertEqual(loaded.data["candidate"]["units"],
                                 REQUESTED_UNITS)
                self.assertTrue(loaded.data["safety"]["proposable"])
                self.assertEqual(loaded.data["charge"]["charged_cents"],
                                 PRICE_CENTS * REQUESTED_UNITS)
                self.assertEqual(loaded.data["charge"]["reference"], "txn-1")
                self.assertEqual(loaded.data["pick"]["picked_units"],
                                 REQUESTED_UNITS)
                self.assertEqual(loaded.data["approval"]["command_id"],
                                 "cmd-approve")
                self.assertEqual(len(loaded.data["history"]), 4)
                self.assertEqual(set(loaded.data["commands"]),
                                 {"cmd-propose", "cmd-approve", "cmd-pick",
                                  "cmd-charge"})
            finally:
                adapter.close()


class SubstitutionNegativeTest(unittest.TestCase):
    def setUp(self):
        self.api = Coordinator(MemoryAdapter())
        self.created = open_request(self.api)

    def test_denied_proposals_do_not_read_storage(self):
        for entry in (propose, generic_propose):
            with self.subTest(entry=entry.__name__):
                with patch.object(self.api._substitutions, "get",
                                  wraps=self.api._substitutions.get) as read:
                    with self.assertRaises(CapabilityError):
                        entry(self.api, self.created.revision, grants=READ)
                    read.assert_not_called()

    def test_identical_command_replay_after_later_transition_is_noop(self):
        proposed = propose(self.api, self.created.revision)
        later = approve(self.api, proposed.revision)

        replayed = propose(self.api, proposed.revision)

        self.assertEqual(replayed, later)
        self.assertEqual(replayed.revision, later.revision)
        self.assertEqual(len(replayed.data["history"]), 2)
        with self.assertRaises(Conflict):
            propose(self.api, later.revision, actor="picker-2")
        self.assertEqual(view(self.api), later)

    def test_generic_propose_rejects_forged_verdict_with_bad_candidate_evidence(self):
        candidate = {"sku": CANDIDATE_SKU, "units": REQUESTED_UNITS,
                     "price_cents": PRICE_CENTS}
        cases = {
            "absent": {},
            "missing_complete": {"evidence": {"contains": [], "may_contain": []}},
            "missing_declarations": {"evidence": {"complete": True}},
            "incomplete": {"evidence": {
                "contains": ["soy"], "may_contain": [], "complete": False,
            }},
            "contains_avoided": {"evidence": {
                "contains": ["PEANUT"], "may_contain": [], "complete": True,
            }},
            "may_contain_avoided": {"evidence": {
                "contains": ["soy"], "may_contain": ["Peanut"], "complete": True,
            }},
            "overlapping_declarations": {"evidence": {
                "contains": ["soy"], "may_contain": ["SOY"], "complete": True,
            }},
            "malformed_declaration": {"evidence": {
                "contains": "peanut", "may_contain": [], "complete": True,
            }},
        }
        for case, fields in cases.items():
            with self.subTest(case=case):
                api = Coordinator(MemoryAdapter())
                created = open_request(api)
                with self.assertRaises(ValueError):
                    generic_propose(api, created.revision,
                                    candidate={**candidate, **fields})
                self.assertEqual(view(api), created)

    def test_generic_propose_rejects_incomplete_ordered_evidence(self):
        api = Coordinator(MemoryAdapter())
        created = open_request(api, ordered_evidence={
            "contains": ["milk"], "may_contain": [], "complete": False,
        })
        with self.assertRaises(ValueError):
            generic_propose(api, created.revision)
        self.assertEqual(view(api), created)

    def test_generic_propose_rejects_forged_differences(self):
        with self.assertRaises(ValueError):
            generic_propose(self.api, self.created.revision, safety={
                "proposable": True, "reasons": [], "differences": {
                    "added": [], "removed": [], "changed": [], "unknown": False,
                },
            })
        self.assertEqual(view(self.api), self.created)

    def test_generic_propose_and_convenience_replay_share_one_command(self):
        proposed = generic_propose(self.api, self.created.revision)
        self.assertEqual(proposed.status, "proposed")
        self.assertEqual(proposed.data["safety"]["differences"]["added"], ["soy"])
        self.assertEqual(proposed.data["commands"]["cmd-propose"]["safety"],
                         proposed.data["safety"])
        later = approve(self.api, proposed.revision)
        self.assertEqual(generic_propose(self.api, later.revision), later)
        self.assertEqual(propose(self.api, later.revision, grants=iter(PROPOSE)), later)
        with self.assertRaises(Conflict):
            generic_propose(self.api, later.revision, actor="picker-2")
        self.assertEqual(view(self.api), later)

    def test_denied_capabilities_and_stale_revision(self):
        with self.assertRaises(CapabilityError):
            open_request(self.api, grants=set())
        with self.assertRaises(CapabilityError):
            propose(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            approve(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            pick(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            charge(self.api, self.created.revision, grants=set())
        with self.assertRaises(CapabilityError):
            self.api.reject(store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
                            command_id="cmd-reject", actor="manager-1", at=at(75),
                            expected_revision=self.created.revision,
                            reason="customer declined", grants=set())
        with self.assertRaises(CapabilityError):
            self.api.unavailable(store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
                                 command_id="cmd-unavailable", actor="manager-1",
                                 at=at(75), expected_revision=self.created.revision,
                                 reason="no substitute", grants=set())
        with self.assertRaises(Conflict):
            propose(self.api, self.created.revision + 1)
        with self.assertRaises(Conflict):
            approve(self.api, self.created.revision + 1)

        unchanged = view(self.api)
        self.assertEqual(unchanged.revision, self.created.revision)
        self.assertEqual(unchanged.status, "draft")
        self.assertEqual(unchanged.data["history"], [])
        self.assertEqual(unchanged.data["commands"], {})

    def test_conflicting_avoidance_candidate_is_rejected(self):
        with self.assertRaises(ValueError):
            propose(self.api, self.created.revision,
                    evidence={"contains": ["peanut"], "may_contain": [],
                              "complete": True})
        unchanged = view(self.api)
        self.assertEqual(unchanged.revision, self.created.revision)
        self.assertEqual(unchanged.status, "draft")
        self.assertEqual(unchanged.data["candidate"], None)
        self.assertEqual(unchanged.data["safety"], None)
        self.assertEqual(unchanged.data["history"], [])

    def test_non_allowed_sku_is_rejected(self):
        with self.assertRaises(ValueError):
            propose(self.api, self.created.revision, candidate_sku="sku-other")
        unchanged = view(self.api)
        self.assertEqual(unchanged.revision, self.created.revision)
        self.assertEqual(unchanged.status, "draft")
        self.assertEqual(unchanged.data["candidate"], None)
        self.assertEqual(unchanged.data["history"], [])

    def test_reject_from_proposed_records_reason_and_is_terminal(self):
        proposed = propose(self.api, self.created.revision)
        rejected = self.api.reject(
            store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
            command_id="cmd-reject", actor="manager-1", at=at(75),
            expected_revision=proposed.revision, reason="customer declined",
            grants=REJECT,
        )
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(rejected.data["rejection"]["reason"], "customer declined")
        self.assertEqual(rejected.data["rejection"]["command_id"], "cmd-reject")
        self.assertEqual(len(rejected.data["history"]), 2)
        self.assertEqual(set(rejected.data["commands"]),
                         {"cmd-propose", "cmd-reject"})
        self.assertEqual(list(self.api.pending(store_id=STORE_ID, grants=READ)), [])

    def test_unavailable_from_draft_records_reason_and_is_terminal(self):
        unavailable = self.api.unavailable(
            store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
            command_id="cmd-unavailable", actor="manager-1", at=at(75),
            expected_revision=self.created.revision, reason="no substitute in stock",
            grants=UNAVAILABLE,
        )
        self.assertEqual(unavailable.status, "unavailable")
        self.assertEqual(unavailable.data["unavailable"]["reason"],
                         "no substitute in stock")
        self.assertEqual(unavailable.data["unavailable"]["command_id"],
                         "cmd-unavailable")
        self.assertEqual(len(unavailable.data["history"]), 1)
        self.assertEqual(list(self.api.pending(store_id=STORE_ID, grants=READ)), [])

    def test_get_and_pending_require_read(self):
        with self.assertRaises(CapabilityError):
            self.api.get(store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
                         grants=set())
        with self.assertRaises(CapabilityError):
            self.api.pending(store_id=STORE_ID, grants=set())
        with self.assertRaises(CapabilityError):
            self.api.get(store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID)
        with self.assertRaises(CapabilityError):
            list(self.api.pending(store_id=STORE_ID))
        self.assertEqual(view(self.api).status, "draft")
        self.assertEqual([row.data["line_id"] for row in
                          self.api.pending(store_id=STORE_ID, grants=READ)],
                         [LINE_ID])

    def test_pending_omits_terminal_and_includes_still_draft(self):
        # A second still-open line for the same order.
        draft = open_request(self.api, line_id="line-2")
        self.assertEqual(draft.status, "draft")

        # Make the first line terminal; pending must keep the draft only.
        self.api.unavailable(store_id=STORE_ID, order_id=ORDER_ID, line_id=LINE_ID,
                             command_id="cmd-unavailable", actor="manager-1",
                             at=at(75), expected_revision=self.created.revision,
                             reason="no substitute in stock", grants=UNAVAILABLE)
        pending = list(self.api.pending(store_id=STORE_ID, grants=READ))
        self.assertEqual([row.data["line_id"] for row in pending], ["line-2"])
        self.assertEqual([row.status for row in pending], ["draft"])
        terminal = view(self.api)
        self.assertEqual(terminal.status, "unavailable")
        self.assertIsNone(self.api.get(store_id=STORE_ID, order_id=ORDER_ID,
                                       line_id="line-9", grants=READ))
        self.assertEqual(list(self.api.pending(store_id="store-b", grants=READ)),
                         [])


if __name__ == "__main__":
    unittest.main()
