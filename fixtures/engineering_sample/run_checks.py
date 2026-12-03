"""Fixed harness for a restricted pure function and synthetic data only."""

import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_positions(expected_hash):
    source = (ROOT / "strategy.py").read_bytes()
    if hashlib.sha256(source).hexdigest() != expected_hash:
        raise ValueError("Strategy changed after validation; execution refused.")
    safe_builtins = {"len": len, "range": range, "sum": sum, "abs": abs, "min": min, "max": max}
    namespace = {"__builtins__": safe_builtins}
    exec(compile(source, "strategy.py", "exec"), namespace)
    return namespace["positions"]


def compounded(returns):
    equity = 1.0
    peak = 1.0
    drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value
        peak = max(peak, equity)
        drawdown = min(drawdown, equity / peak - 1.0)
    return equity - 1.0, drawdown


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in {"unit_tests_v1", "synthetic_backtest_v1"}:
        raise ValueError("Only fixed registered commands are accepted.")
    positions = load_positions(sys.argv[2])
    if sys.argv[1] == "unit_tests_v1":
        spec = importlib.util.spec_from_file_location("sample_behavior_tests", ROOT / "test_strategy.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.positions = positions
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(module))
        print(json.dumps({"kind": "behavioral_tests", "tests_run": result.testsRun, "passed": result.wasSuccessful()}))
        return 0 if result.wasSuccessful() else 1
    data_bytes = (ROOT / "data.json").read_bytes()
    config_bytes = (ROOT / "config.json").read_bytes()
    data = json.loads(data_bytes)
    config = json.loads(config_bytes)
    prices = data["prices"]
    signal = positions(prices)
    if len(signal) != len(prices) or any(type(value) is not int or value not in (0, 1) for value in signal):
        raise ValueError("Positions must be one binary integer per observation.")
    net_returns = []
    turnover = 0
    for index in range(1, len(prices)):
        change = abs(signal[index] - signal[index - 1])
        turnover += change
        net_returns.append(
            signal[index] * (prices[index] / prices[index - 1] - 1.0) - config["fee_per_turnover"] * change
        )
    total, drawdown = compounded(net_returns)
    holdout_start = data["split"]["holdout"][0]
    holdout, _ = compounded(net_returns[holdout_start - 1 :])
    baseline = prices[-1] / prices[0] - 1.0
    print(
        json.dumps(
            {
                "schema": "phoenix_synthetic_backtest_result_v1",
                "synthetic_only": True,
                "data_hash": hashlib.sha256(data_bytes).hexdigest(),
                "config_hash": hashlib.sha256(config_bytes).hexdigest(),
                "observations": len(prices),
                "seed": data["seed"],
                "split": data["split"],
                "metrics": {
                    "total_return": total,
                    "max_drawdown": drawdown,
                    "turnover": turnover,
                    "holdout_return": holdout,
                },
                "baseline_return": baseline,
                "hypothesis_supported": total > baseline,
                "research_result": "supported_on_synthetic_sample"
                if total > baseline
                else "not_supported_on_synthetic_sample",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
