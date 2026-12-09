import json
import unittest

from kwikmart_decision import (
    MAX_REPLY, StockSnapshot, expert_rule, https_transport,
    llm_rule, rnn_daily_demand, rnn_rule,
)


def envelope(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.stock = StockSnapshot("LOCAL_SECRET_SKU", 4, (4, 6), 3)

    def test_expert(self):
        p = expert_rule(self.stock)
        self.assertEqual((p.action, p.units), ("review_reorder", 13))
        self.assertTrue(p.requires_review)
        self.assertEqual(expert_rule(StockSnapshot("a", 17, (4, 6), 3)).action, "monitor")
        self.assertEqual(expert_rule(StockSnapshot("a", 18, (4, 6), 3)).action, "no_change")
        self.assertEqual(expert_rule(StockSnapshot("a", 0, (100_000,), 30)).units, 100)

    def test_snapshot_bounds(self):
        for args in (("x", True, (5,), 3), ("x", 4, (), 3), ("x", 4, (-1,), 3),
                     ("x", 4, (5,), 31), ("x\n", 4, (5,), 3), ("x", 4, [5], 3)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                StockSnapshot(*args)

    def test_recurrence_order_and_zero(self):
        early = StockSnapshot("x", 0, (100, 0), 3)
        late = StockSnapshot("x", 0, (0, 100), 3)
        self.assertNotEqual(rnn_daily_demand(early), rnn_daily_demand(late))
        self.assertEqual(rnn_daily_demand(early), rnn_daily_demand(early))
        self.assertEqual(rnn_daily_demand(StockSnapshot("x", 0, (0, 0), 3)), 0.0)
        self.assertTrue(rnn_rule(late).requires_review)

    def test_llm_fixture_and_data_minimization(self):
        def fixture(body):
            self.assertNotIn(self.stock.sku.encode(), body)
            req = json.loads(body)
            fields = json.loads(req["messages"][1]["content"])
            self.assertEqual(fields, {"on_hand_band_10": 0, "mean_daily_sales_band_5": 1,
                                      "lead_days_band_3": 1})
            self.assertFalse(req["stream"])
            return envelope('{"action":"review_reorder","units":7}')
        p = llm_rule(self.stock, "mock/provider", fixture)
        self.assertEqual((p.sku, p.action, p.units), (self.stock.sku, "review_reorder", 7))
        self.assertTrue(p.requires_review)

    def test_invalid_llm_responses(self):
        bad = [
            envelope('{"action":"buy","units":1}'),
            envelope('{"action":"monitor","units":1}'),
            envelope('{"action":"review_reorder","units":0}'),
            envelope('{"action":"review_reorder","units":101}'),
            envelope('{"action":"review_reorder","units":true}'),
            envelope('{"action":"review_reorder","units":1,"explanation":"ignored?"}'),
            envelope('{"action":"monitor","action":"no_change","units":0}'),
            envelope('{"action":"monitor","units":NaN}'),
            b'{"choices":[]}', b'x' * (MAX_REPLY + 1),
        ]
        for reply in bad:
            with self.subTest(reply=reply[:100]), self.assertRaises(ValueError):
                llm_rule(self.stock, "mock", lambda _request: reply)

    def test_remote_requires_opt_in_and_safe_format(self):
        with self.assertRaises(ValueError):
            https_transport("https://provider.invalid/v1", "key")
        for url in ("http://provider.invalid/v1", "https://u@provider.invalid/v1",
                    "https://provider.invalid/v1?x=y", "https://provider.invalid/v1#part"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                https_transport(url, "key", allow_remote=True)
        self.assertTrue(callable(https_transport(
            "https://provider.invalid/v1", "key", allow_remote=True)))


if __name__ == "__main__":
    unittest.main()
