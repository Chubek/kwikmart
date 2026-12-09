"""Allergen evidence gate for pickup substitution candidates.

``compare`` is a pure, deterministic function. It never labels a proposal
"allergen-safe": ``proposable`` means only that both evidence records are
complete and that the candidate's declared allergens do not conflict with the
customer's declared avoidance codes. Any missing or incomplete evidence fails
closed, so the call site must route the request for human confirmation or no
substitution.
"""
from __future__ import annotations

from collections.abc import Mapping

from . import contract

__all__ = ["compare"]

_INCOMPLETE = "incomplete_allergen_evidence"
_CONFLICT = "conflicting_allergen_evidence"


def _canonical_evidence(value, label: str) -> dict:
    """Canonicalize one allergen-evidence mapping through the contract."""
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an allergen-evidence mapping")
    if not {"contains", "may_contain", "complete"} <= value.keys():
        raise ValueError(f"{label} must declare contains, may_contain and complete")
    contains, may_contain = value["contains"], value["may_contain"]
    if any(isinstance(codes, (str, bytes, Mapping)) for codes in (contains, may_contain)):
        raise ValueError(f"{label} allergen declarations must be collections of codes")
    try:
        return contract.evidence(contains, may_contain, value["complete"])
    except TypeError as exc:
        raise ValueError(f"{label} has malformed allergen evidence") from exc


def _canonical_avoidance(codes):
    """Canonicalize avoidance codes through the contract as a set."""
    try:
        return set(contract.avoidance(codes))
    except TypeError as exc:
        raise ValueError("avoidance codes must be a sequence of strings") from exc


def compare(*, ordered_evidence, candidate_evidence, avoidance_codes=()) -> dict:
    """Compare ordered and candidate allergen evidence against avoidance codes.

    Fail-closed rule: ``proposable`` is True only when both evidence records
    are ``complete`` and the candidate's declared allergens (``contains`` and
    ``may_contain`` together) do not intersect the customer's avoidance codes.
    It is not an "allergen-safe" verdict.

    Returns
    ``{"proposable": bool, "reasons": [str], "differences": {...}}`` where
    ``differences`` is ``{"added": [str], "removed": [str], "changed": [str],
    "unknown": bool}``. The lists are sorted and deterministic.
    """
    ordered = _canonical_evidence(ordered_evidence, "ordered_evidence")
    candidate = _canonical_evidence(candidate_evidence, "candidate_evidence")
    avoided = _canonical_avoidance(avoidance_codes)

    ordered_contains = set(ordered["contains"])
    ordered_may = set(ordered["may_contain"])
    candidate_contains = set(candidate["contains"])
    candidate_may = set(candidate["may_contain"])

    ordered_all = ordered_contains | ordered_may
    candidate_all = candidate_contains | candidate_may

    # Added/removed are measured against the union of both declared classes;
    # changed records a severity move for a code present on both sides.
    added = sorted(candidate_all - ordered_all)
    removed = sorted(ordered_all - candidate_all)
    changed = sorted(
        code
        for code in (ordered_all & candidate_all)
        if (code in ordered_contains) != (code in candidate_contains)
    )

    unknown = not (ordered["complete"] and candidate["complete"])

    reasons = []
    if unknown:
        reasons.append(_INCOMPLETE)
    if candidate_all & avoided:
        reasons.append(_CONFLICT)

    # An empty reasons list is exactly the proposable condition above.
    proposable = not reasons

    return {
        "proposable": proposable,
        "reasons": reasons,
        "differences": {
            "added": added,
            "removed": removed,
            "changed": changed,
            "unknown": unknown,
        },
    }
