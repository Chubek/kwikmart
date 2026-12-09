FIELD GUIDE AND PRACTICE BOOK

KwikMart

Store Operations Workbook

Follow stock from the loading dock to the shelf and checkout. Learn
which records KwikMart keeps, which decisions it supports, and what the
reference implementation can demonstrate today.

For store leads, operators, and developers working through the same
example. Use the exercises to practice decisions before connecting real
payment services, devices, or customer data.

How to use this workbook

Read pages 2–6 for the store flow. Work the short exercises as you go,
then use the pilot worksheet and answer key to compare results. The
developer walkthrough is optional.

  -----------------------------------------------------------------------
  Section                                                       Page
  ------------------------------------------------------------- ---------
  How the system fits together                                  2

  Receiving, stocking, checkout and exceptions                  3–6

  Storage, security, workforce and decision support             7–10

  Developer walkthrough and pilot exercise                      11–12

  Answer key and glossary                                       13–14
  -----------------------------------------------------------------------

Scope

KwikMart is an extensible supermarket logistics project. The code used
here is an offline reference, and all sample transactions are synthetic.
Exercises labeled “practice” are constructed examples, not additional
outputs from the demo.

Reference: Repository overview and offline demo (reference revision
70748582).

ORIENTATION / 02

How KwikMart fits together

The application coordinates work. SDKs apply store rules and provide
adapter contracts. Kernels answer narrow questions from explicit inputs.

  ------------------------------------------------------------------------
  Layer          What it owns                  Example
  -------------- ----------------------------- ---------------------------
  Store workflow Chooses what action to        Tilly selects a receiving
                 request and shows the result. or checkout calculation.

  SDK            Applies business rules and    The inventory ledger
                 separates drafts from         rejects a duplicate stock
                 committed actions.            post.

  Kernel         Calculates or validates a     Convert accepted cases into
                 value. It does not write      units.
                 state or operate devices.     

  Adapter        Connects the application to a A payment adapter reports
                 storage system, device or     tender status; the
                 provider under a defined      reference uses a
                 contract.                     simulation.
  ------------------------------------------------------------------------

The rule to carry through the book

A recommendation is not a transaction. A refill calculation does not
move stock. A claim draft does not contact a supplier. A tender result
and an inventory post are different events with different failure modes.

The running example

The integrated offline demo expects 12 cases and accepts 10, with six
items per case. It posts 60 units, simulates a two-unit sale, and ends
with 58 units and a 258-cent total. Repeated reads and writes in this
fixture do not count twice.

Reference: Application boundaries

Exercise 1. A refill kernel returns 12. Who should recheck stock, and
what record tells the next shift whether the move really happened?

STORE OPERATIONS / 03

Receiving and supplier claims

At the dock, keep ordered, accepted, and rejected quantities separate. A
missing case never entered the delivery; a rejected case arrived but was
not accepted.

Work the base delivery

  ------------------------------------------------------------------------
  Measure           Case quantity    Effect
  ----------------- ---------------- -------------------------------------
  Expected          12 cases         The order sets the comparison point.

  Accepted          10 cases         At six units per case, post 60 units.

  Rejected          0 cases          No arrived cases were rejected in
                                     this example.

  Short             2 cases          Record the discrepancy and prepare a
                                     claim draft.
  ------------------------------------------------------------------------

Record the SKU, unit of measure, delivery reference, and lot when
applicable. Retrying an accepted delivery should reuse the same receipt
operation ID. A changed receipt under the same ID needs review rather
than silently replacing the first posting.

Shortage and claim are not the same

The reference estimate charges for missing and rejected ordered cases.
With no overage, shortage equals expected minus accepted minus rejected.
The claim estimate counts expected minus accepted, floored at zero,
multiplied by cost per case. Approval and settlement happen separately.

Reference: Receiving formulas and kernel return codes

Exercise 2. Practice: 12 cases ordered, 9 accepted, 1 rejected, 6 units
per case, and 1,800 cents per case. Find the accepted units, missing
cases and draft claim in cents.

