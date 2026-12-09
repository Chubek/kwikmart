"""No-side-effect pickup, substitution and refundable deposit drafts."""

from dataclasses import dataclass
from unicodedata import normalize

from .validate import integer, nonempty


def _allergen_code(code):
    return normalize("NFKC", nonempty(code, "allergen code")).casefold()


@dataclass(frozen=True)
class AllergenEvidence:
    contains: frozenset
    may_contain: frozenset
    complete: bool

    def __post_init__(self):
        if type(self.complete) is not bool:
            raise ValueError("complete must be true or false")
        for group in (self.contains, self.may_contain):
            if not isinstance(group, frozenset):
                raise ValueError("allergen sets must be frozensets of configured codes")
            for code in group:
                _allergen_code(code)


@dataclass(frozen=True)
class SubstitutionReview:
    can_propose: bool
    reasons: tuple


def review_substitution(*, ordered_sku, candidate_sku, allowed_skus,
                        available_units, requested_units,
                        avoidance_codes, evidence, customer_opt_in):
    """Fail closed on unknown preferences or incomplete supplier evidence.

    Codes are taken from the same caller-controlled vocabulary for both sides;
    no inference from product name, similarities, or unverified free text.
    """
    nonempty(ordered_sku, "ordered_sku")
    nonempty(candidate_sku, "candidate_sku")
    integer(available_units, "available_units")
    integer(requested_units, "requested_units", floor=1)
    allowed = frozenset(nonempty(s, "allowed SKU") for s in allowed_skus)
    reasons = []
    if customer_opt_in is not True:
        reasons.append("no_customer_opt_in")
    if candidate_sku == ordered_sku or candidate_sku not in allowed:
        reasons.append("not_a_configured_substitute")
    if available_units < requested_units:
        reasons.append("insufficient_available_units")
    if not isinstance(avoidance_codes, frozenset):
        reasons.append("unknown_customer_avoidance")
    else:
        for code in avoidance_codes:
            _allergen_code(code)
    if not isinstance(evidence, AllergenEvidence) or not evidence.complete:
        reasons.append("incomplete_allergen_evidence")
    elif isinstance(avoidance_codes, frozenset):
        risky_codes = {_allergen_code(code) for code in avoidance_codes} & {
            _allergen_code(code) for code in evidence.contains | evidence.may_contain
        }
        if risky_codes:
            reasons.append("conflicting_allergen_evidence")
    return SubstitutionReview(not reasons, tuple(reasons))


@dataclass(frozen=True)
class PickupReview:
    missing_by_line: tuple
    unexpected_by_line: tuple
    requires_identity_verification: bool
    can_offer_handoff: bool
    status: str = "draft"


def review_pickup(order, picked, *, identity_verified=False):
    """Compare expected vs scanned quantities by line ID, not aggregate SKU.

    The caller must resolve substitutes and authenticate pickup separately.
    An empty or mismatched order cannot pass. This does not release goods.
    """
    if not order:
        raise ValueError("cannot hand off an empty order")
    for line, count in order.items():
        integer(count, nonempty(line, "order line"), floor=1)
    for line, count in picked.items():
        integer(count, nonempty(line, "scanned line"), floor=1)
    missing = tuple((line, quantity - picked.get(line, 0))
                    for line, quantity in sorted(order.items())
                    if quantity > picked.get(line, 0))
    unexpected = tuple((line, quantity - order.get(line, 0))
                       for line, quantity in sorted(picked.items())
                       if quantity > order.get(line, 0))
    identity_check = identity_verified is not True
    return PickupReview(missing, unexpected, identity_check,
                        not identity_check and not missing and not unexpected)


@dataclass(frozen=True)
class DepositRefundDraft:
    receipt_id: str
    returnable_sku: str
    refund_units: int
    refund_cents: int
    remaining_eligible_units: int
    status: str = "draft"


def draft_deposit_refund(receipt_id, returnable_sku, *, originally_charged_units,
                         previously_refunded_units, inspected_acceptable_units,
                         original_deposit_cents):
    """Never use today's deposit rate to draft a refund of a historical sale."""
    nonempty(receipt_id, "receipt_id")
    nonempty(returnable_sku, "returnable_sku")
    for label, value in (("originally_charged_units", originally_charged_units),
                         ("previously_refunded_units", previously_refunded_units),
                         ("inspected_acceptable_units", inspected_acceptable_units),
                         ("original_deposit_cents", original_deposit_cents)):
        integer(value, label)
    remaining = originally_charged_units - previously_refunded_units
    if remaining < 0:
        raise ValueError("previous refunds exceed charged deposit quantity")
    if inspected_acceptable_units > remaining:
        raise ValueError("return exceeds unrefunded deposit balance")
    return DepositRefundDraft(receipt_id, returnable_sku, inspected_acceptable_units,
                              inspected_acceptable_units * original_deposit_cents,
                              remaining - inspected_acceptable_units)
