"""Pure fresh-disposition helpers: markdown suggestions and production yield.

These functions produce review material only. They reuse the Supply SDK drafts
and never publish prices, approve eligibility, or post stock movements.
"""

from dataclasses import dataclass
import re
from datetime import datetime, timezone

from ..supply.fresh import plan_markdown_donation, production_yield
from ..supply.validate import integer, nonempty, timestamp


_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


def identifier(value, label):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError(f"{label} must be a 1–64 character identifier")
    return value


def utc(value, label):
    return timestamp(value, label).astimezone(timezone.utc)


def reason(value, label):
    return nonempty(value, label)


@dataclass(frozen=True)
class Policy:
    """Store/product markdown policy supplied by the host, not invented here."""

    policy_id: str
    markdown_tiers: tuple

    def __post_init__(self):
        identifier(self.policy_id, "policy ID")
        if not isinstance(self.markdown_tiers, (tuple, list)) or len(self.markdown_tiers) > 64:
            raise ValueError("expected at most 64 markdown tiers")
        normalized = []
        leads = set()
        for tier in self.markdown_tiers:
            if not isinstance(tier, (tuple, list)) or len(tier) != 2:
                raise ValueError("each tier is a (lead seconds, discount basis points) pair")
            lead, bps = tier
            integer(lead, "tier lead seconds", floor=1)
            integer(bps, "tier discount basis points")
            if bps > 10_000 or lead in leads:
                raise ValueError("discount out of range or duplicate tier lead")
            leads.add(lead)
            normalized.append((lead, bps))
        object.__setattr__(self, "markdown_tiers", tuple(normalized))

    def snapshot(self):
        return {"policy_id": self.policy_id,
                "markdown_tiers": [[lead, bps] for lead, bps in self.markdown_tiers]}


def markdown_suggestion(policy, *, regular_price_cents, as_of, sell_until,
                        donate_until, donation_eligible, held):
    """Explain the rule behind a markdown and emit a separate donation candidate.

    A suggestion is not a published price. ``held`` and ``donation_eligible``
    reflect product policy and site approval; held or non-eligible items get no
    sale or donation candidate. The effective interval bounds a later approval.
    """
    if not isinstance(policy, Policy):
        raise ValueError("expected a fresh-disposition Policy")
    as_of = utc(as_of, "as_of")
    sell_until = utc(sell_until, "sell_until")
    donate_until = None if donate_until is None else utc(donate_until, "donate_until")
    if type(donation_eligible) is not bool or type(held) is not bool:
        raise ValueError("donation eligibility and hold state must be decided booleans")
    plan = plan_markdown_donation(
        regular_price_cents=regular_price_cents, as_of=as_of, sell_until=sell_until,
        markdown_tiers=policy.markdown_tiers, donation_eligible=donation_eligible,
        donate_until=donate_until, held=held,
    )
    left = (sell_until - as_of).total_seconds()
    choices = [lead for lead, _ in policy.markdown_tiers if 0 < left <= lead]
    triggered = None
    if choices and plan.markdown_price_cents is not None:
        lead = min(choices)
        triggered = [lead, dict(policy.markdown_tiers)[lead]]
    return {
        "as_of": as_of.isoformat(),
        "regular_price_cents": regular_price_cents,
        "markdown_price_cents": plan.markdown_price_cents,
        "triggered_rule": "closest_tier" if triggered else "no_active_tier",
        "triggered_tier": triggered,
        "donation_candidate": plan.donation_recommended_for_review,
        "reasons": list(plan.reasons),
        "effective_from": as_of.isoformat(),
        "effective_until": sell_until.isoformat(),
        "held": held,
        "donation_eligible": donation_eligible,
    }


def yield_report(batch_id, inputs, finished_grams, scrap_grams=0):
    """Normalize a production batch mass balance into JSON-safe evidence."""
    result = production_yield(batch_id, inputs, finished_grams, scrap_grams)
    return {
        "batch_id": result.batch_id,
        "ingredients_grams": result.ingredients_grams,
        "finished_grams": result.finished_grams,
        "scrap_grams": result.scrap_grams,
        "variance_grams": result.variance_grams,
        "yield_basis_points": result.yield_basis_points,
        "status": "draft",
    }
