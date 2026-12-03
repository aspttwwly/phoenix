"""Independent mathematical oracle for the fixed synthetic lag exercise."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from typing import Any

ORACLE_SCHEMA = "phoenix_synthetic_backtest_oracle_v1"
ORACLE_METHOD = "recoverable_sample_lag_oracle_v1"
RELATIVE_TOLERANCE = 1e-10
ABSOLUTE_TOLERANCE = 1e-12


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def compute_expected(data: dict, config: dict, *, data_hash: str, config_hash: str) -> dict:
    """Calculate the specified delayed rule; do not import or run strategy.py."""
    prices = data.get("prices")
    split = data.get("split")
    fee = config.get("fee_per_turnover")
    if (
        data.get("schema") != "phoenix_synthetic_prices_v1"
        or config.get("schema") != "phoenix_synthetic_backtest_v1"
        or not isinstance(prices, list)
        or len(prices) < 3
        or not all(_finite(price) and price > 0 for price in prices)
        or not _finite(fee)
        or not 0 <= fee < 1
        or config.get("signal_lag_periods") != 1
        or config.get("warmup_periods") != 2
        or config.get("baseline") != "buy_and_hold"
        or data.get("seed") != 0
        or not isinstance(split, dict)
        or set(split) != {"training", "validation", "holdout"}
    ):
        raise ValueError("The oracle only accepts the fixed synthetic lag method.")
    for part in split.values():
        if not isinstance(part, list) or len(part) != 2 or not all(type(value) is int for value in part):
            raise ValueError("The synthetic data split is invalid.")
        if not 0 <= part[0] < part[1] <= len(prices):
            raise ValueError("The synthetic data split is outside observations.")
    if (
        split["training"][0] != 0
        or split["training"][1] != split["validation"][0]
        or split["validation"][1] != split["holdout"][0]
        or split["holdout"][1] != len(prices)
    ):
        raise ValueError("The synthetic split must form contiguous frozen partitions.")

    # Position t uses only the price change ending at t-1. This is independent
    # of both the proposed function and the subprocess's reported positions.
    lagged_positions = [0, 0] + [int(later > earlier) for earlier, later in zip(prices[:-2], prices[1:-1])]
    changes = [abs(current - previous) for previous, current in zip(lagged_positions, lagged_positions[1:])]
    returns = [
        position * (current / previous - 1.0) - fee * change
        for previous, current, position, change in zip(prices, prices[1:], lagged_positions[1:], changes)
    ]
    levels = list(itertools.accumulate(returns, lambda equity, value: equity * (1.0 + value), initial=1.0))
    peaks = list(itertools.accumulate(levels, max))
    total = math.prod(1.0 + value for value in returns) - 1.0
    drawdown = min(equity / peak - 1.0 for equity, peak in zip(levels, peaks))
    holdout = math.prod(1.0 + value for value in returns[split["holdout"][0] - 1 :]) - 1.0
    baseline = prices[-1] / prices[0] - 1.0
    supported = total > baseline
    return {
        "schema": "phoenix_synthetic_backtest_result_v1",
        "synthetic_only": True,
        "data_hash": data_hash,
        "config_hash": config_hash,
        "observations": len(prices),
        "seed": 0,
        "split": split,
        "metrics": {
            "total_return": total,
            "max_drawdown": drawdown,
            "turnover": sum(changes),
            "holdout_return": holdout,
        },
        "baseline_return": baseline,
        "hypothesis_supported": supported,
        "research_result": "supported_on_synthetic_sample" if supported else "not_supported_on_synthetic_sample",
    }


def verify_backtest_output(
    actual: Any, data: dict, config: dict, *, data_hash: str, config_hash: str, objective_sha256: str
) -> dict:
    expected = compute_expected(data, config, data_hash=data_hash, config_hash=config_hash)
    mismatches = []

    def observed(value):
        if isinstance(value, float) and not math.isfinite(value):
            return "non_finite"
        if isinstance(value, (dict, list)):
            return "invalid_container"
        if type(value) not in (str, int, float, bool, type(None)):
            return "invalid_type"
        return value[:200] if isinstance(value, str) else value

    def compare(wanted, found, path):
        if isinstance(wanted, dict):
            if not isinstance(found, dict):
                mismatches.append({"field": path, "expected": "object", "observed": observed(found)})
                return
            for key, value in wanted.items():
                compare(value, found.get(key), (path + "." + key).lstrip("."))
            return
        if isinstance(wanted, list):
            if not isinstance(found, list) or len(wanted) != len(found):
                mismatches.append({"field": path, "expected": wanted, "observed": observed(found)})
                return
            for index, value in enumerate(wanted):
                compare(value, found[index], f"{path}[{index}]")
            return
        matches = (
            _finite(found) and math.isclose(wanted, found, rel_tol=RELATIVE_TOLERANCE, abs_tol=ABSOLUTE_TOLERANCE)
            if type(wanted) is float
            else type(wanted) is type(found) and wanted == found
        )
        if not matches:
            mismatches.append({"field": path, "expected": wanted, "observed": observed(found)})

    compare(expected, actual, "")
    try:
        actual_fingerprint = hashlib.sha256(
            json.dumps(actual, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    except (TypeError, ValueError):
        actual_fingerprint = None
    return {
        "schema": ORACLE_SCHEMA,
        "method_id": ORACLE_METHOD,
        "matched": not mismatches,
        "mismatches": mismatches,
        "objective_sha256": objective_sha256,
        "actual_fingerprint": actual_fingerprint,
        "data_hash": data_hash,
        "config_hash": config_hash,
        "method": {
            "adapter_id": "recoverable_sample_v1",
            "signal_lag_periods": 1,
            "warmup_periods": 2,
            "fee_rate": config["fee_per_turnover"],
            "random_seed": 0,
            "train_validation_split": data["split"],
            "parameters_locked": True,
        },
        "expected": expected,
        "tolerance": {"relative": RELATIVE_TOLERANCE, "absolute": ABSOLUTE_TOLERANCE},
    }
