"""Review-only KwikMart decision helpers (Python 3.10+, standard library)."""

from dataclasses import dataclass
import json
import math
import re
from typing import Callable
from urllib import error, parse, request


MAX_REPLY = 32_768
MAX_ACTION_UNITS = 100
ACTIONS = ("review_reorder", "monitor", "no_change")


def _int(value, minimum, maximum, field):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be an integer in [{minimum}, {maximum}]")
    return value


@dataclass(frozen=True)
class StockSnapshot:
    """One local item. History is daily units sold, oldest first."""

    sku: str
    on_hand: int
    daily_sales: tuple[int, ...]
    lead_days: int

    def __post_init__(self):
        if not isinstance(self.sku, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,48}", self.sku):
            raise ValueError("invalid SKU")
        _int(self.on_hand, 0, 100_000, "on_hand")
        _int(self.lead_days, 1, 30, "lead_days")
        if type(self.daily_sales) is not tuple or not 1 <= len(self.daily_sales) <= 28:
            raise ValueError("daily_sales requires a tuple of 1–28 counts")
        for daily in self.daily_sales:
            _int(daily, 0, 100_000, "daily sales")


@dataclass(frozen=True)
class Proposal:
    sku: str
    action: str
    units: int
    source: str
    note: str
    requires_review: bool = True


def _proposal(snapshot, action, units, source, note):
    if action not in ACTIONS:
        raise ValueError("unknown action")
    _int(units, 0, MAX_ACTION_UNITS, "suggested units")
    if (action == "review_reorder") != (units > 0):
        raise ValueError("only review_reorder may carry a positive quantity")
    return Proposal(snapshot.sku, action, units, source, note)


def expert_rule(snapshot: StockSnapshot, safety_units: int = 2) -> Proposal:
    """Reorder if mean daily demand × lead time plus safety stock exceeds on-hand."""
    safety = _int(safety_units, 0, MAX_ACTION_UNITS, "safety_units")
    n = len(snapshot.daily_sales)
    target = (sum(snapshot.daily_sales) * snapshot.lead_days + n - 1) // n + safety
    gap = target - snapshot.on_hand
    if gap > 0:
        return _proposal(snapshot, "review_reorder", min(gap, MAX_ACTION_UNITS), "expert-rule",
                         "Stock is below lead-time demand plus the safety buffer.")
    if gap == 0:
        return _proposal(snapshot, "monitor", 0, "expert-rule", "Stock is at the review threshold.")
    return _proposal(snapshot, "no_change", 0, "expert-rule", "Stock is above the review threshold.")


def rnn_daily_demand(snapshot: StockSnapshot) -> float:
    """Demonstration Elman RNN with fixed illustrative weights, not a trained model.

    Three recurrent states evolve across the sequence: h = tanh(W*x + U*h + b).
    Counts are clipped at 200/day and scaled to [0,1] before inference.
    """
    h0 = h1 = h2 = 0.0
    for units in snapshot.daily_sales:
        x = min(units, 200) / 200.0
        h0, h1, h2 = (
            math.tanh(0.65*x + 0.44*h0 + 0.08*h1 - 0.04*h2),
            math.tanh(0.30*x + 0.10*h0 + 0.58*h1 + 0.07*h2),
            math.tanh(-0.15*x + 0.07*h0 - 0.12*h1 + 0.36*h2),
        )
    return min(200.0, max(0.0, 200.0 * (0.63*h0 + 0.22*h1 - 0.14*h2)))


def rnn_rule(snapshot: StockSnapshot) -> Proposal:
    gap = math.ceil(rnn_daily_demand(snapshot) * snapshot.lead_days) - snapshot.on_hand
    if gap > 0:
        return _proposal(snapshot, "review_reorder", min(gap, MAX_ACTION_UNITS), "demo-rnn",
                         "Untrained recurrent demand demo indicates a stock gap.")
    return _proposal(snapshot, "monitor", 0, "demo-rnn",
                     "No stock gap in the untrained recurrent demand demo.")


Transport = Callable[[bytes], bytes]


