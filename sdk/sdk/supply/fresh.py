"""Fresh inventory proposals; thresholds supplied by the calling store."""

from dataclasses import dataclass
from datetime import timezone

from .validate import integer, nonempty, timestamp


@dataclass(frozen=True)
class ColdChainReport:
    reading_count: int
    outside_limit: tuple
    gaps: tuple
    disposition: str


def screen_cold_chain(readings, *, min_tenths_c, max_tenths_c, max_gap_seconds, start, end):
    """Report measurement gaps or threshold excursions, not food safety.

    A reading is (timezone-aware datetime, temperature in tenths of °C).
    The maximum gap applies at both ends of the requested observation window
    and between readings. A gap does not imply a known temperature excursion.
    """
    for label, value in (("minimum", min_tenths_c), ("maximum", max_tenths_c)):
        if type(value) is not int:
            raise ValueError(f"{label} must be a temperature in integer tenths of °C")
    if min_tenths_c > max_tenths_c:
        raise ValueError("temperature limits are reversed")
    integer(max_gap_seconds, "max_gap_seconds", floor=1)
    start = timestamp(start, "start").astimezone(timezone.utc)
    end = timestamp(end, "end").astimezone(timezone.utc)
    if start >= end:
        raise ValueError("observation window must have positive duration")
    normalized = []
    for time, temp in readings:
        time = timestamp(time, "reading time").astimezone(timezone.utc)
        if type(temp) is not int or not start <= time <= end:
            raise ValueError("invalid temperature or reading outside observation window")
        normalized.append((time, temp))
    normalized.sort()
    if any(a[0] == b[0] for a, b in zip(normalized, normalized[1:])):
        raise ValueError("duplicate timestamps; resolve sensor disagreement first")
    times = [start, *(time for time, _ in normalized), end]
    gaps = tuple((a, b) for a, b in zip(times, times[1:])
                 if (b - a).total_seconds() > max_gap_seconds)
    outside = tuple((time, temp) for time, temp in normalized
                    if not min_tenths_c <= temp <= max_tenths_c)
    return ColdChainReport(len(normalized), outside, gaps,
                           "hold_for_review" if outside or gaps or not normalized
                           else "within_configured_limits")


@dataclass(frozen=True)
class FreshPlan:
    markdown_price_cents: int | None
    donation_recommended_for_review: bool
    reasons: tuple
    status: str = "draft"


def plan_markdown_donation(*, regular_price_cents, as_of, sell_until,
                           markdown_tiers, donation_eligible=None,
                           donate_until=None, held=False):
    """Return possible actions for review, never safety or sales clearance.

    Each tier is a pair (seconds remaining or less, discount basis points).
    Closest tier wins; both sale and donation cutoffs are exclusive. When
    eligibility is unknown or product held, no donation candidate is emitted.
    """
    integer(regular_price_cents, "regular_price_cents")
    now = timestamp(as_of, "as_of").astimezone(timezone.utc)
    sale = timestamp(sell_until, "sell_until").astimezone(timezone.utc)
    donation = (timestamp(donate_until, "donate_until").astimezone(timezone.utc)
                if donate_until is not None else None)
    if held is not True and held is not False:
        raise ValueError("held must be true or false")
    tiers = {}
    for lead, bps in markdown_tiers:
        integer(lead, "tier seconds", floor=1)
        if integer(bps, "discount basis points") > 10_000 or lead in tiers:
            raise ValueError("discount out of range or duplicate lead time")
        tiers[lead] = bps
    if held:
        return FreshPlan(None, False, ("stock_held",))
    left = (sale - now).total_seconds()
    choices = [lead for lead in tiers if 0 < left <= lead]
    price = ((regular_price_cents * (10_000 - tiers[min(choices)]) + 5_000) // 10_000
             if choices else None)
    allowed = donation_eligible is True and donation is not None and now < donation
    reasons = []
    if left <= 0:
        reasons.append("sale_cutoff_reached")
    if donation_eligible is not True:
        reasons.append("donation_eligibility_not_confirmed")
    if donation is None or now >= donation:
        reasons.append("no_active_donation_window")
    return FreshPlan(price, allowed, tuple(reasons))


@dataclass(frozen=True)
class ProductionYield:
    batch_id: str
    ingredients_grams: int
    finished_grams: int
    scrap_grams: int
    variance_grams: int
    yield_basis_points: int
    status: str = "draft"


def production_yield(batch_id, inputs, finished_grams, scrap_grams=0):
    """Report mass balance in grams; include all inputs, including added water."""
    nonempty(batch_id, "batch_id")
    total = sum(integer(n, nonempty(lot, "input lot"), floor=1) for lot, n in inputs.items())
    integer(total, "ingredients_grams", floor=1)
    integer(finished_grams, "finished_grams")
    integer(scrap_grams, "scrap_grams")
    if finished_grams + scrap_grams > total:
        raise ValueError("output and scrap exceed the declared inputs")
    return ProductionYield(batch_id, total, finished_grams, scrap_grams,
                           total - finished_grams - scrap_grams,
                           (finished_grams * 10_000 + total // 2) // total)
