"""Pure, advisory pickup substitution suggestions.

A suggestion is evidence for a host decision, not an authorization,
reservation, price change, or stock write. The host owns stock, pricing,
payments and the customer's order; this module only reads the candidate
counts, prices and allergen evidence supplied by the caller. It has no
storage, clock or I/O and ranks candidates deterministically.
"""

from ..supply.validate import integer
from . import contract, safety

__all__ = ["suggest"]


def _sequence(value, label: str) -> list:
    """Require a nonempty, non-string sequence and return it as a list."""
    if isinstance(value, str):
        raise ValueError(f"{label} must be a sequence, not a string")
    if isinstance(value, dict):
        raise ValueError(f"{label} must be a sequence, not a mapping")
    try:
        items = list(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a sequence") from exc
    if not items:
        raise ValueError(f"{label} must be nonempty")
    return items


def _evidence(value, label: str) -> dict:
    """Validate an allergen-evidence mapping through the contract."""
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an allergen-evidence dict")
    contains = value.get("contains", ())
    may_contain = value.get("may_contain", ())
    if isinstance(contains, str) or isinstance(may_contain, str):
        raise ValueError(
            f"{label}.contains and {label}.may_contain must be sequences, not strings"
        )
    try:
        # ``complete`` is read without a default so missing evidence fails
        # closed (a ValueError) instead of being treated as complete.
        return contract.evidence(
            contains=contains,
            may_contain=may_contain,
            complete=value.get("complete"),
        )
    except TypeError as exc:
        raise ValueError(f"{label} is malformed") from exc


def suggest(*, ordered_sku, candidates, allowed_skus, requested_units,
            avoidance_codes=(), evidence_by_sku, customer_opt_in,
            ordered_evidence, max_price_cents=None):
    """Return one advisory candidate, or ``None`` when none is eligible.

    The opt-out gate is absolute: ``customer_opt_in`` must be the boolean
    ``True`` for any suggestion to be considered. Every candidate must be a
    different, allowed, sufficiently stocked SKU whose price is within the
    caller's cap, whose evidence is present, and whose allergen comparison is
    proposable under the customer's avoidance codes. Eligible candidates are
    ranked first by the size of the added/removed/changed allergen diff, then
    by price and finally by SKU, all ascending.
    """
    ordered_sku = contract.identifier(ordered_sku, "ordered SKU")
    requested_units = integer(requested_units, "requested units", floor=1)
    if max_price_cents is not None:
        max_price_cents = integer(max_price_cents, "max price cents", floor=0)

    candidate_items = _sequence(candidates, "candidates")
    allowed_items = _sequence(allowed_skus, "allowed SKUs")

    try:
        avoidance_codes = contract.avoidance(avoidance_codes)
    except TypeError as exc:
        raise ValueError("avoidance codes must be a sequence") from exc

    if not isinstance(evidence_by_sku, dict):
        raise ValueError("evidence_by_sku must be a mapping")
    evidence_map = {}
    for sku, ev in evidence_by_sku.items():
        key = contract.identifier(sku, "evidence SKU")
        evidence_map[key] = _evidence(ev, f"evidence for {sku}")

    ordered_evidence = _evidence(ordered_evidence, "ordered evidence")

    allowed_set = set()
    for sku in allowed_items:
        allowed_set.add(contract.identifier(sku, "allowed SKU"))

    normalized = []
    for index, cand in enumerate(candidate_items):
        if not isinstance(cand, dict):
            raise ValueError(f"candidates[{index}] must be a dict")
        missing = {"sku", "available_units", "price_cents"} - set(cand)
        if missing:
            raise ValueError(
                f"candidates[{index}] must contain sku, available_units and "
                "price_cents"
            )
        sku = contract.identifier(cand["sku"], f"candidates[{index}].sku")
        available = integer(
            cand["available_units"], f"candidates[{index}].available_units"
        )
        price = integer(cand["price_cents"], f"candidates[{index}].price_cents")
        normalized.append((cand, sku, available, price))

    # Opt-out is a hard gate: it never authorizes a suggestion, but malformed
    # input above still raises before the gate is consulted.
    if customer_opt_in is not True:
        return None

    eligible = []
    for cand, sku, available, price in normalized:
        if sku == ordered_sku:
            continue
        if sku not in allowed_set:
            continue
        if available < requested_units:
            continue
        if max_price_cents is not None and price > max_price_cents:
            continue
        if sku not in evidence_map:
            continue

        verdict = safety.compare(
            ordered_evidence=ordered_evidence,
            candidate_evidence=evidence_map[sku],
            avoidance_codes=avoidance_codes,
        )
        if not verdict.get("proposable"):
            continue

        differences = verdict.get("differences", {})
        diff_count = (
            len(differences.get("added", ()))
            + len(differences.get("removed", ()))
            + len(differences.get("changed", ()))
        )
        eligible.append((diff_count, price, sku, cand, verdict))

    if not eligible:
        return None

    eligible.sort(key=lambda item: (item[0], item[1], item[2]))
    diff_count, _, _, cand, verdict = eligible[0]

    return {
        "status": "suggestion",
        "ordered_sku": ordered_sku,
        "candidate": cand,
        "proposed_units": requested_units,
        "safety": verdict,
        "reason": (
            "exact_allergen_match" if diff_count == 0
            else "no_conflicting_declared_allergen"
        ),
    }
