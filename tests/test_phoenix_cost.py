"""Tests for phoenix_cost module."""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from typing import Any

from phoenix_cost import PRICE_TABLE, calculate_cost, format_cost_summary


class CalculateCostTests(unittest.TestCase):
    def test_known_model_exact_match(self):
        cost = calculate_cost("deepseek-chat", 1_000_000, 1_000_000)
        expected = (1_000_000 / 1_000_000) * 0.27 + (1_000_000 / 1_000_000) * 1.10
        self.assertAlmostEqual(cost, expected, places=6)

    def test_known_model_prefix_match(self):
        cost = calculate_cost("deepseek-chat:latest", 500_000, 500_000)
        expected = (500_000 / 1_000_000) * 0.27 + (500_000 / 1_000_000) * 1.10
        self.assertAlmostEqual(cost, expected, places=6)

    def test_unknown_model_returns_zero(self):
        cost = calculate_cost("qwen3:8b-local", 1_000_000, 1_000_000)
        self.assertEqual(cost, 0.0)

    def test_zero_tokens_returns_zero(self):
        cost = calculate_cost("gpt-4o", 0, 0)
        self.assertEqual(cost, 0.0)

    def test_price_override(self):
        overrides = {"my-model": {"input": 1.0, "output": 2.0}}
        cost = calculate_cost("my-model", 1_000_000, 1_000_000, price_overrides=overrides)
        self.assertAlmostEqual(cost, 3.0, places=6)

    def test_claude_pricing(self):
        cost = calculate_cost("claude-sonnet-4-20250514", 1000, 1000)
        self.assertGreater(cost, 0.0)

    def test_gemini_pricing(self):
        cost = calculate_cost("gemini-2.0-flash", 1000, 1000)
        self.assertGreater(cost, 0.0)

    def test_small_token_count(self):
        cost = calculate_cost("gpt-4o-mini", 100, 50)
        self.assertGreater(cost, 0.0)
        self.assertLess(cost, 0.01)


class FormatCostSummaryTests(unittest.TestCase):
    def _make_result(self, alias: str, model: str, pt: int, ct: int) -> Any:
        @dataclass
        class FakeResult:
            alias: str
            model: str
            prompt_tokens: int
            completion_tokens: int
            total_tokens: int
            cost_usd: float

        cost = calculate_cost(model, pt, ct)
        return FakeResult(alias, model, pt, ct, pt + ct, cost)

    def test_empty_results(self):
        summary = format_cost_summary([])
        self.assertEqual(summary["total_prompt_tokens"], 0)
        self.assertEqual(summary["total_completion_tokens"], 0)
        self.assertEqual(summary["total_tokens"], 0)
        self.assertEqual(summary["total_cost_usd"], 0.0)
        self.assertEqual(summary["per_model"], {})

    def test_single_result(self):
        result = self._make_result("deepseek_main", "deepseek-chat", 1000, 500)
        summary = format_cost_summary([result])
        self.assertEqual(summary["total_prompt_tokens"], 1000)
        self.assertEqual(summary["total_completion_tokens"], 500)
        self.assertEqual(summary["total_tokens"], 1500)
        self.assertGreater(summary["total_cost_usd"], 0.0)
        self.assertIn("deepseek_main", summary["per_model"])

    def test_multiple_results_aggregate(self):
        r1 = self._make_result("model_a", "deepseek-chat", 1000, 500)
        r2 = self._make_result("model_a", "deepseek-chat", 2000, 1000)
        r3 = self._make_result("model_b", "gpt-4o", 500, 200)
        summary = format_cost_summary([r1, r2, r3])
        self.assertEqual(summary["total_prompt_tokens"], 3500)
        self.assertEqual(summary["total_completion_tokens"], 1700)
        self.assertEqual(summary["total_tokens"], 5200)
        self.assertEqual(len(summary["per_model"]), 2)
        self.assertEqual(summary["per_model"]["model_a"]["call_count"], 2)
        self.assertEqual(summary["per_model"]["model_b"]["call_count"], 1)

    def test_local_model_zero_cost(self):
        result = self._make_result("local_qwen", "qwen3:8b", 10000, 5000)
        summary = format_cost_summary([result])
        self.assertEqual(summary["total_cost_usd"], 0.0)


class PriceTableTests(unittest.TestCase):
    def test_all_prices_have_input_and_output(self):
        for model, price in PRICE_TABLE.items():
            self.assertIn("input", price, f"Missing input price for {model}")
            self.assertIn("output", price, f"Missing output price for {model}")
            self.assertGreaterEqual(price["input"], 0.0)
            self.assertGreaterEqual(price["output"], 0.0)


if __name__ == "__main__":
    unittest.main()
