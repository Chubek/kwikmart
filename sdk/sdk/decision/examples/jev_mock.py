"""Conceptual route adapter. Not a real Jev API binding."""

from dataclasses import asdict
import json

from kwikmart_decision import StockSnapshot, expert_rule


def review_request(body: str) -> tuple[int, dict]:
    """Mock POST /v1/stock/reorder/suggestion handler. Read-only."""
    try:
        if len(body) > 4096:
            return 413, {"error": "body too large"}
        payload = json.loads(body)
        if type(payload) is not dict or set(payload) != {"sku", "on_hand", "daily_sales", "lead_days"}:
            raise ValueError
        if type(payload["daily_sales"]) is not list:
            raise ValueError
        payload["daily_sales"] = tuple(payload["daily_sales"])
        return 200, asdict(expert_rule(StockSnapshot(**payload)))
    except (ValueError, TypeError, RecursionError):
        return 400, {"error": "invalid stock snapshot"}


if __name__ == "__main__":
    print(review_request('{"sku":"demo","on_hand":3,"daily_sales":[3,4],"lead_days":4}'))