def _strict_json(data):
    def checked_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate key")
            obj[key] = value
        return obj

    def reject_constant(_value):
        raise ValueError("nonfinite number")

    return json.loads(data, object_pairs_hook=checked_object, parse_constant=reject_constant)


def _token(value, lo, hi, width):
    """Integer bucket index, never exposes raw input values."""
    return min(max(value, lo), hi) // width


def llm_request(snapshot: StockSnapshot, model: str) -> bytes:
    """Build a bounded payload with only bucketed numeric inputs, never a SKU."""
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,100}", model):
        raise ValueError("invalid model identifier")
    summary = {
        "on_hand_band_10": _token(snapshot.on_hand, 0, 500, 10),
        "mean_daily_sales_band_5": _token(sum(snapshot.daily_sales) // len(snapshot.daily_sales), 0, 200, 5),
        "lead_days_band_3": _token(snapshot.lead_days, 0, 30, 3),
    }
    message = (
        "You advise a human reviewer. Return only a JSON object with action "
        "(review_reorder, monitor, or no_change) and integer units 0..100. "
        "Use positive units only for review_reorder; otherwise use units 0. "
        "Fields in the user input are bucket indexes with their widths in the names."
    )
    return json.dumps({"model": model, "messages": [
        {"role": "system", "content": message},
        {"role": "user", "content": json.dumps(summary, separators=(",", ":"), sort_keys=True)},
    ], "max_tokens": 64, "stream": False}, separators=(",", ":")).encode("utf-8")


def llm_rule(snapshot: StockSnapshot, model: str, transport: Transport) -> Proposal:
    payload = transport(llm_request(snapshot, model))
    if type(payload) is not bytes or len(payload) > MAX_REPLY:
        raise ValueError("provider response exceeds the byte limit or is not bytes")
    try:
        # Exact response keys are required for the model decision, not the
        # service's outer OpenAI-compatible envelope.
        decision = _strict_json(payload)["choices"][0]["message"]["content"]
        if not isinstance(decision, str) or len(decision) > 512:
            raise ValueError("invalid content")
        parsed = _strict_json(decision)
        if type(parsed) is not dict or set(parsed) != {"action", "units"}:
            raise ValueError("invalid fields")
        return _proposal(snapshot, parsed["action"], parsed["units"], "llm",
                         "Untrusted model suggestion. Review against the underlying stock data.")
    except (ValueError, KeyError, TypeError, IndexError, UnicodeError, RecursionError):
        raise ValueError("invalid LLM decision") from None


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def https_transport(base_url: str, api_key: str, *, allow_remote: bool = False,
                    timeout: int = 8) -> Transport:
    """Opt-in HTTPS OpenAI-compatible chat-completions transport."""
    if not allow_remote:
        raise ValueError("explicit remote approval required")
    base = parse.urlsplit(base_url)
    if (base.scheme != "https" or not base.hostname or base.username is not None
            or base.password is not None or base.query or base.fragment
            or any(ord(c) < 33 or ord(c) > 126 for c in base_url)):
        raise ValueError("expected an HTTPS base URL without credentials, query, or fragment")
    if not isinstance(api_key, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,1024}", api_key):
        raise ValueError("expected a token without whitespace or control characters")
    timeout = _int(timeout, 1, 30, "timeout")
    url = base_url.rstrip("/") + "/chat/completions"
    # No redirect or environment proxy. Caller supplies a trusted endpoint and key.
    opener = request.build_opener(_NoRedirect, request.ProxyHandler({}))

    def submit(payload: bytes) -> bytes:
        if type(payload) is not bytes or len(payload) > 4096:
            raise ValueError("unexpected outbound payload")
        req = request.Request(url, data=payload, method="POST",
                              headers={"Content-Type": "application/json",
                                       "Authorization": "Bearer " + api_key})
        try:
            with opener.open(req, timeout=timeout) as response:
                data = response.read(MAX_REPLY + 1)
        except (error.URLError, OSError):
            raise ValueError("provider request failed") from None
        if len(data) > MAX_REPLY:
            raise ValueError("provider response exceeds the byte limit")
        return data

    return submit
