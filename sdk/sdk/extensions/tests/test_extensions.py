from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import unittest

from hr import Workforce
from social import EditorialQueue, display_html, sanitize


NOW = datetime(2026, 12, 9, 9, 30, tzinfo=timezone.utc)


class WorkforceTest(unittest.TestCase):
    def setUp(self):
        self.hr = Workforce(schedulers=["planner"], reviewers=["lead", "manager"],
                            report_officers=["caseworker", "subject"])

    def test_shift_order_overlap_and_authorization(self):
        with self.assertRaises(PermissionError):
            self.hr.assign_shift("alice", "alice", NOW, NOW + timedelta(hours=4))
        with self.assertRaises(ValueError):
            self.hr.assign_shift("planner", "alice", NOW.replace(tzinfo=None), NOW)
        shift = self.hr.assign_shift("planner", "alice", NOW, NOW + timedelta(hours=4))
        with self.assertRaisesRegex(ValueError, "overlap"):
            self.hr.assign_shift("planner", "alice", NOW + timedelta(hours=1),
                                 NOW + timedelta(hours=2))
        next_shift = self.hr.assign_shift("planner", "alice", shift.end,
                                          shift.end + timedelta(hours=1))
        self.assertEqual(self.hr.shifts("alice", "alice"), (shift, next_shift))
        with self.assertRaises(PermissionError):
            self.hr.shifts("stranger", "alice")

    def test_parental_leave_balance_and_overlap(self):
        self.hr.set_leave_balance("lead", "alice", "paternity", 3)
        first = self.hr.request_leave("alice", "paternity", date(2026, 12, 15), date(2026, 12, 16))
        self.assertEqual(first.value, 2)
        self.assertEqual(self.hr.decisions("lead", pending_only=True), (first,))
        self.assertEqual(self.hr.decisions("another_employee"), ())
        self.assertEqual(self.hr.review("lead", first.id, approved=True).state, "approved")
        overlap = self.hr.request_leave("alice", "paternity", date(2026, 12, 16),
                                        date(2026, 12, 16))
        with self.assertRaisesRegex(ValueError, "overlap"):
            self.hr.review("lead", overlap.id, approved=True)
        excess = self.hr.request_leave("alice", "paternity", date(2026, 12, 17), date(2026, 12, 18))
        with self.assertRaisesRegex(ValueError, "balance"):
            self.hr.review("lead", excess.id, approved=True)
        self.assertEqual(self.hr.review("manager", excess.id, approved=False).state, "rejected")

    def test_pay_requires_independent_review(self):
        proposal = self.hr.propose_pay("lead", "alice", kind="bonus",
                                      amount=Decimal("125.00"), currency="EUR")
        with self.assertRaises(PermissionError):
            self.hr.review("lead", proposal.id, approved=True)
        result = self.hr.review("manager", proposal.id, approved=True)
        self.assertEqual((result.state, result.value), ("approved", Decimal("125.00")))
        with self.assertRaises(ValueError):
            self.hr.review("manager", proposal.id, approved=True)
        with self.assertRaises(ValueError):
            self.hr.propose_pay("lead", "alice", kind="raise", amount=Decimal("Infinity"),
                                currency="EUR")

    def test_confidential_report_routing(self):
        receipt = self.hr.submit_report("Keep these details confidential.", subject="subject")
        self.assertEqual(self.hr.intake_queue("caseworker"), (receipt,))
        self.assertEqual(self.hr.intake_queue("subject"), ())
        with self.assertRaises(PermissionError):
            self.hr.claim_report("subject", receipt)
        with self.assertRaises(PermissionError):
            self.hr.claim_report("manager", receipt)
        report = self.hr.claim_report("caseworker", receipt)
        self.assertEqual((report.assignee, report.reporter, report.queue),
                         ("caseworker", None, "hr_confidential"))
        self.assertNotIn("Keep these details confidential.", repr(report))
        self.assertEqual(report.narrative, "Keep these details confidential.")


class SocialTest(unittest.TestCase):
    def setUp(self):
        self.queue = EditorialQueue(channels=["signboard"], editors=["alice"],
                                    reviewers=["alice", "manager"])

    def test_requires_fresh_independent_approval_and_schedule(self):
        post = self.queue.draft("alice", "signboard", "  Apples & pears!  ")
        self.assertEqual(post.content, "Apples & pears!")
        self.assertEqual(self.queue.drafts("manager"), (post,))
        self.assertEqual(display_html(post.content), "Apples &amp; pears!")
        later = NOW + timedelta(hours=2)
        with self.assertRaises(PermissionError):
            self.queue.review("alice", post.id, version=post.version, approved=True)
        with self.assertRaises(ValueError):
            self.queue.schedule("alice", post.id, later)
        revised = self.queue.edit("alice", post.id, "Fresh pears!")
        with self.assertRaises(ValueError):
            self.queue.review("manager", post.id, version=post.version, approved=True)
        self.queue.review("manager", post.id, version=revised.version, approved=True)
        queued = self.queue.schedule("alice", post.id, later)
        self.assertEqual((queued.state, queued.content), ("queued", "Fresh pears!"))
        self.assertEqual(self.queue.due("manager", NOW), ())
        self.assertEqual(self.queue.due("manager", later), (queued,))
        with self.assertRaises(PermissionError):
            self.queue.due("stranger", later)
        with self.assertRaises(ValueError):
            self.queue.edit("alice", post.id, "This edit cannot bypass approval.")
        cancelled = self.queue.cancel("manager", post.id)
        self.assertEqual(cancelled.state, "draft")
        self.assertEqual(self.queue.due("manager", later), ())

    def test_plain_text_validation(self):
        for text in ("<script>Hi</script>", "&lt;b&gt;", "javascript:alert(1)", "a\u202eb",
                     "a\x00b", " ", "x" * 2001):
            with self.subTest(text=text[:25]), self.assertRaises(ValueError):
                sanitize(text)
        self.assertEqual(sanitize("Cafe\u0301\r\nmidday"), "Café\nmidday")
        with self.assertRaises(ValueError):
            self.queue.draft("alice", "unknown", "Opening tomorrow")