STORE OPERATIONS / 04

Stocking and Smart Re-Order

Goods for resale (GFR) belong in the saleable inventory. Goods not for
resale (GNFR), such as cleaning supplies or staff-room consumables, are
tracked separately and do not enter the sale workflow.

Smart Categorization. Suggests a category from item attributes. Treat
suggestions as proposed catalog changes for staff to review.

Shelf refill. A planogram specifies shelf layout and targets. Refill
proposes a movement from backroom to shelf, limited by available
backroom stock and the shelf target. It changes locations, not the total
store quantity.

Worked reorder snapshot

  -----------------------------------------------------------------------
  Input or step            Value
  ------------------------ ----------------------------------------------
  Stock position           5 shelf + 1 backroom + 2 on order = 8 units

  Order trigger            5 units/day × 2 lead days + 0 safety = 10
                           units

  Order-up-to target       10 + 5 units/day × 2 review days = 20 units

  Recommendation           8 is at or below 10; order 20 − 8 = 12 units
                           (two packs of six).
  -----------------------------------------------------------------------

If the position is above the trigger, do not place a recommendation
simply because the target is higher. The recommendation is in units,
rounded up to whole packs. A buyer still reviews and places any order.

Reference: Stocking and Smart Re-Order rules

Exercise 3. With 4 shelf, 2 backroom, 0 on order, 5 units/day, 2 lead
days, 2 review days, 1 safety unit and packs of 6, how many units should
the system recommend? Show the trigger and target.

STORE OPERATIONS / 05

Checkout, RFID and fulfillment

Radio-frequency identification (RFID) provides tag reads, not a proof of
payment. Treat an unreadable, unmatched, or conflicting read as an
exception for staff to resolve.

  -----------------------------------------------------------------------
  Step            Record or decision
  --------------- -------------------------------------------------------
  Scan            Resolve a tag to a SKU. Repeated reads of the same tag
                  do not add another unit in the reference cart.

  Price           Total priced lines in integer cents. Two units at 129
                  cents produce 258 cents.

  Tender          Record the payment attempt or reference. The offline
                  demo simulates success and does not capture funds.

  Post stock      Commit a sale event to the ledger. A retry of that
                  event must not subtract two more units.

  Fulfill         Receipt printing, bag printing, and dispensing are
                  separate jobs. Recovery should not charge the customer
                  twice.
  -----------------------------------------------------------------------

The bag helper rounds up a packed-unit estimate by a chosen
units-per-bag capacity. It does not know whether items physically fit.
An eco-bag option can add a fee; show the fee before accepting payment.

Reference: Point-of-sale reference SDK and production limits

Exercise 4. Practice: two units at 129 cents, a 30-cent discount, and a
25-cent total bag fee. Ignore tax. What is due? If five packed units fit
three per bag, how many bags does the estimate request?

Exercise 5. Payment is confirmed but the printer times out. What do you
verify before retrying? Which action should never run again just because
the print failed?

STORE OPERATIONS / 06

Exceptions after receiving

Use the supply SDK examples to reason about changes in state. Match each
event to the affected item, lot, location, and quantity before deciding
what can still be sold or moved.

  -----------------------------------------------------------------------
  Workflow              What an operator needs to record
  --------------------- -------------------------------------------------
  Recall and cold-chain Which lot and location are affected; time and
  hold                  reason; who reviewed the release or removal.

  Fresh production and  Inputs consumed, saleable output and waste.
  yield                 Record actual yield rather than silently applying
                        the recipe target.

  Markdown and donation Which lots qualify and when. A suggested discount
                        or donation stays a draft until approved.

  Transfers and pickup  Source, destination, stock reservation, and
                        handoff. Keep an in-transit transfer distinct
                        from a customer reservation.

  Returns and deposits  Container type, quantity and eligible original
                        deposit. Keep the approved refund separate from
                        the proposed one.

  Shrink and            Record count differences with a reviewable
  substitutions         reason. Check approved allergen constraints
                        before offering a substitute.
  -----------------------------------------------------------------------

