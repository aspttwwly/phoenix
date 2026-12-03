import copy
import json
import unittest

from collaboration.engineering_oracle import compute_expected, verify_backtest_output


class EngineeringOracleTests(unittest.TestCase):
    def setUp(self):
        self.data = {
            "schema": "phoenix_synthetic_prices_v1",
            "prices": [100.0, 110.0, 99.0, 108.9],
            "seed": 0,
            "split": {"training": [0, 1], "validation": [1, 2], "holdout": [2, 4]},
        }
        self.config = {
            "schema": "phoenix_synthetic_backtest_v1",
            "fee_per_turnover": 0.001,
            "signal_lag_periods": 1,
            "warmup_periods": 2,
            "baseline": "buy_and_hold",
        }
        self.hashes = {"data_hash": "a" * 64, "config_hash": "b" * 64}

    def receipt(self, actual):
        return verify_backtest_output(actual, self.data, self.config, **self.hashes, objective_sha256="c" * 64)

    def test_independent_delayed_rule_and_two_costs_match_hand_calculation(self):
        expected = compute_expected(self.data, self.config, **self.hashes)
        self.assertAlmostEqual(expected["metrics"]["total_return"], 0.899 * 0.999 - 1.0)
        self.assertAlmostEqual(expected["metrics"]["max_drawdown"], 0.899 * 0.999 - 1.0)
        self.assertAlmostEqual(expected["metrics"]["holdout_return"], 0.899 * 0.999 - 1.0)
        self.assertEqual(expected["metrics"]["turnover"], 2)
        self.assertFalse(expected["hypothesis_supported"])
        self.assertTrue(self.receipt(expected)["matched"])

    def test_forged_pass_flags_do_not_override_wrong_metrics(self):
        expected = compute_expected(self.data, self.config, **self.hashes)
        for metric in ("total_return", "max_drawdown", "turnover", "holdout_return"):
            changed = copy.deepcopy(expected)
            changed["metrics"][metric] += 0.01 if metric != "turnover" else 1
            changed["matched"] = changed["oracle_passed"] = True
            receipt = self.receipt(changed)
            self.assertFalse(receipt["matched"])
            self.assertIn("metrics." + metric, {item["field"] for item in receipt["mismatches"]})

    def test_tolerance_is_explicit_and_fingerprinted_objective_is_retained(self):
        expected = compute_expected(self.data, self.config, **self.hashes)
        expected["metrics"]["total_return"] += 1e-13
        receipt = self.receipt(expected)
        self.assertTrue(receipt["matched"])
        self.assertEqual(receipt["objective_sha256"], "c" * 64)
        self.assertEqual(len(receipt["actual_fingerprint"]), 64)
        expected["metrics"]["total_return"] += 1e-5
        self.assertFalse(self.receipt(expected)["matched"])

    def test_non_finite_and_missing_outputs_fail_without_non_finite_receipt(self):
        expected = compute_expected(self.data, self.config, **self.hashes)
        expected["metrics"]["total_return"] = float("nan")
        receipt = self.receipt(expected)
        self.assertFalse(receipt["matched"])
        self.assertIsNone(receipt["actual_fingerprint"])
        json.dumps(receipt, allow_nan=False)
        self.assertFalse(self.receipt({})["matched"])

    def test_different_method_or_unlocked_split_is_not_silently_accepted(self):
        self.config["signal_lag_periods"] = 0
        with self.assertRaises(ValueError):
            compute_expected(self.data, self.config, **self.hashes)


if __name__ == "__main__":
    unittest.main()
