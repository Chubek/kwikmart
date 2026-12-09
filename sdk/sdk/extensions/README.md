# Employee and social extensions

Python 3.10+ and standard library only. Run `make check` in this directory.
These services keep state **in memory**. Use fake records and test actor IDs.
Production hosts must authenticate actors and supply their IDs from a trusted
session, enforce role assignment, and provide persistence, audit, retention,
and confidentiality controls. Plugin caller IDs are not credentials.

## Workforce

```python
from datetime import date
from decimal import Decimal
from hr import Workforce

hr = Workforce(schedulers=["scheduler"], reviewers=["lead", "hr-manager"],
               report_officers=["caseworker"])
hr.set_leave_balance("hr-manager", "employee-1", "parental", 10)
leave = hr.request_leave("employee-1", "parental", date(2027, 1, 4), date(2027, 1, 5))
leave = hr.review("hr-manager", leave.id, approved=True)

bonus = hr.propose_pay("lead", "employee-1", kind="bonus",
                       amount=Decimal("125.00"), currency="EUR")
bonus = hr.review("hr-manager", bonus.id, approved=True)

receipt = hr.submit_report("Synthetic report for a workflow test.",
                           reporter="employee-1")
assert receipt in hr.intake_queue("caseworker")
case = hr.claim_report("caseworker", receipt)
```

- **Shifts:** give `assign_shift` aware datetimes. It stores UTC instants and
  rejects reversed and overlapping shifts for the same employee. Back-to-back
  shifts are valid. This is not a labour-rule, payroll, or timeclock engine.
- **Leave:** maternity, paternity and parental balances are configured by the
  store. Requests count inclusive calendar days. Employees request and an
  independent reviewer approves or rejects. No statutory entitlements, medical
  decisions, automatic shift changes, or working-day rules are built in.
- **Pay:** approved raise and bonus proposals are records for handoff, never
  payroll transfers. The affected employee and proposer cannot approve.
  Integrators define pay periods and currency rounding externally.
- **Harassment intake:** reports may be anonymous, or named when an authenticated
  host provides the reporter ID. Submission returns only a receipt. The officer
  queue exposes IDs and lets an assigned human claim/read a case. Known subjects
  and reporters cannot claim their case. Never put report text in logs, demos,
  external integration prompts, or ordinary workforce records. No AI scores,
  discipline, monitoring, anonymous-reporter tracing, or notification sending.

## Social media

```python
from datetime import datetime, timezone
from social import EditorialQueue

social = EditorialQueue(channels=["store-news"], editors=["editor"],
                       reviewers=["manager"])
post = social.draft("editor", "store-news", "Peaches are in. Find them by the entrance.")
social.review("manager", post.id, version=post.version, approved=True)
when = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
social.schedule("editor", post.id, when)
assert social.due("manager", when)[0].content == post.content
```

Content is normalized to plain text before review; markup, executable URI
schemes, and control characters are rejected. Render with a text node (or
`display_html` for HTML text context). Approval is tied to a specific draft
version. Editing or cancellation requires another approval. `due` returns a
read-only snapshot and **does not publish**. Channel names are configuration,
not vendor APIs. No integrations, credentials, background services, or external
messages are supplied.