A hold changes availability

A hold can block future sale without proving that the stock has left the
store. A later disposal or transfer is a separate movement; retain the
reason and the reviewer’s decision.

Reference: Supply SDK workflow inventory

Exercise 6. A lot with eight units is put on hold. Three of those units
were reserved for pickup but have not been handed over. What should
happen to the reservation, and what should not be inferred about the
physical count?

PLATFORM / 07

Storage adapters

The Cloud Storage API is an adapter boundary. The word “cloud” does not
require the public internet: an adapter can target the same machine, a
service on the store network, or a hosted vendor.

  -----------------------------------------------------------------------
  Model           Example use             Question for the adapter
  --------------- ----------------------- -------------------------------
  SQL rows        Ledger entries or       Can related changes commit
                  structured records.     together?

  NoSQL documents A record with nested    How do conditional updates and
                  provider or product     schema changes work?
                  fields.                 

  Key/value       A revisioned setting or What compare-and-set behavior
                  simple lookup.          does the provider offer?
  -----------------------------------------------------------------------

Before switching providers

Map record IDs, revisions and errors into the application contract.
Preserve the operation key across retries and use the provider’s
conditional write or transaction support where appropriate. If the
network fails after a write, read back its status before issuing a new
operation.

The reference kit provides SQLite and in-memory adapters and fixtures
for LAN and SaaS transports. KwikMart::AWS and KwikMart::Azure describe
intended extension points, not included live integrations.

Reference: Storage Adapter API and scope

Exercise 7. Two tills read revision 14. Till A writes and creates
revision 15. What should an adapter do when Till B tries to write using
revision 14? What should Till B do next?

PLATFORM / 08

Security and remote maintenance

Keep store security and system recovery separate. A camera integration
observes the store. A maintenance service diagnoses the software and
host. They should not share access just because both are called
security.

Modular Security SDK

A CCTV adapter can feed a local tape spool and pass relevant events to a
review queue. An automated detector can flag footage for a person to
review; its output does not identify a person as a shoplifter or
authorize action. Set retention and permissions before enabling any
camera integration.

Recovery Console and Maintenance SDK

The reference SSH client exchanges typed diagnostic and repair-plan
requests. It does not apply repairs. For a live deployment, keep
diagnostics independent of the store app, verify the host identity, use
role-limited access and record what the operator approves. If the host
or network is down, an SSH service on that host will also be
unavailable.

  -----------------------------------------------------------------------
  When something fails    First record to check
  ----------------------- -----------------------------------------------
  Register freezes        Application health, last successful event and
                          outstanding checkout IDs.

  Network fails           Which terminals can still reach local services,
                          and which actions are queued.

  Camera alert appears    Clip reference, timestamp, and authorized human
                          review status.
  -----------------------------------------------------------------------

Reference: Security and maintenance reference boundaries

Exercise 8. A kiosk can reach the maintenance endpoint, but the KwikMart
app is frozen. Name one allowed first action and one action that should
require separate approval.

PLATFORM / 09

Workforce and social extensions

Use plugins to model local review workflows without giving them access
to unrelated store records. Distinguish submitting a request from
approving it, and approving it from executing it.

  -----------------------------------------------------------------------
  Extension        Reference workflow         Boundary
  ---------------- -------------------------- ---------------------------
  Scheduling and   Draft a shift change or    An authorized person checks
  leave            parental leave request.    staffing and applicable
                                              policy.

  Compensation     Propose a raise or bonus   Approval precedes any
                   under configured rules.    payroll change; no live
                                              payroll is included.

  Confidential HR  Receive and route a report Do not expose sensitive
  intake           to designated reviewers.   records to general staff or
                                              store analytics.

  Social media     Draft a promotion and      The reference queue is not
                   queue it after review.     an active publisher.
  -----------------------------------------------------------------------

Design the permissions around the decision

A plugin that checks staffing coverage needs a shift roster. It does not
need confidential HR reports. A post composer can prepare a public
announcement without access to employee files or credentials for every
store.

