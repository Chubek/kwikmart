"""Receiving, shrink, transfers and lot/recall drafts. No external actions."""

from dataclasses import dataclass

from .validate import integer, nonempty


@dataclass(frozen=True)
class ReceivingDraft:
    expected_cases: int
    accepted_cases: int
    rejected_cases: int
    units_per_case: int
    short_cases: int
    overage_cases: int
    accepted_units: int
    claim_cents: int
    status: str = "draft"


def receive(expected_cases, accepted_cases, units_per_case, *,
            rejected_cases=0, case_cost_cents=0):
    """Count accepted units and separate shortages from rejected cases.

    Value shortages and rejected cases against the order only; an unexpected
    extra rejected case is not claimable in this draft. Claim approval and
    receipt posting are separate operations outside this SDK.
    """
    for label, value in (("expected_cases", expected_cases),
                         ("accepted_cases", accepted_cases),
                         ("rejected_cases", rejected_cases),
                         ("case_cost_cents", case_cost_cents)):
        integer(value, label)
    integer(units_per_case, "units_per_case", floor=1)
    delivered = accepted_cases + rejected_cases
    short = max(0, expected_cases - delivered)
    overage = max(0, delivered - expected_cases)
    rejected_ordered = min(rejected_cases, max(0, expected_cases - accepted_cases))
    return ReceivingDraft(expected_cases, accepted_cases, rejected_cases,
                          units_per_case, short, overage,
                          accepted_cases * units_per_case,
                          (short + rejected_ordered) * case_cost_cents)


@dataclass(frozen=True)
class ShrinkDraft:
    expected_units: int
    counted_units: int
    missing_units: int
    explained_missing_units: int
    unexplained_missing_units: int
    gain_units: int
    unexplained_missing_cents: int
    status: str = "draft"


def reconcile_shrink(expected_units, counted_units, known_losses, *, unit_cost_cents=0):
    """Use a book stock count *before* applying the supplied known losses."""
    integer(expected_units, "expected_units")
    integer(counted_units, "counted_units")
    integer(unit_cost_cents, "unit_cost_cents")
    loss = sum(integer(n, nonempty(reason, "reason")) for reason, n in known_losses.items())
    missing = max(0, expected_units - counted_units)
    if loss > missing:
        raise ValueError("known losses exceed the unexplained stock discrepancy")
    return ShrinkDraft(expected_units, counted_units, missing, loss, missing - loss,
                       max(0, counted_units - expected_units),
                       (missing - loss) * unit_cost_cents)


@dataclass(frozen=True)
class TransferDraft:
    source: str
    destination: str
    sku: str
    lot: str
    available_units: int
    requested_units: int
    stock_after_if_posted: int
    status: str = "draft"


def plan_transfer(source, destination, sku, lot, requested_units, available_units):
    """Propose a same-lot movement without committing stock at either store."""
    for label, value in (("source", source), ("destination", destination),
                         ("sku", sku), ("lot", lot)):
        nonempty(value, label)
    if source == destination:
        raise ValueError("source and destination must differ")
    integer(requested_units, "requested_units", floor=1)
    integer(available_units, "available_units")
    if requested_units > available_units:
        raise ValueError("requested units exceed available units for this SKU and lot")
    return TransferDraft(source, destination, sku, lot, available_units,
                         requested_units, available_units - requested_units)


@dataclass(frozen=True, order=True)
class LotAt:
    """A lot identifier scoped by both product and storage location."""
    sku: str
    lot: str
    location: str

    def __post_init__(self):
        for label in ("sku", "lot", "location"):
            nonempty(getattr(self, label), label)


@dataclass(frozen=True)
class TraceEdge:
    source: LotAt
    destination: LotAt
    reference: str
    kind: str = "transfer"

    def __post_init__(self):
        if not isinstance(self.source, LotAt) or not isinstance(self.destination, LotAt):
            raise ValueError("trace edge requires typed LotAt endpoints")
        nonempty(self.reference, "reference")
        if self.source == self.destination or self.kind not in ("transfer", "production"):
            raise ValueError("trace edge must connect two locations or production lots")
        if self.kind == "transfer" and (self.source.sku, self.source.lot) != (
            self.destination.sku, self.destination.lot
        ):
            raise ValueError("a transfer cannot change SKU or lot identity")


@dataclass(frozen=True)
class RecallDraft:
    origins: tuple
    downstream: tuple
    event_references: tuple
    status: str = "draft"


def trace_recall(origins, events):
    """Return all lots downstream of an affected input, including transforms."""
    roots = set(origins)
    if not roots or any(not isinstance(node, LotAt) for node in roots):
        raise ValueError("at least one affected LotAt is required")
    edges = {}
    seen_refs = set()
    for edge in events:
        if not isinstance(edge, TraceEdge):
            raise ValueError("expected a TraceEdge")
        if edge.reference in seen_refs:
            raise ValueError(f"duplicate movement reference: {edge.reference}")
        edges.setdefault(edge.source, []).append(edge)
        seen_refs.add(edge.reference)
    affected, visited_refs = set(roots), set()
    todo = list(roots)
    while todo:
        for edge in edges.get(todo.pop(), ()):
            visited_refs.add(edge.reference)
            if edge.destination not in affected:
                affected.add(edge.destination)
                todo.append(edge.destination)
    return RecallDraft(tuple(sorted(roots)), tuple(sorted(affected - roots)),
                       tuple(sorted(visited_refs)))