Reference: Workforce and social workflow examples

Exercise 9. A manager wants Friday’s offer posted automatically. Specify
who may draft, who may approve, and what must be recorded before an
external publishing adapter sends it.

PLATFORM / 10

Decision support and the GUI

Choose the simplest decision tool that can answer the question. Keep
operational approval with the role responsible for the outcome.

  -----------------------------------------------------------------------
  Tool            Reason to use it            Current scope
  --------------- --------------------------- ---------------------------
  Expert rules    Explain exactly why a       Offline reference rules.
                  condition flagged a stock   
                  exception.                  

  Offline RNN     Explore whether recent      Illustrative, untrained
                  sequences can forecast      example; not a validated
                  demand.                     forecast.

  LLM / OpenAIpp  Ask natural-language        OpenAI-compatible fixtures
                  questions of an authorized  and an optional adapter
                  inventory snapshot or       seam; no live model
                  prepare a draft.            required by the demo.

  Jev routing     Route a note into a small   Mock routing, not
                  set of typed outcomes.      autonomous execution.

  WASM widget     Run a portable calculation  Read-only shelf refill
                  in a host UI.               example, not a complete
                                              multi-platform GUI.
  -----------------------------------------------------------------------

A suggestion needs an exit path

Show what data the suggestion used and who can approve it. Preserve an
option to reject or escalate. Use a deterministic calculation for ledger
and money changes; do not treat generated text as evidence that a write
occurred.

Reference: Decision support and WASM examples

Exercise 10. An assistant proposes ordering 24 units while the reorder
rule recommends 12. What should a buyer compare, and which output, if
any, can submit the order on its own?

DEVELOPER WALKTHROUGH / 11

Run the offline reference

Use a Linux checkout and the documented toolchain: CMake 3.21+, Make,
C11 and C++17 compilers, and Python 3.10+ with SQLite. Once the source
and tools are present, the default build needs no libstone checkout,
credentials, or network.

  cmake --preset dev

  cmake --build --preset dev --parallel

  ctest --preset dev

  cmake --build --preset dev --target kwikmart-demo

Read the result

  received=60 sold=2 stock=58 total_cents=258

This fixture connects a Python receiving draft, a C++ inventory ledger,
and C point-of-sale logic. Expect the same outcome after repeated RFID
and ledger events. It uses simulated tender.

What the optional Tilly fixture proves

The Tilly preview imports pure C11 kernels through Cephyr. Its outputs
60, 12 and 258 come from independent snapshots: accepted units,
recommended order units and checkout cents. It does not link those calls
into a stock transaction. Follow the repository setup instructions if
you have trusted Tilly and Cephyr builds; native kernels are loaded
in-process.

Reference: Build commands and optional Tilly setup

Reference: Tilly entry point and three fixture inputs

Where to make changes

  -----------------------------------------------------------------------
  If you need to change…                Start in…
  ------------------------------------- ---------------------------------
  Workflow and visible inputs/outputs   app/ and the Marble manifest

  Pure integer calculation              kernels/ and its C/Tilly tests

  Ledger, cart rules, adapter behavior  sdk/ and application integration
                                        tests
  -----------------------------------------------------------------------

CAPSTONE / 12

Run a single-store pilot on paper

Use synthetic inputs first. Write down what you expect before you run
the fixture or connect a device. Your goal is to reconcile every
committed change, even after a retry.

  -----------------------------------------------------------------------
  Practice input         Value
  ---------------------- ------------------------------------------------
  Opening stock          3 units of SKU P-104, all saleable

  Delivery D-18          6 cases ordered, 5 accepted, 0 rejected, 4 units
                         per case

  Sale S-77              2 different RFID tags, each resolving to one
                         P-104 unit, at 185 cents each

  Deliberate retries     Replay the same receipt; scan one tag a second
                         time; replay the same sale posting

  Fault to inject        Tender succeeds, then receipt printing times
                         out; ignore tax and fees
  -----------------------------------------------------------------------

Exercise 11. Compute accepted units, the delivery shortage in cases,
final stock and the charged amount. Write the result after retries, not
before.

Exercise 12. Name the owner of the receiving adjustment and the owner of
the checkout retry. List the minimum evidence that shows stock, tender
and print outcomes can be reconciled.

Pilot gate

Before using live data or hardware, require persistent operation IDs, a
tested replay path, a named reviewer for exceptions, and a
reconciliation record for partial failure. Choose one approved payment
provider and one device; expand only after the controlled pilot passes.

Reference: From fixtures to live operations

ANSWER KEY / 13

Store operations answers

Your wording may differ. The important distinction is what was observed,
what was proposed, and what actually committed.

1. Refill. The application or inventory SDK rechecks shelf and backroom
quantities under the store’s policy. A committed transfer event with
SKU, source, destination, quantity and operation ID tells the next shift
what moved.

2. Receiving. 9 × 6 = 54 accepted units. 12 − 9 − 1 = 2 cases never
arrived. The claim estimate includes three unaccepted ordered cases, so
3 × 1,800 = 5,400 cents. No claim has been submitted.

3. Re-order. Stock position is 6. Trigger = 5 × 2 + 1 = 11. Target =
11 + 5 × 2 = 21. The gap is 15 units; round up to three six-unit packs,
or 18 units.

4. Checkout. 258 − 30 + 25 = 253 cents due. Round 5 ÷ 3 up to two bags;
confirm physical fit at the till.

5. Printing failure. Verify the existing tender reference and receipt
job state; retry or reconcile the print job under its original operation
ID. Do not retry the charge or subtract stock again.

6. Held lot. Stop fulfillment from that lot and review the reservation.
Re-source from eligible stock or communicate the exception. The eight
held units have not disappeared from the physical store just because
they are unavailable.

Keep these pairs distinct

  -----------------------------------------------------------------------
  Similar terms         How to tell them apart
  --------------------- -------------------------------------------------
  On hand / available   On hand is physical stock accounted for; holds or
                        reservations may reduce what is available.

  Short / rejected      Short cases never arrived; rejected cases arrived
                        but were not accepted into stock.

  Draft / committed     A draft can be revised or discarded; a committed
                        event needs a traceable correction.
  -----------------------------------------------------------------------

ANSWER KEY / 14

Platform answers and terms

7. Stale revision. Reject Till B’s conditional write as a conflict. Read
revision 15, recompute or ask the operator to resolve the conflict, then
apply a new valid conditional write if still needed.

8. Maintenance. Read health and last-event status first. A restart,
privileged access or write operation needs a separate authorized
decision; the fixture supports plans, not repair execution.

9. Social. Give the composer a draft role, name a publisher or reviewer,
and record the approved content version, channel, schedule and approver
before any external send.

10. Conflicting recommendations. Compare on-hand and on-order stock,
demand horizon, pack size, and the inputs used by each suggestion.
Neither suggestion places an order on its own.

11. Pilot totals. 20 accepted units, one missing case, 21 units
remaining (3 + 20 − 2), and 370 cents due. Same receipt, tag and sale
IDs must not change those totals on replay.

12. Pilot evidence. One defensible split: receiving lead approves the
discrepancy; checkout lead owns tender and print reconciliation. Retain
the receipt and sale ledger IDs, tender reference/state and print job
ID/state. Confirm one stock post and one charge, regardless of print
retries.

Quick glossary

  -----------------------------------------------------------------------
  Term                  Meaning here
  --------------------- -------------------------------------------------
  SKU / lot             Product identifier / batch identifier used for
                        traceability.

  Idempotent operation  Repeating the same operation has no additional
                        business effect.

  Reconciliation        Compare records from separate systems and resolve
                        mismatches.

  Reference adapter     A local or simulated implementation used to test
                        the contract.
  -----------------------------------------------------------------------

Training examples use one currency in integer cents. No production
service, device, model, or account is required to complete the workbook.
