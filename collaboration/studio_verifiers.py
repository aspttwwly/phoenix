"""Universal pluggable verifier engine for Phoenix Research Studio.

Supports domain-agnostic falsification across:
- osc_e2a2b1c_lab: real T-1 causal oscillation strategy verifier with truncation
  causality check, parameter sensitivity check, and 1.5x cost stress.
- network_topology_v1: graph connectivity, latency SLA, N-1 link failure
  survival, security zone isolation, and budget cost verifier.
- math_counterexample_v1: safe-AST boundary & random counterexample hunter.
- learning_rubric_v1: structural cross-domain mastery & transfer rubric verifier.
- external_python_v1: allowlisted SHA-256-bound external Python verifier script
  compatible with `--request request.json --output output.json`.
"""

from __future__ import annotations

import ast
import heapq
import hashlib
import json
import math
import random
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

SCHEMA = "phoenix-studio-verifier/v1"
INVERSE_DEFAULT_OSC_DATA = Path(
    r"D:\AI_APP\Inverse_Designed_Platform\data\osc_integration\osc-research-202608-v2.json"
)
LOT = 100

_SAFE_MATH_FUNCS = {
    "abs": abs,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "log": math.log,
    "log10": math.log10,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "tanh": math.tanh,
    "floor": math.floor,
    "ceil": math.ceil,
    "pow": pow,
}
_SAFE_MATH_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ── Safe AST Evaluator for Math Counterexample Hunter ────────────────


def _safe_eval_expr(expression: str, env: dict[str, float]) -> float:
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 400:
        raise ValueError("表达式为空或超过 400 字符上限。")
    tree = ast.parse(expression, mode="eval")

    def visit(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return float(node.value)
            raise ValueError("表达式仅允许数值常量。")
        if isinstance(node, ast.Name):
            if node.id in env:
                return float(env[node.id])
            if node.id in _SAFE_MATH_CONSTS:
                return float(_SAFE_MATH_CONSTS[node.id])
            raise ValueError(f"未声明变量: {node.id}")
        if isinstance(node, ast.UnaryOp):
            operand = visit(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +operand
            if isinstance(node.op, ast.USub):
                return -operand
            raise ValueError("不支持的一元运算符。")
        if isinstance(node, ast.BinOp):
            left = visit(node.left)
            right = visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Pow):
                if abs(right) > 20:
                    raise ValueError("幂指数超出安全范围 [-20, 20]。")
                return left**right
            raise ValueError("不支持的二元运算符。")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_MATH_FUNCS:
                raise ValueError("调用了不允许的函数。")
            if node.keywords:
                raise ValueError("函数不支持关键字参数。")
            args = [visit(arg) for arg in node.args]
            return float(_SAFE_MATH_FUNCS[node.func.id](*args))
        raise ValueError(f"表达式包含不允许的语法节点: {type(node).__name__}")

    result = visit(tree)
    if not math.isfinite(result):
        raise ValueError("表达式求值结果为非有限数。")
    return result


# ── Verifier 1: Oscillation Strategy Lab (osc_e2a2b1c_lab) ───────────


def _synthetic_osc_dataset() -> dict[str, Any]:
    """Deterministic multi-stock mean-reversion + regime-shift fixture for unit tests."""
    rng = random.Random(20261126)
    days = [f"2026-{(i // 22) + 1:02d}-{(i % 22) + 1:02d}" for i in range(220)]
    symbols: dict[str, Any] = {}
    for s_idx in range(4):
        sym = f"SYN{s_idx + 1:03d}.SZ"
        price = 20.0 + s_idx * 5.0
        bars = []
        for t, d in enumerate(days):
            # Oscillatory waves + temporary downtrend regime in bars 140..170
            regime_drift = -0.004 if 140 <= t <= 170 else 0.0005
            wave = 0.025 * math.sin(t / (4.5 + s_idx * 0.7))
            noise = rng.uniform(-0.012, 0.012)
            ret = regime_drift + wave * 0.25 + noise
            open_p = round(max(2.0, price * (1 + rng.uniform(-0.004, 0.004))), 3)
            close_p = round(max(2.0, open_p * (1 + ret)), 3)
            vol = round(100000 * (1.5 if abs(ret) > 0.015 else 0.75) * (1 + rng.uniform(-0.2, 0.2)), 1)
            amount = round(vol * close_p / 10.0, 2)
            bars.append({"trade_date": d, "open": open_p, "close": close_p, "vol": vol, "amount": amount})
            price = close_p
        symbols[sym] = {
            "bars": bars,
            "baseline_parameters": {
                "n": 18,
                "m": 18,
                "h": 2,
                "u": -0.02,
                "entry": 1.1,
                "a": 0.2,
                "b": 1.2,
                "stop": 1.6,
                "filtered": True,
            },
        }
    return {
        "schema": "osc-research-input/v1",
        "calendar": days,
        "deployment": {"start": days[120], "end": days[-1]},
        "fee": {"commission_rate": 0.00025, "sell_stamp_rate": 0.0005},
        "symbols": symbols,
        "_source": "synthetic_fixture",
    }


_OSC_DATASET_CACHE: dict[tuple[str, float, int], dict[str, Any]] = {}


def _load_osc_dataset(dataset_path: str | Path | None) -> tuple[dict[str, Any], str]:
    target = Path(dataset_path) if dataset_path else INVERSE_DEFAULT_OSC_DATA
    if target.is_file():
        st = target.stat()
        key = (str(target.resolve()), float(st.st_mtime), int(st.st_size))
        cached = _OSC_DATASET_CACHE.get(key)
        if cached is not None:
            return cached, str(target)
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("symbols"), dict) and raw.get("calendar"):
            if len(_OSC_DATASET_CACHE) >= 8:
                _OSC_DATASET_CACHE.clear()
            _OSC_DATASET_CACHE[key] = raw
            return raw, str(target)
    return _synthetic_osc_dataset(), "synthetic_osc_fixture"


def _rolling_mean(values: list[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if window <= 0:
        return out
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= window:
            running -= values[i - window]
        if i >= window - 1:
            out[i] = running / window
    return out


def _rolling_std(values: list[float], window: int) -> list[float | None]:
    means = _rolling_mean(values, window)
    out: list[float | None] = [None] * len(values)
    for i in range(window - 1, len(values)):
        mu = means[i]
        if mu is None:
            continue
        var = sum((values[j] - mu) ** 2 for j in range(i - window + 1, i + 1)) / window
        out[i] = math.sqrt(max(0.0, var))
    return out


def _rolling_mad(values: list[float], window: int) -> list[float | None]:
    means = _rolling_mean(values, window)
    out: list[float | None] = [None] * len(values)
    for i in range(window - 1, len(values)):
        mu = means[i]
        if mu is None:
            continue
        mad = sum(abs(values[j] - mu) for j in range(i - window + 1, i + 1)) / window
        val = mad * 1.4826
        out[i] = val if val > 1e-9 else None
    return out


def _rolling_zscore(values: list[float | None], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if window < 2:
        return out
    for i in range(window - 1, len(values)):
        seg = [v for v in values[i - window + 1 : i + 1] if v is not None]
        if len(seg) < max(5, window // 3):
            continue
        mu = sum(seg) / len(seg)
        var = sum((x - mu) ** 2 for x in seg) / len(seg)
        sd = math.sqrt(max(0.0, var))
        cur = values[i]
        if cur is not None and sd > 1e-9:
            out[i] = (cur - mu) / sd
    return out


def _compute_osc_signals(bars: list[dict[str, Any]], base_params: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Strictly T-1 / current-close causal signal builder for OSC + e2a2b1c variants.

    Uses adj_factor-normalized prices for all technical signals (so ex-dividend/split
    days never create phantom drops or fake stops) while preserving raw open &
    limit/execution status for realistic A-share order execution checks.
    """
    ordered = sorted(bars, key=lambda b: str(b["trade_date"]))
    dates = [str(b["trade_date"]) for b in ordered]
    opens = [float(b["open"]) for b in ordered]
    closes = [float(b["close"]) for b in ordered]
    adjs = [float(b.get("adj_factor") or 1.0) for b in ordered]
    adj_closes = [closes[i] * adjs[i] for i in range(len(ordered))]
    vols = [float(b.get("vol", 0.0) or 0.0) for b in ordered]
    amounts = [float(b.get("amount", 0.0) or 0.0) for b in ordered]
    limit_statuses = [str(b.get("limit_status") or "") for b in ordered]
    open_exec_statuses = [str(b.get("open_execution_status") or "") for b in ordered]
    up_limits = [float(b["up_limit"]) if b.get("up_limit") is not None else None for b in ordered]
    down_limits = [float(b["down_limit"]) if b.get("down_limit") is not None else None for b in ordered]
    n_len = len(ordered)

    n = max(5, min(60, int(spec.get("vwap_window", base_params.get("n", 18)))))
    m = max(5, min(60, int(spec.get("mad_window", base_params.get("m", 18)))))
    h = max(1, min(10, int(spec.get("repair_lag", base_params.get("h", 2)))))
    entry_mult = float(spec.get("entry_mult", base_params.get("entry", 1.1)))
    entry_scale = float(spec.get("entry_scale", 1.0))
    eff_entry = max(0.3, min(3.5, entry_mult * entry_scale))
    stop_mult = float(spec.get("stop_mult", base_params.get("stop", 1.6)))
    tp1_a = float(spec.get("tp1_a", base_params.get("a", 0.2)))
    payoff_r = float(spec.get("payoff_r", 1.5))
    tp2_b = float(spec.get("tp2_b", max(0.4, payoff_r * stop_mult - eff_entry)))
    two_stage = bool(spec.get("two_stage_tp", True))

    ma_trend_win = int(spec.get("trend_ma_window", 20))
    trend_slope_min = float(spec.get("trend_slope_min", -0.02))
    vol_ratio_max = float(spec.get("vol_ratio_max", 1.2))
    use_inflection = bool(spec.get("use_inflection", True))
    z_conv_min = spec.get("z_convergence_min")
    regime_vol_max = spec.get("regime_vol_ratio_max")
    autocorr_max = spec.get("regime_autocorr_max")
    min_drawdown_from_ma = spec.get("min_below_ma_pct")
    hysteresis_down_max = spec.get("hysteresis_down_days_max")
    rank_mode = str(spec.get("rank_mode") or "deviation").strip().lower()
    rank_w_dev = float(spec.get("rank_w_dev", 0.5))
    rank_w_quiet = float(spec.get("rank_w_quiet", 0.3))
    rank_w_repair = float(spec.get("rank_w_repair", 0.2))

    # P1-5: Strictly causal rolling oscillation screener parameters (all default None -> 0 overhead for legacy specs)
    screen_win = max(20, min(180, int(spec.get("screen_window") or 60)))
    er_max = spec.get("er_max")
    vr_max = spec.get("vr_max")
    hurst_max = spec.get("hurst_max")
    cross_rate_min = spec.get("cross_rate_min")
    drift_abs_max = spec.get("drift_abs_max")
    ma_long_win = int(spec.get("ma_long_floor_win") or 0)
    ma_long_slope_min = spec.get("ma_long_slope_min")
    price_above_ma_long_min = spec.get("price_above_ma_long_min")
    need_screen_metrics = any(
        x is not None
        for x in (er_max, vr_max, hurst_max, cross_rate_min, drift_abs_max, spec.get("screen_top_k"))
    ) or rank_mode == "osc_screen_composite"
    need_hurst = hurst_max is not None

    # Compute factor-adjusted VWAP center & MAD scale strictly causally up to index t
    centers: list[float | None] = [None] * n_len
    sum_adj_amt = 0.0
    sum_vol = 0.0
    for i in range(n_len):
        sum_adj_amt += amounts[i] * 10.0 * adjs[i]
        sum_vol += vols[i]
        if i >= n:
            sum_adj_amt -= amounts[i - n] * 10.0 * adjs[i - n]
            sum_vol -= vols[i - n]
        if i >= n - 1 and sum_vol > 1e-9:
            centers[i] = sum_adj_amt / sum_vol

    scales = _rolling_mad(adj_closes, m)
    ma_trend = _rolling_mean(adj_closes, ma_trend_win) if ma_trend_win > 0 else [None] * n_len
    ma_long = _rolling_mean(adj_closes, ma_long_win) if ma_long_win > 0 else [None] * n_len
    ma20 = _rolling_mean(adj_closes, 20)
    vol_ma10 = _rolling_mean(vols, 10)
    rets = [0.0] + [(adj_closes[i] / adj_closes[i - 1] - 1.0) if adj_closes[i - 1] > 0 else 0.0 for i in range(1, n_len)]
    std_short = _rolling_std(rets, 10)
    std_long = _rolling_std(rets, 40)

    # Strictly causal rolling oscillation regime metrics (Kaufman ER, Lo-MacKinlay VR(5), Hurst, MA20 crossing rate)
    er_arr: list[float | None] = [None] * n_len
    vr5_arr: list[float | None] = [None] * n_len
    hurst_arr: list[float | None] = [None] * n_len
    cross_rate_arr: list[float | None] = [None] * n_len
    drift_abs_arr: list[float | None] = [None] * n_len
    osc_score_arr: list[float | None] = [None] * n_len
    if need_screen_metrics:
        abs_step = [0.0] + [abs(adj_closes[i] - adj_closes[i - 1]) for i in range(1, n_len)]
        prefix_abs = [0.0] * (n_len + 1)
        for i in range(n_len):
            prefix_abs[i + 1] = prefix_abs[i] + abs_step[i]
        log_p = [math.log(p) if p > 1e-12 else 0.0 for p in adj_closes]
        log_r1 = [0.0] + [log_p[i] - log_p[i - 1] for i in range(1, n_len)]
        # MA20 sign flips prefix sum
        cross_flag = [0] * n_len
        for i in range(21, n_len):
            if ma20[i] is not None and ma20[i - 1] is not None:
                s0 = adj_closes[i - 1] - ma20[i - 1]
                s1 = adj_closes[i] - ma20[i]
                if (s0 <= 0.0 < s1) or (s0 >= 0.0 > s1):
                    cross_flag[i] = 1
        prefix_cross = [0] * (n_len + 1)
        for i in range(n_len):
            prefix_cross[i + 1] = prefix_cross[i] + cross_flag[i]

        def _seg_var(arr: list[float]) -> float:
            cnt = len(arr)
            if cnt < 4:
                return 0.0
            mu = sum(arr) / cnt
            return sum((x - mu) ** 2 for x in arr) / (cnt - 1)

        log_q = [math.log(1.0), math.log(2.0), math.log(4.0), math.log(8.0)]
        lq_mean = sum(log_q) / 4.0
        lq_den = sum((x - lq_mean) ** 2 for x in log_q)

        for i in range(screen_win, n_len):
            path_len = prefix_abs[i + 1] - prefix_abs[i - screen_win + 1]
            net_move = abs(adj_closes[i] - adj_closes[i - screen_win])
            er_val = (net_move / path_len) if path_len > 1e-12 else 1.0
            er_arr[i] = er_val
            drift_abs_arr[i] = abs(adj_closes[i] / adj_closes[i - screen_win] - 1.0) if adj_closes[i - screen_win] > 1e-12 else 1.0
            cr_val = (prefix_cross[i + 1] - prefix_cross[i - screen_win + 1]) / max(1, screen_win - 1)
            cross_rate_arr[i] = cr_val

            r1_seg = log_r1[i - screen_win + 1 : i + 1]
            v1 = _seg_var(r1_seg)
            if v1 > 1e-12 and i >= screen_win + 4:
                r5_seg = [log_p[k] - log_p[k - 5] for k in range(i - screen_win + 5, i + 1)]
                v5 = _seg_var(r5_seg)
                vr5_val = v5 / (5.0 * v1)
            else:
                vr5_val = 1.0
            vr5_arr[i] = vr5_val

            if need_hurst and v1 > 1e-12 and i >= screen_win + 8:
                vq = [v1]
                for q in (2, 4, 8):
                    rq_seg = [log_p[k] - log_p[k - q] for k in range(i - screen_win + q, i + 1)]
                    vq.append(max(1e-12, _seg_var(rq_seg)))
                lv = [math.log(x) for x in vq]
                lv_mean = sum(lv) / 4.0
                slope = sum((x - lq_mean) * (y - lv_mean) for x, y in zip(log_q, lv)) / lq_den
                hurst_arr[i] = max(0.05, min(0.95, slope * 0.5))

            # Composite causal oscillation score (higher = stronger mean-reverting range behavior)
            osc_score_arr[i] = (1.0 - er_val) * 1.2 + max(-1.0, min(1.0, 1.0 - vr5_val)) * 0.8 + min(1.0, cr_val * 4.0) * 0.6

    devs: list[float | None] = [None] * n_len
    neg_vrs: list[float | None] = [None] * n_len
    mom5s: list[float | None] = [None] * n_len
    above_ma20: list[bool] = [False] * n_len
    down_streak = 0
    down_streaks: list[int] = [0] * n_len

    for i in range(n_len):
        if i > 0 and adj_closes[i] < adj_closes[i - 1]:
            down_streak += 1
        else:
            down_streak = 0
        down_streaks[i] = down_streak
        if ma20[i] is not None and ma20[i] > 0:
            above_ma20[i] = adj_closes[i] >= ma20[i]
        c = centers[i]
        sc = scales[i]
        if c is not None and sc is not None and sc > 1e-9:
            devs[i] = (adj_closes[i] - c) / sc
        if vol_ma10[i] is not None and vol_ma10[i] > 1e-9:
            neg_vrs[i] = -(vols[i] / vol_ma10[i])
        if i >= 5 and adj_closes[i - 5] > 0:
            mom5s[i] = adj_closes[i] / adj_closes[i - 5] - 1.0

    # Causal CORR overlay z-scores (computed when rank_mode uses CORR composite)
    if rank_mode in {"corr_composite", "osc_screen_composite"}:
        z_dev = _rolling_zscore(devs, 126)
        z_quiet = _rolling_zscore(neg_vrs, 126)
        z_mom = _rolling_zscore(mom5s, 126)
    else:
        z_dev = z_quiet = z_mom = [None] * n_len

    entries: list[bool] = [False] * n_len
    scores: list[float] = [0.0] * n_len

    for i in range(n_len):
        c = centers[i]
        sc = scales[i]
        dev = devs[i]
        if c is None or sc is None or sc <= 1e-9 or dev is None:
            continue
        if i < max(n, m, h + 2, ma_trend_win + 5):
            continue
        # Core oversold boundary
        if adj_closes[i] >= c - eff_entry * sc:
            continue
        # Repair filter (h-day repair)
        if adj_closes[i - 1 - h] > 0:
            repair = adj_closes[i - 1] / adj_closes[i - 1 - h] - 1.0
            if repair < float(base_params.get("u", -0.05)):
                continue
        # 2a: Trend guardrail (MA slope not crashing)
        if ma_trend_win > 0 and ma_trend[i] is not None and ma_trend[i - 5] is not None and ma_trend[i - 5] > 0:
            slope = ma_trend[i] / ma_trend[i - 5] - 1.0
            if slope < trend_slope_min:
                continue
        # 2b: Volume contraction guardrail
        if vol_ratio_max > 0 and vol_ma10[i] is not None and vol_ma10[i] > 1e-9:
            vr = vols[i] / vol_ma10[i]
            if vr > vol_ratio_max:
                continue
        # 1c: Inflection (price stabilizing vs previous close)
        if use_inflection and adj_closes[i] < adj_closes[i - 1] * 0.992:
            continue
        # Optional hysteresis anti-knife filter: reject after >= K consecutive down closes
        if hysteresis_down_max is not None and down_streaks[i] > int(hysteresis_down_max):
            continue
        # 2c: Z-score convergence (deviation turning back toward center)
        if z_conv_min is not None:
            prev_dev = devs[i - 1]
            if prev_dev is None or (dev - prev_dev) < float(z_conv_min):
                continue
        # 2d: Volatility regime filter (avoid shock/trend explosion)
        if regime_vol_max is not None:
            if std_short[i] is None or std_long[i] is None or std_long[i] <= 1e-9:
                continue
            if (std_short[i] / std_long[i]) > float(regime_vol_max):
                continue
        # Cross-domain mean-reverting regime check (lag-1 return autocorrelation <= threshold)
        if autocorr_max is not None and i >= 22:
            win_r = rets[i - 20 : i]
            win_prev = rets[i - 21 : i - 1]
            mu1 = sum(win_r) / len(win_r)
            mu0 = sum(win_prev) / len(win_prev)
            cov = sum((a - mu1) * (b - mu0) for a, b in zip(win_r, win_prev))
            v1 = sum((a - mu1) ** 2 for a in win_r)
            v0 = sum((b - mu0) ** 2 for b in win_prev)
            denom = math.sqrt(v1 * v0)
            if denom > 1e-12 and (cov / denom) > float(autocorr_max):
                continue
        if min_drawdown_from_ma is not None and ma_trend[i] is not None and ma_trend[i] > 0:
            if (ma_trend[i] - adj_closes[i]) / ma_trend[i] < float(min_drawdown_from_ma):
                continue
        # P1-5: Strictly causal oscillation regime gates (computed strictly on <= i)
        if er_max is not None:
            if er_arr[i] is None or er_arr[i] > float(er_max):
                continue
        if vr_max is not None:
            if vr5_arr[i] is None or vr5_arr[i] > float(vr_max):
                continue
        if hurst_max is not None:
            if hurst_arr[i] is None or hurst_arr[i] > float(hurst_max):
                continue
        if cross_rate_min is not None:
            if cross_rate_arr[i] is None or cross_rate_arr[i] < float(cross_rate_min):
                continue
        if drift_abs_max is not None:
            if drift_abs_arr[i] is None or drift_abs_arr[i] > float(drift_abs_max):
                continue
        if ma_long_win > 0:
            if ma_long[i] is None or ma_long[i] <= 1e-9:
                continue
            if ma_long_slope_min is not None:
                if i < ma_long_win + 10 or ma_long[i - 10] is None or ma_long[i - 10] <= 1e-9:
                    continue
                if (ma_long[i] / ma_long[i - 10] - 1.0) < float(ma_long_slope_min):
                    continue
            if price_above_ma_long_min is not None:
                if (adj_closes[i] / ma_long[i] - 1.0) < float(price_above_ma_long_min):
                    continue
        entries[i] = True

        # Ranking score (higher = higher priority for free portfolio slots)
        if rank_mode == "osc_screen_composite" and osc_score_arr[i] is not None:
            base_s = (
                -(rank_w_dev * z_dev[i] + rank_w_quiet * z_quiet[i] + rank_w_repair * z_mom[i])
                if (z_dev[i] is not None and z_quiet[i] is not None and z_mom[i] is not None)
                else -dev
            )
            scores[i] = base_s + 0.65 * osc_score_arr[i]
        elif rank_mode == "corr_composite" and z_dev[i] is not None and z_quiet[i] is not None and z_mom[i] is not None:
            # Mirrors osc_overlay_native CORR composite S (lower S = preferred -> negate for higher-is-better)
            corr_s = rank_w_dev * z_dev[i] + rank_w_quiet * z_quiet[i] + rank_w_repair * z_mom[i]
            scores[i] = -corr_s
        elif rank_mode == "low_vol_oversold" and std_short[i] is not None and std_long[i] is not None and std_long[i] > 1e-9:
            scores[i] = (-dev) / max(0.5, std_short[i] / std_long[i])
        elif rank_mode == "z_convergence" and i > 0 and devs[i - 1] is not None:
            scores[i] = (dev - devs[i - 1]) * 2.0 + (-dev) * 0.5
        else:
            scores[i] = -dev  # native baseline: deeper oversold ranked first

    return {
        "dates": dates,
        "open": opens,
        "close": closes,
        "adj": adjs,
        "adj_close": adj_closes,
        "center": centers,
        "scale": scales,
        "above_ma20": above_ma20,
        "limit_status": limit_statuses,
        "open_exec_status": open_exec_statuses,
        "up_limit": up_limits,
        "down_limit": down_limits,
        "entry": entries,
        "score": scores,
        "osc_score": osc_score_arr,
        "a": tp1_a,
        "b": tp2_b,
        "stop": stop_mult,
        "two_stage": two_stage,
    }


def _resolve_eval_window(dataset: dict[str, Any], verifier_cfg: dict[str, Any]) -> tuple[str, str]:
    """Resolve research evaluation window strictly <= 2026-08-31 (never touches sealed 2026-09+)."""
    calendar = dataset["calendar"]
    research_cap = str(dataset.get("research_end") or "2026-08-31")
    hard_cap = min(research_cap, "2026-08-31") if dataset.get("_source") != "synthetic_fixture" else calendar[-1]
    mode = str(verifier_cfg.get("evaluation_mode") or "full_research").strip().lower()
    if mode == "deployment_only" or dataset.get("_source") == "synthetic_fixture":
        start = str(dataset.get("deployment", {}).get("start") or calendar[len(calendar) // 2])
        end = str(dataset.get("deployment", {}).get("end") or calendar[-1])
        return start, min(end, hard_cap)
    configured_start = str(verifier_cfg.get("eval_start") or "2024-08-01")
    configured_end = str(verifier_cfg.get("eval_end") or hard_cap)
    if any(d >= configured_start for d in calendar) and calendar[0] <= configured_start:
        start = configured_start
    else:
        start = str(dataset.get("deployment", {}).get("start") or calendar[len(calendar) // 2])
    end = min(configured_end, hard_cap, calendar[-1])
    return start, end


def _calc_order_qty(
    budget: float,
    price: float,
    quantity_rules: dict[str, Any] | None,
    sym: str,
    *,
    legacy_v1: bool = False,
) -> tuple[int, int]:
    """Compute realistic A-share buy quantity and sell-step respecting board quantity_rules.

    STAR (688xxx): minimum 200 shares, step 1 share above 200 (per SSE STAR rules & dataset quantity_rules).
    Main / ChiNext: minimum 100 shares, step 100 shares.
    legacy_v1=True preserves pre-v2 LOT=100 behavior for already-locked shadow books.
    """
    if price <= 0 or budget <= 0:
        return 0, LOT
    if legacy_v1:
        return int(budget / price / LOT) * LOT, LOT
    qr = quantity_rules or {}
    is_star = str(sym).startswith("688")
    min_qty = int(qr.get("minimum") or qr.get("min_order_qty") or (200 if is_star else LOT))
    step = int(qr.get("step") or (1 if is_star else LOT))
    max_qty = int(qr.get("maximum") or 10_000_000)
    raw = int(budget // price)
    if raw < min_qty:
        return 0, step
    qty = min(max_qty, min_qty + ((raw - min_qty) // max(1, step)) * max(1, step))
    return qty, max(1, step)


def _simulate_osc_portfolio(
    dataset: dict[str, Any],
    spec: dict[str, Any],
    *,
    cost_multiplier: float = 1.0,
    truncate_before: str | None = None,
    eval_start: str | None = None,
    eval_end: str | None = None,
    engine_version: str = "v2",
) -> dict[str, Any]:
    legacy_v1 = str(engine_version or "v2").strip().lower() == "v1"
    calendar = [d for d in dataset["calendar"] if truncate_before is None or d <= truncate_before]
    start = eval_start or str(dataset.get("deployment", {}).get("start") or calendar[len(calendar) // 2])
    end = eval_end or str(dataset.get("deployment", {}).get("end") or calendar[-1])
    if truncate_before is not None and truncate_before < end:
        end = truncate_before
    days = [d for d in calendar if start <= d <= end]
    if not days:
        return {
            "net_pnl": 0.0,
            "net_return": 0.0,
            "max_drawdown": 0.0,
            "closed_trades": 0,
            "win_rate": 0.0,
            "realized_payoff": 0.0,
            "closed_expectancy": 0.0,
            "eval_days": 0,
            "eval_start": start,
            "eval_end": end,
            "top1_symbol": "",
            "top1_profit_share": 0.0,
            "net_pnl_ex_top1": 0.0,
            "blocked_fills": 0,
            "subwindows": [],
            "signal_days": [],
            "trade_pnls": [],
            "daily_equity": [],
            "closed_trade_log": [],
            "open_positions": [],
            "pending_orders": [],
        }

    initial_cash = 200000.0
    max_positions = max(1, min(10, int(spec.get("max_positions", 5))))
    per_pos = initial_cash / max_positions
    fee_rate = float(dataset.get("fee", {}).get("commission_rate", 0.00025)) * cost_multiplier
    stamp = float(dataset.get("fee", {}).get("sell_stamp_rate", 0.0005)) * cost_multiplier
    slippage = float(dataset.get("slippage") or 0.001) * cost_multiplier
    cooldown_days = max(0, min(60, int(spec.get("cooldown_days", 0) or 0)))
    market_breadth_min = spec.get("market_breadth_min")
    screen_top_k = int(spec["screen_top_k"]) if spec.get("screen_top_k") is not None else None

    sig_by_sym: dict[str, dict[str, Any]] = {}
    idx_by_sym: dict[str, dict[str, int]] = {}
    for sym, pack in dataset["symbols"].items():
        bars = pack["bars"]
        if truncate_before is not None:
            bars = [b for b in bars if str(b["trade_date"]) <= truncate_before]
        sig = _compute_osc_signals(bars, pack.get("baseline_parameters") or {}, spec)
        sig_by_sym[sym] = sig
        idx_by_sym[sym] = {d: i for i, d in enumerate(sig["dates"])}

    cash = initial_cash
    holdings: dict[str, dict[str, Any]] = {}
    pending: list[tuple[str, str, str, float, bool]] = []  # (sym, side, sig_date, frac, is_stop)
    closed_trades_log: list[dict[str, Any]] = []
    pnl_by_symbol: dict[str, float] = {}
    cooldown_until_idx: dict[str, int] = {}
    signal_events: list[tuple[str, str]] = []
    daily_equity: list[tuple[str, float]] = []
    peak_equity = initial_cash
    max_dd = 0.0
    blocked_fills = 0

    for day_idx, day in enumerate(days):
        carried_sells: list[tuple[str, str, str, float, bool]] = []
        for sym, side, _sig_date, frac, is_stop in pending:
            sig = sig_by_sym[sym]
            i = idx_by_sym[sym].get(day)
            if i is None:
                if side == "sell":
                    carried_sells.append((sym, side, _sig_date, frac, is_stop))
                continue
            op = sig["open"][i]
            open_exec = sig["open_exec_status"][i]
            lim_status = sig["limit_status"][i]
            up_lim = sig["up_limit"][i]
            down_lim = sig["down_limit"][i]
            # Realistic A-share open execution blocking (UNKNOWN/SUSPENDED or limit lock)
            if open_exec and open_exec != "NORMAL":
                blocked_fills += 1
                if side == "sell":
                    carried_sells.append((sym, side, _sig_date, frac, is_stop))
                continue
            if op <= 0:
                if side == "sell":
                    carried_sells.append((sym, side, _sig_date, frac, is_stop))
                continue
            if side == "buy":
                if lim_status == "LIMITED" and up_lim is not None and op >= up_lim - 1e-6:
                    blocked_fills += 1
                    continue
                price = round(op * (1 + slippage), 4)
                qrules = (dataset["symbols"].get(sym) or {}).get("quantity_rules")
                qty, qty_step = _calc_order_qty(per_pos, price, qrules, sym, legacy_v1=legacy_v1)
                if qty <= 0:
                    continue
                notional = qty * price
                fee = max(5.0 * cost_multiplier, notional * fee_rate)
                if notional + fee > cash:
                    continue
                cash -= notional + fee
                entry_adj = sig["adj"][i] if sig["adj"][i] > 0 else 1.0
                # Convert adjusted center/scale into entry-day price space
                c_adj = sig["center"][i]
                sc_adj = sig["scale"][i]
                c_entry = (c_adj / entry_adj) if c_adj is not None else price
                sc_entry = (sc_adj / entry_adj) if sc_adj is not None else (price * 0.03)
                leg1_qty = ((qty // 2) // qty_step) * qty_step if sig["two_stage"] else 0
                holdings[sym] = {
                    "qty": qty,
                    "step": qty_step,
                    "entry": price,
                    "last_eff": price,
                    "entry_adj": entry_adj,
                    "buy_fee": fee,
                    "realized": 0.0,
                    "leg1": leg1_qty,
                    "sold1": False,
                    "stop": price - sig["stop"] * sc_entry,
                    "tp1": c_entry - sig["a"] * sc_entry,
                    "tp2": c_entry + sig["b"] * sc_entry,
                }
            else:
                hld = holdings.get(sym)
                if not hld:
                    continue
                if lim_status == "LIMITED" and down_lim is not None and op <= down_lim + 1e-6:
                    blocked_fills += 1
                    carried_sells.append((sym, side, _sig_date, frac, is_stop))
                    continue
                cur_adj = sig["adj"][i] if sig["adj"][i] > 0 else hld["entry_adj"]
                eff_op = op * (cur_adj / hld["entry_adj"])
                price = round(eff_op * (1 - slippage), 4)
                if frac >= 1.0:
                    qty = hld["qty"]
                else:
                    sell_step = max(1, int(hld.get("step") or LOT))
                    qty = (min(int(frac), hld["qty"]) // sell_step) * sell_step
                if qty <= 0:
                    continue
                notional = qty * price
                fee = max(5.0 * cost_multiplier, notional * fee_rate) + notional * stamp
                cash += notional - fee
                leg_pnl = (price - hld["entry"]) * qty - fee
                hld["realized"] += leg_pnl
                hld["qty"] -= qty
                if hld["qty"] <= 0:
                    total_trade_pnl = hld["realized"] - hld["buy_fee"]
                    closed_trades_log.append({"day": day, "symbol": sym, "pnl": total_trade_pnl, "is_stop": is_stop})
                    pnl_by_symbol[sym] = pnl_by_symbol.get(sym, 0.0) + total_trade_pnl
                    if is_stop and cooldown_days > 0:
                        cooldown_until_idx[sym] = day_idx + cooldown_days
                    del holdings[sym]
        pending = carried_sells

        equity = cash
        pending_sell_syms = {item[0] for item in pending if item[1] == "sell"}
        for sym, hld in holdings.items():
            sig = sig_by_sym[sym]
            i = idx_by_sym[sym].get(day)
            if i is not None:
                cur_adj = sig["adj"][i] if sig["adj"][i] > 0 else hld["entry_adj"]
                c_eff = sig["close"][i] * (cur_adj / hld["entry_adj"])
                hld["last_eff"] = c_eff
            else:
                c_eff = hld["entry"] if legacy_v1 else hld.get("last_eff", hld["entry"])
            equity += hld["qty"] * c_eff
            if i is not None and sym not in pending_sell_syms:
                if c_eff <= hld["stop"]:
                    pending.append((sym, "sell", day, 1.0, True))
                elif c_eff >= hld["tp2"]:
                    pending.append((sym, "sell", day, 1.0, False))
                elif sig["two_stage"] and (not hld["sold1"]) and hld["leg1"] > 0 and c_eff >= hld["tp1"]:
                    hld["sold1"] = True
                    pending.append((sym, "sell", day, float(hld["leg1"]), False))

        daily_equity.append((day, equity))
        if equity > peak_equity:
            peak_equity = equity
        dd = (peak_equity - equity) / peak_equity if peak_equity > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

        # Optional strictly causal cross-sectional market breadth gate
        breadth_ok = True
        if market_breadth_min is not None:
            active_syms = 0
            above_syms = 0
            for sym, sig in sig_by_sym.items():
                i = idx_by_sym[sym].get(day)
                if i is not None:
                    active_syms += 1
                    if sig["above_ma20"][i]:
                        above_syms += 1
            breadth = (above_syms / active_syms) if active_syms else 0.0
            breadth_ok = breadth >= float(market_breadth_min)

        # Optional strictly causal cross-sectional dynamic oscillation top-K pool screen (T-1)
        allowed_syms: set[str] | None = None
        if screen_top_k is not None and screen_top_k > 0:
            ranked_osc: list[tuple[float, str]] = []
            for sym, sig in sig_by_sym.items():
                i = idx_by_sym[sym].get(day)
                if i is not None:
                    osc_v = sig["osc_score"][i]
                    if osc_v is not None:
                        ranked_osc.append((osc_v, sym))
            ranked_osc.sort(key=lambda item: (-item[0], item[1]))
            allowed_syms = {sym for _, sym in ranked_osc[:screen_top_k]}

        cands = []
        if breadth_ok:
            for sym, sig in sig_by_sym.items():
                if sym in holdings:
                    continue
                if allowed_syms is not None and sym not in allowed_syms:
                    continue
                if cooldown_until_idx.get(sym, -1) > day_idx:
                    continue
                i = idx_by_sym[sym].get(day)
                if i is not None and sig["entry"][i]:
                    signal_events.append((day, sym))
                    cands.append((sym, sig["score"][i]))
        free = max_positions - len(holdings)
        if free > 0 and cands:
            cands.sort(key=lambda item: (-item[1], item[0]))
            for sym, _ in cands[:free]:
                pending.append((sym, "buy", day, 1.0, False))

    final_equity = cash
    open_positions: list[dict[str, Any]] = []
    for sym, hld in holdings.items():
        sig = sig_by_sym[sym]
        last_i = idx_by_sym[sym].get(days[-1])
        if last_i is not None:
            cur_adj = sig["adj"][last_i] if sig["adj"][last_i] > 0 else hld["entry_adj"]
            last_eff = sig["close"][last_i] * (cur_adj / hld["entry_adj"])
        else:
            last_eff = hld["entry"] if legacy_v1 else hld.get("last_eff", hld["entry"])
        unrealized = (last_eff - hld["entry"]) * hld["qty"] - hld["buy_fee"] + hld["realized"]
        pnl_by_symbol[sym] = pnl_by_symbol.get(sym, 0.0) + unrealized
        final_equity += hld["qty"] * last_eff
        open_positions.append(
            {
                "symbol": sym,
                "qty": hld["qty"],
                "entry": _round(hld["entry"], 4),
                "mark": _round(last_eff, 4),
                "stop": _round(hld["stop"], 4),
                "tp1": _round(hld["tp1"], 4),
                "tp2": _round(hld["tp2"], 4),
                "tp1_done": bool(hld["sold1"]),
                "unrealized_pnl": _round(unrealized, 2),
            }
        )
    pending_orders = [
        {"symbol": sym, "side": side, "signal_day": sig_day, "qty": ("all" if frac >= 1.0 else int(frac)), "is_stop": bool(is_stop)}
        for sym, side, sig_day, frac, is_stop in pending
    ]

    closed_pnls = [t["pnl"] for t in closed_trades_log]
    wins = [p for p in closed_pnls if p > 0]
    losses = [abs(p) for p in closed_pnls if p <= 0]
    closed_count = len(closed_pnls)
    win_rate = (len(wins) / closed_count) if closed_count else 0.0
    avg_win = (sum(wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 1e-9 else (2.0 if avg_win > 0 else 0.0)
    expectancy = (sum(closed_pnls) / closed_count) if closed_count else 0.0
    net_pnl = final_equity - initial_cash

    # Single-stock concentration metrics
    pos_sym_items = sorted(((s, v) for s, v in pnl_by_symbol.items() if v > 0), key=lambda x: x[1], reverse=True)
    total_pos_profit = sum(v for _, v in pos_sym_items)
    top1_symbol = pos_sym_items[0][0] if pos_sym_items else ""
    top1_profit = pos_sym_items[0][1] if pos_sym_items else 0.0
    top1_share = (top1_profit / total_pos_profit) if total_pos_profit > 1e-9 else 0.0
    net_pnl_ex_top1 = net_pnl - top1_profit

    # Chronological multi-regime sub-window diagnostics (4 sub-windows when >= 80 days)
    num_windows = 4 if len(days) >= 80 else (2 if len(days) >= 20 else 1)
    subwindows: list[dict[str, Any]] = []
    eq_by_day = dict(daily_equity)
    prev_end_eq = initial_cash
    for w_idx in range(num_windows):
        lo = (w_idx * len(days)) // num_windows
        hi = ((w_idx + 1) * len(days)) // num_windows - 1
        if hi < lo:
            continue
        w_start, w_end = days[lo], days[hi]
        end_eq = eq_by_day.get(w_end, prev_end_eq)
        w_pnl = end_eq - prev_end_eq
        prev_end_eq = end_eq
        w_trades = [t["pnl"] for t in closed_trades_log if w_start <= t["day"] <= w_end]
        w_wins = sum(1 for p in w_trades if p > 0)
        subwindows.append(
            {
                "id": f"W{w_idx + 1}",
                "period": f"{w_start}..{w_end}",
                "net_pnl": _round(w_pnl, 2),
                "closed_trades": len(w_trades),
                "win_rate": _round(w_wins / len(w_trades), 4) if w_trades else 0.0,
            }
        )

    return {
        "net_pnl": _round(net_pnl, 2),
        "net_return": _round(net_pnl / initial_cash, 4),
        "max_drawdown": _round(max_dd, 4),
        "closed_trades": closed_count,
        "win_rate": _round(win_rate, 4),
        "realized_payoff": _round(payoff, 4),
        "closed_expectancy": _round(expectancy, 2),
        "eval_days": len(days),
        "eval_start": days[0],
        "eval_end": days[-1],
        "top1_symbol": top1_symbol,
        "top1_profit_share": _round(top1_share, 4),
        "net_pnl_ex_top1": _round(net_pnl_ex_top1, 2),
        "blocked_fills": blocked_fills,
        "subwindows": subwindows,
        "signal_days": signal_events,
        "trade_pnls": [_round(p, 2) for p in closed_pnls],
        "daily_equity": [(d, _round(e, 2)) for d, e in daily_equity],
        "closed_trade_log": [
            {"day": t["day"], "symbol": t["symbol"], "pnl": _round(t["pnl"], 2), "is_stop": bool(t["is_stop"])} for t in closed_trades_log
        ],
        "open_positions": open_positions,
        "pending_orders": pending_orders,
    }


def _trade_t_stat(pnls: list[float]) -> float | None:
    n = len(pnls)
    if n < 3:
        return None
    mu = sum(pnls) / n
    var = sum((p - mu) ** 2 for p in pnls) / (n - 1)
    sd = math.sqrt(max(0.0, var))
    return _round(mu / (sd / math.sqrt(n)), 3) if sd > 1e-9 else None


def _osc_out_of_fit_validation(
    verifier_cfg: dict[str, Any],
    baseline_spec: dict[str, Any],
    cand_spec: dict[str, Any],
    max_dd_limit: float,
) -> dict[str, Any] | None:
    """v3: replay baseline & candidate on a window *before* the baseline parameter fit window.

    The per-symbol baseline parameters of the fixed 13-symbol pool were fitted on
    2025-04-23..2026-11-12, so only earlier history is out-of-fit for them.  The window is
    hard-capped below the fit start and at 2026-08-31 (sealed data never enters).
    """
    oos_cfg = verifier_cfg.get("oos_validation") or {}
    if not oos_cfg.get("dataset_path"):
        return None
    dataset, source_label = _load_osc_dataset(oos_cfg.get("dataset_path"))
    if dataset.get("_source") == "synthetic_fixture":
        return {"status": "unavailable", "reason": "扩展数据集不可用"}
    fit_start = str(
        oos_cfg.get("fit_start") or (dataset.get("baseline_fit_window") or {}).get("start") or "2025-04-23"
    )
    start, end = _resolve_eval_window(
        dataset, {"eval_start": oos_cfg.get("eval_start") or "2020-09-01", "eval_end": oos_cfg.get("eval_end") or fit_start}
    )
    if end >= fit_start:
        prior = [d for d in dataset["calendar"] if d < fit_start]
        end = prior[-1] if prior else start
    base = _simulate_osc_portfolio(dataset, baseline_spec, cost_multiplier=1.0, eval_start=start, eval_end=end)
    cand = _simulate_osc_portfolio(dataset, cand_spec, cost_multiplier=1.0, eval_start=start, eval_end=end)
    stress = _simulate_osc_portfolio(dataset, cand_spec, cost_multiplier=1.5, eval_start=start, eval_end=end)
    subs = [
        {**cw, "baseline_net_pnl": bw["net_pnl"], "beat_baseline": (cw["net_pnl"] or 0.0) > (bw["net_pnl"] or 0.0)}
        for cw, bw in zip(cand["subwindows"], base["subwindows"])
    ]
    pos_subs = sum(1 for w in subs if (w["net_pnl"] or 0.0) > 0.0)
    min_pos = int(oos_cfg.get("min_positive_subwindows", 2))
    max_top1 = float(oos_cfg.get("max_top1_profit_share", 0.55))
    passed = (
        (stress["net_pnl"] or 0.0) > 0.0
        and (cand["closed_expectancy"] or 0.0) > 0.0
        and (cand["net_pnl"] or 0.0) > (base["net_pnl"] or 0.0)
        and (cand["max_drawdown"] or 0.0) <= max_dd_limit
        and pos_subs >= min_pos
        and (cand["top1_profit_share"] or 0.0) <= max_top1
        and (cand["net_pnl_ex_top1"] or 0.0) > 0.0
    )
    return {
        "status": "ok",
        "label": str(oos_cfg.get("label") or "拟合窗外复核"),
        "data_source": source_label,
        "window": f"{cand['eval_start']}..{cand['eval_end']}",
        "eval_days": cand["eval_days"],
        "fit_window_start": fit_start,
        "passed": bool(passed),
        "net_pnl": cand["net_pnl"],
        "stress_1_5x_net_pnl": stress["net_pnl"],
        "closed_trades": cand["closed_trades"],
        "win_rate": cand["win_rate"],
        "realized_payoff": cand["realized_payoff"],
        "closed_expectancy": cand["closed_expectancy"],
        "max_drawdown": cand["max_drawdown"],
        "top1_profit_share": cand["top1_profit_share"],
        "net_pnl_ex_top1": cand["net_pnl_ex_top1"],
        "trade_t_stat": _trade_t_stat(cand["trade_pnls"]),
        "positive_subwindows": pos_subs,
        "baseline_net_pnl": base["net_pnl"],
        "baseline_closed_trades": base["closed_trades"],
        "baseline_closed_expectancy": base["closed_expectancy"],
        "subwindows": subs,
    }


def verify_osc_e2a2b1c(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Run paired baseline vs candidate replay + causality/sensitivity/multi-regime/concentration checks."""
    verifier_cfg = contract.get("verifier_config") or {}
    dataset, source_label = _load_osc_dataset(verifier_cfg.get("dataset_path"))
    eval_start, eval_end = _resolve_eval_window(dataset, verifier_cfg)
    is_full_research = dataset.get("_source") != "synthetic_fixture" and eval_start <= "2025-06-01"

    baseline_spec = dict(
        verifier_cfg.get("baseline_spec")
        or {
            "entry_scale": 1.0,
            "payoff_r": 1.5,
            "trend_ma_window": 20,
            "trend_slope_min": -0.02,
            "vol_ratio_max": 1.2,
            "use_inflection": True,
            "two_stage_tp": True,
            "max_positions": 5,
            "rank_mode": "deviation",
        }
    )
    cand_spec = {**baseline_spec, **(candidate_spec or {})}

    enforce_two_stage = bool(verifier_cfg.get("require_two_stage_tp", True))
    base_res = _simulate_osc_portfolio(
        dataset, baseline_spec, cost_multiplier=1.0, eval_start=eval_start, eval_end=eval_end
    )
    base_stress_res = _simulate_osc_portfolio(
        dataset, baseline_spec, cost_multiplier=1.5, eval_start=eval_start, eval_end=eval_end
    )
    cand_res = _simulate_osc_portfolio(
        dataset, cand_spec, cost_multiplier=1.0, eval_start=eval_start, eval_end=eval_end
    )
    stress_res = _simulate_osc_portfolio(
        dataset, cand_spec, cost_multiplier=1.5, eval_start=eval_start, eval_end=eval_end
    )

    # Witness 1: Causality truncation check (midpoint prefix signals must match full run prefix)
    deploy_days = [d for d in dataset["calendar"] if eval_start <= d <= eval_end]
    mid_day = deploy_days[len(deploy_days) // 2] if len(deploy_days) >= 4 else deploy_days[-1]
    trunc_res = _simulate_osc_portfolio(
        dataset, cand_spec, cost_multiplier=1.0, truncate_before=mid_day, eval_start=eval_start, eval_end=eval_end
    )
    full_prefix_signals = [item for item in cand_res["signal_days"] if item[0] <= mid_day]
    causality_ok = full_prefix_signals == trunc_res["signal_days"]

    # Witness 2: Sensitivity guard (modifying entry_scale must alter signals — no hardcoded bypass)
    perturbed = _simulate_osc_portfolio(
        dataset,
        {**cand_spec, "entry_scale": float(cand_spec.get("entry_scale", 1.0)) * 2.5},
        cost_multiplier=1.0,
        eval_start=eval_start,
        eval_end=eval_end,
    )
    sensitivity_ok = (len(cand_res["signal_days"]) == 0) or (perturbed["signal_days"] != cand_res["signal_days"])

    # Witness 3: Two-stage constraint check
    two_stage_ok = (not enforce_two_stage) or bool(cand_spec.get("two_stage_tp", True))

    # Multi-regime subwindow comparison
    base_subs = base_res.get("subwindows") or []
    cand_subs = cand_res.get("subwindows") or []
    pos_subs = sum(1 for w in cand_subs if (w.get("net_pnl") or 0.0) > 0.0)
    beat_subs = sum(
        1
        for cw, bw in zip(cand_subs, base_subs)
        if (cw.get("net_pnl") or 0.0) > (bw.get("net_pnl") or 0.0)
    )
    worst_sub_pnl = min((w.get("net_pnl") or 0.0 for w in cand_subs), default=0.0)
    sub_count = len(cand_subs)

    gates_cfg = contract.get("gates") or {}
    default_min_trades = 25 if is_full_research else 3
    min_trades = int(gates_cfg.get("min_closed_trades", default_min_trades))
    if is_full_research and "min_closed_trades" in gates_cfg and int(gates_cfg["min_closed_trades"]) < 10 and verifier_cfg.get("evaluation_mode") != "deployment_only":
        # Upgrade legacy small-window quests (3 trades) cleanly to full-research statistical floor
        min_trades = max(default_min_trades, int(gates_cfg["min_closed_trades"]))
    min_expectancy = float(gates_cfg.get("min_closed_expectancy", 0.0))
    min_win_rate = float(gates_cfg.get("min_win_rate", 0.50 if is_full_research else 0.45))
    max_dd_limit = float(gates_cfg.get("max_drawdown", 0.12))
    min_pos_subs = int(gates_cfg.get("min_positive_subwindows", 3 if sub_count >= 4 else 1))
    max_top1_share = float(gates_cfg.get("max_top1_profit_share", 0.55 if is_full_research else 1.0))

    net_delta = _round((cand_res["net_pnl"] or 0.0) - (base_res["net_pnl"] or 0.0), 2)
    exp_delta = _round((cand_res["closed_expectancy"] or 0.0) - (base_res["closed_expectancy"] or 0.0), 2)
    win_delta = _round((cand_res["win_rate"] or 0.0) - (base_res["win_rate"] or 0.0), 4)
    stress_delta = _round((stress_res["net_pnl"] or 0.0) - (base_stress_res["net_pnl"] or 0.0), 2)
    stress_ok = (
        ((stress_res["net_pnl"] or 0.0) > 0.0 and (stress_delta or 0.0) >= -200.0)
        if is_full_research
        else ((stress_res["net_pnl"] or 0.0) >= (base_res["net_pnl"] or 0.0) - 500.0)
    )

    checks = [
        {"name": "因果截断检验 (T-1)", "passed": causality_ok, "detail": f"截断日 {mid_day} 信号完全一致（{cand_res['eval_days']} 交易日）" if causality_ok else "检测到未来函数泄漏"},
        {"name": "参数敏感性防错", "passed": sensitivity_ok, "detail": f"非静态硬编码响应（阻断异常/涨跌停 {cand_res['blocked_fills']} 次）" if sensitivity_ok else "改变入场阈值未影响信号"},
        {"name": "两段止盈硬约束", "passed": two_stage_ok, "detail": "保留两段止盈" if two_stage_ok else "违反契约：禁用了两段止盈"},
        {"name": "1.5x 成本压力", "passed": stress_ok, "detail": f"1.5x 成本净利 {stress_res['net_pnl']}（相对基线 {stress_delta:+.2f}）"},
    ]
    gates = [
        {"name": "样本平仓数", "passed": cand_res["closed_trades"] >= min_trades, "actual": cand_res["closed_trades"], "threshold": f">= {min_trades}"},
        {"name": "已平仓单笔期望", "passed": (cand_res["closed_expectancy"] or 0.0) > min_expectancy, "actual": cand_res["closed_expectancy"], "threshold": f"> {min_expectancy}"},
        {"name": "胜率门槛", "passed": (cand_res["win_rate"] or 0.0) >= min_win_rate, "actual": cand_res["win_rate"], "threshold": f">= {min_win_rate}"},
        {"name": "最大回撤上限", "passed": (cand_res["max_drawdown"] or 0.0) <= max_dd_limit, "actual": cand_res["max_drawdown"], "threshold": f"<= {max_dd_limit}"},
        {"name": "相对基线增量", "passed": (net_delta or 0.0) > 0 and (exp_delta or 0.0) > 0 if is_full_research else ((net_delta or 0.0) > 0 or (exp_delta or 0.0) > 0), "actual": f"Δ净利 {net_delta} / Δ期望 {exp_delta}", "threshold": "Δ净利>0 且 Δ期望>0" if is_full_research else "> 0"},
    ]
    if is_full_research:
        gates.append(
            {
                "name": "多周期子窗稳健",
                "passed": pos_subs >= min_pos_subs and beat_subs >= 2,
                "actual": f"盈利 {pos_subs}/{sub_count} · 胜基线 {beat_subs}/{sub_count}",
                "threshold": f"盈利>={min_pos_subs}/{sub_count} 且胜基线>=2",
            }
        )
        gates.append(
            {
                "name": "单股集中度护栏",
                "passed": (cand_res["top1_profit_share"] or 0.0) <= max_top1_share and (cand_res["net_pnl_ex_top1"] or 0.0) > 0.0,
                "actual": f"Top1 {round((cand_res['top1_profit_share'] or 0.0) * 100, 1)}% · 剔除后 {cand_res['net_pnl_ex_top1']}",
                "threshold": f"<={int(max_top1_share * 100)}% 且剔除后>0",
            }
        )

    witness_ok = causality_ok and sensitivity_ok and two_stage_ok

    # Optional v3: out-of-fit (pre-baseline-fit) validation on an extended dataset
    oos_block = _osc_out_of_fit_validation(verifier_cfg, baseline_spec, cand_spec, max_dd_limit) if is_full_research else None
    if oos_block and oos_block.get("status") == "ok":
        gates.append(
            {
                "name": "拟合窗外复核",
                "passed": bool(oos_block["passed"]),
                "actual": (
                    f"{oos_block['window']} · 1.5x {oos_block['stress_1_5x_net_pnl']:+.0f} · 期望 {oos_block['closed_expectancy']} · "
                    f"盈利子窗 {oos_block['positive_subwindows']}/{len(oos_block['subwindows'])} · 基线 {oos_block['baseline_net_pnl']:+.0f}"
                ),
                "threshold": "1.5x净利>0、期望>0、胜基线、回撤达标、盈利子窗>=2/4、Top1<=55%且剔除后>0",
            }
        )

    # Optional Three-Pool Protocol Holdout Validation (for multi-pool quests such as B2 causal screener)
    holdout_cfg = verifier_cfg.get("holdout_validation") or {}
    holdout_block: dict[str, Any] | None = None
    if is_full_research and holdout_cfg.get("dataset_path"):
        ho_ds, ho_src = _load_osc_dataset(holdout_cfg.get("dataset_path"))
        if ho_ds.get("_source") != "synthetic_fixture":
            ho_s = str(holdout_cfg.get("eval_start") or "2020-09-01")
            ho_e = str(holdout_cfg.get("eval_end") or "2026-08-31")
            ho_base = _simulate_osc_portfolio(ho_ds, baseline_spec, cost_multiplier=1.5, eval_start=ho_s, eval_end=ho_e)
            ho_full = _simulate_osc_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start=ho_s, eval_end=ho_e)
            ho_oos = _simulate_osc_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start="2020-09-01", eval_end="2024-07-31")
            ho_main = _simulate_osc_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start="2024-08-01", eval_end="2026-08-31")
            ho_max_dd = float(holdout_cfg.get("max_drawdown", max_dd_limit))
            ho_min_trades = int(holdout_cfg.get("min_closed_trades", min_trades))
            ho_passed = (
                (ho_full["net_pnl"] or 0.0) > 0.0
                and (ho_full["closed_trades"] or 0) >= ho_min_trades
                and (ho_full["max_drawdown"] or 0.0) <= ho_max_dd
                and (ho_full["net_pnl_ex_top1"] or 0.0) > 0.0
                and (ho_main["net_pnl"] or 0.0) > 0.0
                and (ho_oos["net_pnl"] or 0.0) > 0.0
            )
            holdout_block = {
                "status": "ok",
                "pool_role": "validation_holdout",
                "label": str(holdout_cfg.get("label") or "独立验证池盲测（三池协议 · 0重叠60股）"),
                "data_source": ho_src,
                "window": f"{ho_full['eval_start']}..{ho_full['eval_end']}",
                "passed": bool(ho_passed),
                "stress_1_5x_net_pnl": ho_full["net_pnl"],
                "max_drawdown": ho_full["max_drawdown"],
                "closed_trades": ho_full["closed_trades"],
                "win_rate": ho_full["win_rate"],
                "realized_payoff": ho_full["realized_payoff"],
                "closed_expectancy": ho_full["closed_expectancy"],
                "top1_profit_share": ho_full["top1_profit_share"],
                "net_pnl_ex_top1": ho_full["net_pnl_ex_top1"],
                "baseline_1_5x_net_pnl": ho_base["net_pnl"],
                "oos_20_24_1_5x": ho_oos["net_pnl"],
                "oos_20_24_dd": ho_oos["max_drawdown"],
                "main_24_26_1_5x": ho_main["net_pnl"],
                "main_24_26_dd": ho_main["max_drawdown"],
            }
            gates.append(
                {
                    "name": "独立验证池盲测 (三池协议 · 0重叠60股)",
                    "passed": bool(ho_passed),
                    "actual": (
                        f"6年1.5x {ho_full['net_pnl']:+.0f} · DD {ho_full['max_drawdown']*100:.1f}% · "
                        f"20-24 {ho_oos['net_pnl']:+.0f} · 24-26 {ho_main['net_pnl']:+.0f} · 剔Top1 {ho_full['net_pnl_ex_top1']:+.0f}"
                    ),
                    "threshold": f"6年>0, 20-24>0, 24-26>0, 笔数>={ho_min_trades}, DD<={ho_max_dd*100:.0f}%, 剔Top1>0",
                }
            )

    gates_passed = all(g["passed"] for g in gates) and stress_ok
    if not witness_ok:
        verdict = "FAIL_CLOSED"
    elif gates_passed:
        verdict = "GO"
    elif (net_delta or 0.0) > 0 or (exp_delta or 0.0) > 0 or (holdout_block and (holdout_block["stress_1_5x_net_pnl"] or 0.0) > 0.0):
        verdict = "RE_ESTIMATE"
    else:
        verdict = "NO_EFFECT"

    score = round(
        (cand_res["closed_expectancy"] or 0.0) * 0.04
        + (cand_res["win_rate"] or 0.0) * 40.0
        + (cand_res["realized_payoff"] or 0.0) * 15.0
        + ((net_delta or 0.0) / 1000.0)
        + (beat_subs * 4.0)
        - ((cand_res["max_drawdown"] or 0.0) * 100.0)
        - (max(0.0, (cand_res["top1_profit_share"] or 0.0) - max_top1_share) * 50.0)
        - (0.0 if witness_ok else 100.0),
        3,
    )
    if oos_block and oos_block.get("status") == "ok":
        score = round(score + max(-20.0, min(20.0, (oos_block["stress_1_5x_net_pnl"] or 0.0) / 1000.0)), 3)
    if holdout_block and holdout_block.get("status") == "ok":
        score = round(score + max(-25.0, min(25.0, (holdout_block["stress_1_5x_net_pnl"] or 0.0) / 1500.0)), 3)
    failure_reasons = [c["detail"] for c in checks if not c["passed"]] + [
        f"{g['name']}未达标（实测 {g['actual']}，要求 {g['threshold']}）" for g in gates if not g["passed"]
    ]
    skip_keys = {"signal_days", "subwindows", "eval_start", "eval_end", "top1_symbol", "trade_pnls", "daily_equity", "closed_trade_log", "open_positions", "pending_orders"}
    base_metrics = {k: v for k, v in base_res.items() if k not in skip_keys}
    base_metrics["stress_1_5x_net_pnl"] = base_stress_res["net_pnl"]
    base_metrics["positive_subwindows"] = sum(1 for w in base_subs if (w.get("net_pnl") or 0.0) > 0.0)
    cand_metrics = {k: v for k, v in cand_res.items() if k not in skip_keys}
    cand_metrics["stress_1_5x_net_pnl"] = stress_res["net_pnl"]
    cand_metrics["positive_subwindows"] = pos_subs
    cand_metrics["beat_baseline_subwindows"] = beat_subs
    cand_metrics["worst_subwindow_pnl"] = _round(worst_sub_pnl, 2)

    subwindow_summary = " | ".join(
        f"{cw['id']}({cw['period'][:7]}): {cw['net_pnl']:+.0f} vs 基线 {bw['net_pnl']:+.0f}"
        for cw, bw in zip(cand_subs, base_subs)
    )

    oos_ok = bool(oos_block and oos_block.get("status") == "ok")
    oos_note = (
        f"拟合窗外复核{'通过' if oos_block['passed'] else '未通过'}。" if oos_ok else ""
    )
    ho_note = (
        f" 独立验证池6年 {holdout_block['stress_1_5x_net_pnl']:+.0f}（{'通过' if holdout_block['passed'] else '未达标'}）。"
        if (holdout_block and holdout_block.get("status") == "ok")
        else ""
    )
    from .strategy_factory import equity_to_daily_returns

    osc_eq = stress_res.get("daily_equity") or cand_res.get("daily_equity") or []
    return {
        "schema": SCHEMA,
        "verifier_id": "osc_e2a2b1c_lab",
        "yardstick_version": ("v4_three_pool" if holdout_block else ("v3_fit_aware" if oos_ok else "v2_multi_regime_25m")) if is_full_research else "v1_compact",
        "data_source": source_label,
        "eval_window": f"{cand_res['eval_start']}..{cand_res['eval_end']} ({cand_res['eval_days']} 交易日)",
        "passed": verdict == "GO",
        "verdict": verdict,
        "score": score,
        "summary": (
            f"[{cand_res['eval_start']}..{cand_res['eval_end']} · {cand_res['closed_trades']} 笔] "
            f"判定 {verdict}：胜率 {cand_res['win_rate'] * 100:.1f}%、盈亏比 {cand_res['realized_payoff']:.2f}、"
            f"期望 {cand_res['closed_expectancy']}、Δ净利 {net_delta:+.2f}、"
            f"子窗盈利 {pos_subs}/{sub_count}（胜基线 {beat_subs}/{sub_count}）、"
            f"Top1集中度 {cand_res['top1_profit_share'] * 100:.1f}%。{oos_note}{ho_note}"
        ),
        "oos_validation": oos_block,
        "holdout_validation": holdout_block,
        "checks": checks,
        "gates": gates,
        "metrics": cand_metrics,
        "baseline_metrics": base_metrics,
        "increment": {
            "net_pnl": net_delta,
            "closed_expectancy": exp_delta,
            "win_rate": win_delta,
            "stress_1_5x_net_pnl": stress_delta,
        },
        "daily_returns": equity_to_daily_returns(osc_eq),
        "subwindows": [
            {**cw, "baseline_net_pnl": bw["net_pnl"], "beat_baseline": (cw["net_pnl"] or 0.0) > (bw["net_pnl"] or 0.0)}
            for cw, bw in zip(cand_subs, base_subs)
        ],
        "subwindow_summary": subwindow_summary,
        "top1_symbol": cand_res["top1_symbol"],
        "failure_reasons": failure_reasons,
    }


# ── Verifier 2: Network Topology Inverse Design (network_topology_v1) ─


def _shortest_path_latency(adj: dict[str, list[tuple[str, float]]], start: str, goal: str) -> float | None:
    if start == goal:
        return 0.0
    pq: list[tuple[float, str]] = [(0.0, start)]
    best: dict[str, float] = {start: 0.0}
    while pq:
        dist, node = heapq.heappop(pq)
        if dist > best.get(node, float("inf")):
            continue
        if node == goal:
            return dist
        for nxt, w in adj.get(node, []):
            nd = dist + w
            if nd < best.get(nxt, float("inf")):
                best[nxt] = nd
                heapq.heappush(pq, (nd, nxt))
    return None


def _is_connected(nodes: list[str], adj: dict[str, list[tuple[str, float]]]) -> bool:
    if not nodes:
        return False
    seen = {nodes[0]}
    q = deque([nodes[0]])
    while q:
        cur = q.popleft()
        for nxt, _ in adj.get(cur, []):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    return len(seen) == len(nodes)


def verify_network_topology(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Verify graph connectivity, SLA latency, N-1 single-link fault survival, isolation, and cost."""
    spec = candidate_spec or {}
    raw_nodes = spec.get("nodes") or []
    raw_links = spec.get("links") or []
    nodes: dict[str, dict[str, Any]] = {}
    for item in raw_nodes:
        if isinstance(item, str):
            nodes[item] = {"id": item, "zone": "default"}
        elif isinstance(item, dict) and item.get("id"):
            nodes[str(item["id"])] = {"id": str(item["id"]), "zone": str(item.get("zone") or "default")}
    if len(nodes) < 2 or not isinstance(raw_links, list) or not raw_links:
        return {
            "schema": SCHEMA,
            "verifier_id": "network_topology_v1",
            "passed": False,
            "verdict": "FAIL_CLOSED",
            "score": -100.0,
            "summary": "拓扑定义不完整：至少需要 2 个节点与 1 条链路。",
            "metrics": {"node_count": len(nodes), "link_count": len(raw_links) if isinstance(raw_links, list) else 0},
            "baseline_metrics": {},
            "increment": {},
            "gates": [],
            "checks": [{"name": "拓扑结构完整性", "passed": False, "detail": "缺少有效 nodes 或 links"}],
            "failure_reasons": ["缺少有效 nodes 或 links"],
        }

    links: list[dict[str, Any]] = []
    total_cost = 0.0
    for item in raw_links:
        if not isinstance(item, dict):
            continue
        src, dst = str(item.get("src") or ""), str(item.get("dst") or "")
        if src not in nodes or dst not in nodes or src == dst:
            continue
        lat = float(item.get("latency_ms", 5.0))
        cost = float(item.get("cost", 10.0))
        links.append({"src": src, "dst": dst, "latency_ms": max(0.1, lat), "cost": max(0.0, cost)})
        total_cost += max(0.0, cost)

    def build_adj(skip_idx: int | None = None) -> dict[str, list[tuple[str, float]]]:
        adj: dict[str, list[tuple[str, float]]] = {nid: [] for nid in nodes}
        for idx, lk in enumerate(links):
            if idx == skip_idx:
                continue
            adj[lk["src"]].append((lk["dst"], lk["latency_ms"]))
            adj[lk["dst"]].append((lk["src"], lk["latency_ms"]))
        return adj

    node_ids = list(nodes.keys())
    full_adj = build_adj()
    connected = _is_connected(node_ids, full_adj)

    # Worst-case pairwise latency
    worst_latency = 0.0
    for i in range(len(node_ids)):
        for j in range(i + 1, len(node_ids)):
            d = _shortest_path_latency(full_adj, node_ids[i], node_ids[j])
            if d is None:
                worst_latency = float("inf")
            else:
                worst_latency = max(worst_latency, d)

    # N-1 single-link failure check
    n_minus_1_ok = connected and len(links) >= len(node_ids)
    n1_worst_latency = 0.0
    if connected:
        for idx in range(len(links)):
            sub_adj = build_adj(skip_idx=idx)
            if not _is_connected(node_ids, sub_adj):
                n_minus_1_ok = False
                n1_worst_latency = float("inf")
                break
            for i in range(len(node_ids)):
                for j in range(i + 1, len(node_ids)):
                    d = _shortest_path_latency(sub_adj, node_ids[i], node_ids[j])
                    if d is not None:
                        n1_worst_latency = max(n1_worst_latency, d)

    # Forbidden cross-zone direct links check
    cfg = contract.get("verifier_config") or {}
    forbidden_pairs = [tuple(pair) for pair in (cfg.get("forbidden_zone_pairs") or []) if len(pair) == 2]
    zone_violations = []
    for lk in links:
        z1, z2 = nodes[lk["src"]]["zone"], nodes[lk["dst"]]["zone"]
        if (z1, z2) in forbidden_pairs or (z2, z1) in forbidden_pairs:
            zone_violations.append(f"{lk['src']}({z1})↔{lk['dst']}({z2})")
    isolation_ok = len(zone_violations) == 0

    gates_cfg = contract.get("gates") or {}
    max_latency = float(gates_cfg.get("max_latency_ms", 30.0))
    max_cost = float(gates_cfg.get("max_cost", 120.0))
    require_n1 = bool(gates_cfg.get("require_n_minus_1", True))

    checks = [
        {"name": "全网连通性", "passed": connected, "detail": "全部节点可达" if connected else "存在孤立节点"},
        {"name": "N-1 单链路容错", "passed": n_minus_1_ok, "detail": f"断任一链路仍连通（最差 {round(n1_worst_latency, 1)}ms）" if n_minus_1_ok else "存在单点故障链路"},
        {"name": "安全域隔离红线", "passed": isolation_ok, "detail": "无违规跨区直连" if isolation_ok else f"违规直连: {', '.join(zone_violations)}"},
    ]
    gates = [
        {"name": "最差端到端延迟", "passed": math.isfinite(worst_latency) and worst_latency <= max_latency, "actual": _round(worst_latency, 2), "threshold": f"<= {max_latency}ms"},
        {"name": "总链路成本预算", "passed": total_cost <= max_cost, "actual": _round(total_cost, 2), "threshold": f"<= {max_cost}"},
        {"name": "N-1 容错达标", "passed": (not require_n1) or n_minus_1_ok, "actual": n_minus_1_ok, "threshold": str(require_n1)},
    ]
    all_ok = isolation_ok and connected and all(g["passed"] for g in gates)
    verdict = "FAIL_CLOSED" if (not connected or not isolation_ok) else ("GO" if all_ok else "RE_ESTIMATE")
    score = round(
        (100.0 if all_ok else 30.0)
        - (worst_latency if math.isfinite(worst_latency) else 200.0)
        - total_cost * 0.25
        + (20.0 if n_minus_1_ok else -40.0),
        2,
    )
    failure_reasons = [c["detail"] for c in checks if not c["passed"]] + [
        f"{g['name']}未达标（实测 {g['actual']}，要求 {g['threshold']}）" for g in gates if not g["passed"]
    ]
    return {
        "schema": SCHEMA,
        "verifier_id": "network_topology_v1",
        "passed": verdict == "GO",
        "verdict": verdict,
        "score": score,
        "summary": f"判定 {verdict}：{len(node_ids)} 节点 / {len(links)} 链路，最差延迟 {_round(worst_latency, 1)}ms，总成本 {_round(total_cost, 1)}，N-1 {'通过' if n_minus_1_ok else '未通过'}。",
        "metrics": {
            "node_count": len(node_ids),
            "link_count": len(links),
            "worst_latency_ms": _round(worst_latency, 2),
            "n1_worst_latency_ms": _round(n1_worst_latency, 2),
            "total_cost": _round(total_cost, 2),
            "n_minus_1_survived": n_minus_1_ok,
        },
        "baseline_metrics": {"max_latency_ms": max_latency, "max_cost": max_cost},
        "increment": {"latency_headroom_ms": _round(max_latency - worst_latency, 2) if math.isfinite(worst_latency) else None, "cost_headroom": _round(max_cost - total_cost, 2)},
        "gates": gates,
        "checks": checks,
        "failure_reasons": failure_reasons,
    }


# ── Verifier 3: Mathematical Counterexample Hunter (math_counterexample_v1)


def verify_math_counterexample(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Hunt for numerical/boundary counterexamples to an inequality or identity via safe AST."""
    spec = candidate_spec or {}
    lhs = str(spec.get("lhs") or "").strip()
    rhs = str(spec.get("rhs") or "").strip()
    relation = str(spec.get("relation") or "<=").strip()
    variables = spec.get("variables") or {}
    tolerance = float(spec.get("tolerance", 1e-7))
    samples = max(50, min(2000, int(spec.get("samples", 400))))

    if not lhs or not rhs or relation not in {"<=", "<", ">=", ">", "=="} or not isinstance(variables, dict) or not variables:
        return {
            "schema": SCHEMA,
            "verifier_id": "math_counterexample_v1",
            "passed": False,
            "verdict": "FAIL_CLOSED",
            "score": -100.0,
            "summary": "数学命题规格不完整：需要 lhs、rhs、relation(<=|<|>=|>|==) 及 variables 区间定义。",
            "metrics": {},
            "baseline_metrics": {},
            "increment": {},
            "gates": [],
            "checks": [{"name": "命题规格校验", "passed": False, "detail": "缺少 lhs/rhs/variables"}],
            "failure_reasons": ["缺少 lhs/rhs/variables"],
        }

    var_names = list(variables.keys())[:6]
    domains: dict[str, tuple[float, float]] = {}
    for name in var_names:
        bounds = variables[name]
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = float(bounds[0]), float(bounds[1])
        elif isinstance(bounds, dict):
            lo, hi = float(bounds.get("min", 0.0)), float(bounds.get("max", 1.0))
        else:
            lo, hi = 0.0, 1.0
        if lo > hi:
            lo, hi = hi, lo
        domains[name] = (lo, hi)

    # Build systematic boundary + interior points + deterministic random samples
    rng = random.Random(20261126)
    test_points: list[dict[str, float]] = []
    # Corners & midpoints
    anchors = {name: [lo, (lo + hi) / 2.0, hi] for name, (lo, hi) in domains.items()}
    grid = [{}]
    for name in var_names:
        grid = [{**pt, name: val} for pt in grid for val in anchors[name]]
        if len(grid) > 256:
            grid = grid[:256]
    test_points.extend(grid)
    for _ in range(samples):
        test_points.append({name: rng.uniform(lo, hi) for name, (lo, hi) in domains.items()})

    tested = 0
    errors = 0
    counterexample: dict[str, Any] | None = None
    min_margin = float("inf")

    for pt in test_points:
        try:
            lv = _safe_eval_expr(lhs, pt)
            rv = _safe_eval_expr(rhs, pt)
        except Exception:
            errors += 1
            continue
        tested += 1
        if relation == "<=":
            ok = lv <= rv + tolerance
            margin = rv - lv
        elif relation == "<":
            ok = lv < rv + tolerance
            margin = rv - lv
        elif relation == ">=":
            ok = lv >= rv - tolerance
            margin = lv - rv
        elif relation == ">":
            ok = lv > rv - tolerance
            margin = lv - rv
        else:
            ok = abs(lv - rv) <= tolerance
            margin = -abs(lv - rv)
        if margin < min_margin:
            min_margin = margin
        if not ok:
            counterexample = {"point": {k: round(v, 6) for k, v in pt.items()}, "lhs": round(lv, 8), "rhs": round(rv, 8)}
            break

    survived = tested >= 20 and counterexample is None
    checks = [
        {"name": "安全语法校验", "passed": tested > 0, "detail": f"有效求值 {tested} 点（跳过域外 {errors} 点）"},
        {"name": "边界与随机反例扫描", "passed": counterexample is None, "detail": "未发现数值反例（仍需严格解析证明）" if counterexample is None else f"捕获反例: {counterexample}"},
    ]
    gates = [
        {"name": "有效检验点数", "passed": tested >= 20, "actual": tested, "threshold": ">= 20"},
        {"name": "零数值反例", "passed": counterexample is None, "actual": 0 if counterexample is None else 1, "threshold": "== 0"},
    ]
    verdict = "GO" if survived else ("NO_EFFECT" if counterexample is not None else "FAIL_CLOSED")
    score = round((80.0 + min(20.0, max(-20.0, min_margin * 10.0))) if survived else -50.0, 2)
    failure_reasons = [c["detail"] for c in checks if not c["passed"]]
    return {
        "schema": SCHEMA,
        "verifier_id": "math_counterexample_v1",
        "passed": survived,
        "verdict": verdict,
        "score": score,
        "summary": (
            f"通过 {tested} 个边界与随机点数值检验，未捕获反例（最小余量 {_round(min_margin, 6)}；数值通过不等价于形式证明）。"
            if survived
            else f"已证伪：在 {counterexample['point']} 处 lhs={counterexample['lhs']} 与 rhs={counterexample['rhs']} 违反 {relation}。"
            if counterexample
            else "求值失败，请检查表达式定义域。"
        ),
        "metrics": {
            "tested_points": tested,
            "domain_skips": errors,
            "counterexample_found": counterexample is not None,
            "counterexample": counterexample,
            "min_margin": _round(min_margin, 6) if math.isfinite(min_margin) else None,
            "proof_status": "numeric_survived_not_formal_proof" if survived else "refuted_by_counterexample",
        },
        "baseline_metrics": {"required_samples": 20},
        "increment": {},
        "gates": gates,
        "checks": checks,
        "failure_reasons": failure_reasons,
    }


# ── Verifier 4: Cross-Domain Learning Rubric (learning_rubric_v1) ────


def verify_learning_rubric(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Verify structural depth of a cross-domain learning transfer or conceptual model."""
    spec = candidate_spec or {}
    source_domain = str(spec.get("source_domain") or "").strip()
    target_domain = str(spec.get("target_domain") or "").strip()
    isomorphism = str(spec.get("isomorphic_mapping") or spec.get("mapping") or "").strip()
    boundary = str(spec.get("failure_boundary") or spec.get("breakdown_condition") or "").strip()
    test_case = str(spec.get("transfer_test") or spec.get("verification_question") or "").strip()

    checks = [
        {"name": "跨界来源与目标明确", "passed": bool(source_domain and target_domain and source_domain != target_domain), "detail": f"{source_domain} → {target_domain}" if source_domain and target_domain else "需标明两个不同学科"},
        {"name": "结构同构映射非表面类比", "passed": len(isomorphism) >= 24, "detail": f"映射说明 {len(isomorphism)} 字"},
        {"name": "显式失效边界（防过度类比）", "passed": len(boundary) >= 16, "detail": f"失效边界 {len(boundary)} 字"},
        {"name": "可检验迁移题 / 反例", "passed": len(test_case) >= 16, "detail": f"检验题 {len(test_case)} 字"},
    ]
    passed_count = sum(1 for c in checks if c["passed"])
    all_ok = passed_count == len(checks)
    gates = [{"name": "跨界结构完整度", "passed": all_ok, "actual": f"{passed_count}/{len(checks)}", "threshold": f"{len(checks)}/{len(checks)}"}]
    verdict = "GO" if all_ok else ("RE_ESTIMATE" if passed_count >= 2 else "NO_EFFECT")
    return {
        "schema": SCHEMA,
        "verifier_id": "learning_rubric_v1",
        "passed": all_ok,
        "verdict": verdict,
        "score": round(passed_count * 25.0, 1),
        "summary": f"跨界迁移模型结构检验 {passed_count}/{len(checks)} 项通过（{source_domain or '?'} → {target_domain or '?'}）。",
        "metrics": {"passed_checks": passed_count, "total_checks": len(checks), "source_domain": source_domain, "target_domain": target_domain},
        "baseline_metrics": {"required_checks": len(checks)},
        "increment": {},
        "gates": gates,
        "checks": checks,
        "failure_reasons": [f"{c['name']}不足：{c['detail']}" for c in checks if not c["passed"]],
    }


# ── Verifier 5: External Python Script Protocol (external_python_v1) ─


def verify_external_python(
    candidate_spec: dict[str, Any],
    contract: dict[str, Any],
    *,
    allowed_roots: list[Path],
) -> dict[str, Any]:
    """Run an allowlisted local verifier script via `--request req.json --output out.json`."""
    cfg = contract.get("verifier_config") or {}
    script_raw = str(cfg.get("script_path") or "").strip()
    if not script_raw:
        raise ValueError("external_python_v1 需要 verifier_config.script_path。")
    script_path = Path(script_raw).resolve()
    if not script_path.is_file() or script_path.suffix.lower() != ".py":
        raise ValueError("外部验证脚本不存在或不是 .py 文件。")
    if not any(script_path.is_relative_to(root.resolve()) for root in allowed_roots):
        raise ValueError("外部验证脚本必须位于服务端已登记目录（如 Phoenix 或 Inverse_Designed_Platform/engines）内。")
    expected_sha = str(cfg.get("script_sha256") or "").strip().lower()
    actual_sha = _sha256_file(script_path)
    if expected_sha and expected_sha != actual_sha:
        raise ValueError("外部验证脚本 SHA-256 与冻结契约不一致。")

    timeout_s = max(5, min(180, int(cfg.get("timeout_seconds", 60))))
    with tempfile.TemporaryDirectory(prefix="phoenix-verifier-") as tmp:
        tmp_dir = Path(tmp)
        req_file = tmp_dir / "request.json"
        out_file = tmp_dir / "output.json"
        req_file.write_text(
            json.dumps({"contract": contract, "candidate_spec": candidate_spec}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-B", str(script_path), "--request", str(req_file), "--output", str(out_file)],
            cwd=str(tmp_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0 or not out_file.is_file():
            return {
                "schema": SCHEMA,
                "verifier_id": "external_python_v1",
                "passed": False,
                "verdict": "FAIL_CLOSED",
                "score": -100.0,
                "summary": f"外部验证脚本退出码 {proc.returncode}：{(proc.stderr or proc.stdout).strip()[:240]}",
                "metrics": {"script_sha256": actual_sha},
                "baseline_metrics": {},
                "increment": {},
                "gates": [],
                "checks": [{"name": "外部脚本执行", "passed": False, "detail": f"returncode={proc.returncode}"}],
                "failure_reasons": [(proc.stderr or proc.stdout).strip()[:240] or "未生成 output.json"],
            }
        parsed = json.loads(out_file.read_text(encoding="utf-8-sig"))
        if not isinstance(parsed, dict):
            raise ValueError("外部验证脚本输出必须是 JSON 对象。")
        parsed.setdefault("schema", SCHEMA)
        parsed.setdefault("verifier_id", "external_python_v1")
        parsed.setdefault("verdict", "GO" if parsed.get("passed") else "RE_ESTIMATE")
        parsed.setdefault("score", 50.0 if parsed.get("passed") else 0.0)
        parsed.setdefault("metrics", {})
        parsed["metrics"]["script_sha256"] = actual_sha
        parsed.setdefault("gates", [])
        parsed.setdefault("checks", [])
        parsed.setdefault("failure_reasons", [])
        return parsed


VERIFIER_CATALOG: tuple[dict[str, str], ...] = (
    {
        "verifier_id": "osc_e2a2b1c_lab",
        "label": "震荡策略 T-1 多窗与证伪验证器（OSC e2a2b1c）",
        "domain": "strategy",
        "description": "成对回放 e2a2b1c 基线与候选规则，自动执行因果截断、敏感性防错与 1.5x 成本压力测试。",
    },
    {
        "verifier_id": "right_trend_v1",
        "label": "右侧趋势突破 / 截面动量轮动 T-1 因果验证器（B1）",
        "domain": "strategy",
        "description": "针对独立大股池的严格 T-1 因果右侧趋势引擎：支持 N 日新高突破与风险调整动量轮动、波动率反比定仓、移动止盈与市场广度撤退护栏，执行因果截断、1.5x 成本、多子窗与远期窗复核。",
    },
    {
        "verifier_id": "walk_forward_v1",
        "label": "月度滚动前向寻优验证器（Walk-Forward 72月 + 511260休眠）",
        "domain": "strategy",
        "description": "1:1 对齐月度实操：每月末严格 T-1 滚动重选板块均衡股池、在滑动时间窗内按密集区多目标评分寻优全局或逐股参数与系数，并在下月纯样本外盲跑，支持 WFO-0..WFO-4 自由度对照与真实 511260.SH 国债休眠。",
    },
    {
        "verifier_id": "network_topology_v1",
        "label": "网络拓扑连通、N-1 容错与延迟成本验证器",
        "domain": "network",
        "description": "校验全网连通、单链路故障 N-1 生存、最差端到端延迟、安全域隔离红线与成本预算。",
    },
    {
        "verifier_id": "math_counterexample_v1",
        "label": "数学不等式 / 命题边界与随机反例扫描器",
        "domain": "math",
        "description": "用安全 AST 在区间端点、中点与数百随机点上主动猎杀数值反例，并如实区分数值存活与形式证明。",
    },
    {
        "verifier_id": "learning_rubric_v1",
        "label": "跨界学习同构迁移结构检验器",
        "domain": "learning",
        "description": "校验跨学科来源、结构同构映射、显式失效边界与迁移反例题是否完备。",
    },
    {
        "verifier_id": "physics_envelope_v1",
        "label": "物理 / 工程包络硬边界与容差敏感性验证器",
        "domain": "physics",
        "description": "面向物理、材料与飞行器/硬件逆向设计：逐项校核物理包络硬约束（<= / >= / 区间）与 ±容差安全裕度，天然适配与百慕大正向机理推导互证。",
    },
    {
        "verifier_id": "external_python_v1",
        "label": "通用外部 Python 验证脚本（--request / --output）",
        "domain": "custom",
        "description": "调用已登记目录内受 SHA-256 绑定的本机 Python 验证器，兼容 Inverse_Designed_Platform 原生协议。",
    },
)


# ── Verifier 1B: Right-Side Trend / Momentum Engine (right_trend_v1) ──


def _simulate_right_trend_portfolio(
    dataset: dict[str, Any],
    spec: dict[str, Any],
    *,
    cost_multiplier: float = 1.0,
    truncate_before: str | None = None,
    eval_start: str | None = None,
    eval_end: str | None = None,
) -> dict[str, Any]:
    """Strictly T-1 causal right-side trend breakout / cross-sectional momentum simulator.

    Handles A-share 10%/20% limit open blocks, adj_factor split/dividend total-return accounting,
    suspended-day last-known-value mark-to-market, STAR 200-share lots, real fees/stamp/slippage,
    and optional daily volatility-targeted slot sizing.
    """
    calendar = [str(d) for d in dataset["calendar"]]
    start = eval_start or str(dataset.get("deployment", {}).get("start") or calendar[len(calendar) // 2])
    end = eval_end or str(dataset.get("deployment", {}).get("end") or calendar[-1])
    if truncate_before is not None and truncate_before < end:
        end = truncate_before
    days = [d for d in calendar if start <= d <= end]
    if not days:
        return {
            "net_pnl": 0.0,
            "net_return": 0.0,
            "max_drawdown": 0.0,
            "closed_trades": 0,
            "win_rate": 0.0,
            "realized_payoff": 0.0,
            "closed_expectancy": 0.0,
            "eval_days": 0,
            "eval_start": start,
            "eval_end": end,
            "top1_symbol": "",
            "top1_profit_share": 0.0,
            "net_pnl_ex_top1": 0.0,
            "blocked_fills": 0,
            "subwindows": [],
            "signal_days": [],
            "trade_pnls": [],
            "daily_equity": [],
            "closed_trade_log": [],
            "open_positions": [],
            "pending_orders": [],
        }

    entry_mode = str(spec.get("entry_mode") or "breakout").strip().lower()
    breakout_w = max(10, min(120, int(spec.get("breakout_window", 40))))
    skip_days = max(0, min(10, int(spec.get("skip_days", 0) or 0)))
    fast_ma_w = max(5, min(60, int(spec.get("fast_ma_window", 20))))
    slow_ma_w = max(20, min(180, int(spec.get("slow_ma_window", 60))))
    slow_slope_min = float(spec.get("slow_ma_slope_min", 0.0))
    squeeze_max = spec.get("squeeze_vol_ratio_max")
    stop_loss_pct = max(0.02, min(0.25, float(spec.get("stop_loss_pct", 0.07))))
    trail_stop_pct = max(0.04, min(0.35, float(spec.get("trail_stop_pct", 0.14))))
    exit_ma_w = spec.get("exit_ma_window")
    exit_ma_w_int = max(5, min(60, int(exit_ma_w))) if exit_ma_w is not None else None
    breadth_entry_min = max(0.0, min(0.95, float(spec.get("breadth_entry_min", 0.45))))
    breadth_exit_min = spec.get("breadth_exit_min")
    breadth_exit_f = max(0.0, min(0.9, float(breadth_exit_min))) if breadth_exit_min is not None else None
    vol_target_pos = spec.get("vol_target_pos")
    vol_target_f = max(0.001, min(0.02, float(vol_target_pos))) if vol_target_pos is not None else None
    cooldown_days = max(0, min(60, int(spec.get("cooldown_days", 0) or 0)))
    max_positions = max(2, min(15, int(spec.get("max_positions", 8))))
    # T2 Bear-Market Retreat & Regime Shield parameters (all optional, strictly T-1 causal)
    breadth20_entry_f = float(spec["breadth20_entry_min"]) if spec.get("breadth20_entry_min") is not None else None
    breadth20_exit_f = float(spec["breadth20_exit_min"]) if spec.get("breadth20_exit_min") is not None else None
    breadth_slope_min = float(spec["breadth_slope_min"]) if spec.get("breadth_slope_min") is not None else None
    pool_ma_entry_w = max(10, min(180, int(spec["pool_ma_entry_win"]))) if spec.get("pool_ma_entry_win") is not None else None
    pool_ma_exit_w = max(5, min(120, int(spec["pool_ma_exit_win"]))) if spec.get("pool_ma_exit_win") is not None else None
    max_ext_fast = float(spec["max_ext_from_fast_ma"]) if spec.get("max_ext_from_fast_ma") is not None else None
    time_stop_days = max(3, min(40, int(spec["time_stop_days"]))) if spec.get("time_stop_days") is not None else None
    dd_throttle_pct = float(spec["dd_throttle_pct"]) if spec.get("dd_throttle_pct") is not None else None

    initial_cash = 200000.0
    cap_slot = initial_cash / max_positions
    fee_rate = float(dataset.get("fee", {}).get("commission_rate", 0.00025)) * cost_multiplier
    stamp = float(dataset.get("fee", {}).get("sell_stamp_rate", 0.0005)) * cost_multiplier
    slippage = float(dataset.get("slippage") or 0.001) * cost_multiplier

    sym_data: dict[str, dict[str, Any]] = {}
    for sym, pack in dataset["symbols"].items():
        bars = sorted(pack["bars"], key=lambda b: str(b["trade_date"]))
        if truncate_before is not None:
            bars = [b for b in bars if str(b["trade_date"]) <= truncate_before]
        dates = [str(b["trade_date"]) for b in bars]
        opens = [float(b["open"]) for b in bars]
        closes = [float(b["close"]) for b in bars]
        adjs = [float(b.get("adj_factor") or 1.0) for b in bars]
        ac = [closes[i] * adjs[i] for i in range(len(bars))]
        ao = [opens[i] * adjs[i] for i in range(len(bars))]
        lim = [str(b.get("limit_status") or "") for b in bars]
        oex = [str(b.get("open_execution_status") or "") for b in bars]
        up_lim = [float(b["up_limit"]) if b.get("up_limit") is not None else None for b in bars]
        dn_lim = [float(b["down_limit"]) if b.get("down_limit") is not None else None for b in bars]
        rets = [0.0] + [(ac[i] / ac[i - 1] - 1.0) if ac[i - 1] > 0 else 0.0 for i in range(1, len(bars))]
        sym_data[sym] = {
            "dates": dates,
            "idx": {d: i for i, d in enumerate(dates)},
            "open": opens,
            "close": closes,
            "ac": ac,
            "ao": ao,
            "adj": adjs,
            "lim": lim,
            "oex": oex,
            "up_lim": up_lim,
            "dn_lim": dn_lim,
            "ma_fast": _rolling_mean(ac, fast_ma_w),
            "ma_slow": _rolling_mean(ac, slow_ma_w),
            "ma_exit": _rolling_mean(ac, exit_ma_w_int) if exit_ma_w_int else None,
            "ma20": _rolling_mean(ac, 20),
            "ma60": _rolling_mean(ac, 60),
            "rets": rets,
            "std20": _rolling_std(rets, 20),
            "std10": _rolling_std(rets, 10),
            "std40": _rolling_std(rets, 40),
        }

    # Strictly causal equal-weight pool index & fast MA20 breadth series over full calendar (<= truncate_before)
    full_cal = [d for d in calendar if truncate_before is None or d <= truncate_before]
    pool_idx_series: list[float] = []
    b20_by_day: dict[str, float] = {}
    b20_list: list[float] = []
    cal_pos: dict[str, int] = {}
    cur_pool_idx = 1.0
    need_pool_regime = any(
        x is not None for x in (breadth20_entry_f, breadth20_exit_f, breadth_slope_min, pool_ma_entry_w, pool_ma_exit_w)
    )
    if need_pool_regime:
        for c_i, d in enumerate(full_cal):
            cal_pos[d] = c_i
            r_sum = 0.0
            r_cnt = 0
            ab20 = 0
            tot20 = 0
            for sd in sym_data.values():
                si = sd["idx"].get(d)
                if si is not None:
                    if si > 0:
                        r_sum += sd["rets"][si]
                        r_cnt += 1
                    m20 = sd["ma20"][si]
                    if m20 is not None:
                        tot20 += 1
                        if sd["ac"][si] >= m20:
                            ab20 += 1
            if r_cnt > 0:
                cur_pool_idx *= max(0.5, 1.0 + (r_sum / r_cnt))
            pool_idx_series.append(cur_pool_idx)
            b20_val = (ab20 / tot20) if tot20 > 0 else 0.0
            b20_by_day[d] = b20_val
            b20_list.append(b20_val)
    pool_ma_entry_arr = _rolling_mean(pool_idx_series, pool_ma_entry_w) if (need_pool_regime and pool_ma_entry_w) else []
    pool_ma_exit_arr = _rolling_mean(pool_idx_series, pool_ma_exit_w) if (need_pool_regime and pool_ma_exit_w) else []

    cash = initial_cash
    holdings: dict[str, dict[str, Any]] = {}
    pending: list[tuple[str, str, bool]] = []  # (sym, side, is_stop)
    closed_trades_log: list[dict[str, Any]] = []
    pnl_by_symbol: dict[str, float] = {}
    cooldown_until_idx: dict[str, int] = {}
    signal_events: list[tuple[str, str]] = []
    daily_equity: list[tuple[str, float]] = []
    peak_equity = initial_cash
    max_dd = 0.0
    blocked_fills = 0

    for day_idx, day in enumerate(days):
        carried_sells: list[tuple[str, str, bool]] = []
        for sym, side, is_stop in pending:
            sd = sym_data[sym]
            i = sd["idx"].get(day)
            if i is None:
                if side == "sell":
                    carried_sells.append((sym, side, is_stop))
                continue
            op = sd["open"][i]
            oex = sd["oex"][i]
            lim = sd["lim"][i]
            if (oex and oex != "NORMAL") or op <= 0:
                blocked_fills += 1
                if side == "sell":
                    carried_sells.append((sym, side, is_stop))
                continue
            if side == "sell":
                dn = sd["dn_lim"][i]
                if lim == "limit_down_open" or (lim == "LIMITED" and dn is not None and op <= dn + 1e-6):
                    blocked_fills += 1
                    carried_sells.append((sym, side, is_stop))
                    continue
                hld = holdings.pop(sym, None)
                if not hld:
                    continue
                cur_adj = sd["adj"][i] if sd["adj"][i] > 0 else hld["entry_adj"]
                eff_op = op * (cur_adj / hld["entry_adj"])
                px = round(eff_op * (1.0 - slippage), 4)
                notional = hld["qty"] * px
                fee = max(5.0 * cost_multiplier, notional * fee_rate) + notional * stamp
                net = notional - fee
                cash += net
                pnl = net - hld["cost"]
                closed_trades_log.append({"day": day, "symbol": sym, "pnl": pnl, "is_stop": is_stop})
                pnl_by_symbol[sym] = pnl_by_symbol.get(sym, 0.0) + pnl
                if is_stop and cooldown_days > 0:
                    cooldown_until_idx[sym] = day_idx + cooldown_days
            else:
                up = sd["up_lim"][i]
                if sym in holdings or len(holdings) >= max_positions:
                    continue
                if lim == "limit_up_open" or (lim == "LIMITED" and up is not None and op >= up - 1e-6):
                    blocked_fills += 1
                    continue
                px = round(op * (1.0 + slippage), 4)
                qrules = (dataset["symbols"].get(sym) or {}).get("quantity_rules")
                s20 = sd["std20"][i - 1] if i > 0 and sd["std20"][i - 1] else 0.03
                if vol_target_f is not None:
                    vol_budget = (vol_target_f * initial_cash) / max(0.015, s20)
                    budget = min(cash, cap_slot, vol_budget)
                else:
                    budget = min(cash, cap_slot)
                if dd_throttle_pct is not None and peak_equity > 0:
                    cur_eq_est = cash + sum(h["last_val"] for h in holdings.values())
                    if (peak_equity - cur_eq_est) / peak_equity >= dd_throttle_pct:
                        budget *= 0.5
                qty, _step = _calc_order_qty(budget, px, qrules, sym, legacy_v1=False)
                if qty <= 0:
                    continue
                notional = qty * px
                fee = max(5.0 * cost_multiplier, notional * fee_rate)
                if notional + fee > cash:
                    continue
                cash -= notional + fee
                entry_adj = sd["adj"][i] if sd["adj"][i] > 0 else 1.0
                holdings[sym] = {
                    "qty": qty,
                    "entry": px,
                    "cost": notional + fee,
                    "entry_adj": entry_adj,
                    "entry_ac": sd["ao"][i],
                    "peak_ac": sd["ac"][i],
                    "entry_day_idx": day_idx,
                    "last_val": qty * sd["close"][i],
                }
        pending = carried_sells

        # Mark to market (suspended days carry last_val)
        eq = cash
        for sym, hld in holdings.items():
            sd = sym_data[sym]
            i = sd["idx"].get(day)
            if i is not None:
                cur_adj = sd["adj"][i] if sd["adj"][i] > 0 else hld["entry_adj"]
                hld["last_val"] = hld["qty"] * sd["close"][i] * (cur_adj / hld["entry_adj"])
                if sd["ac"][i] > hld["peak_ac"]:
                    hld["peak_ac"] = sd["ac"][i]
            eq += hld["last_val"]
        daily_equity.append((day, eq))
        if eq > peak_equity:
            peak_equity = eq
        if peak_equity > 0:
            max_dd = max(max_dd, (peak_equity - eq) / peak_equity)

        # Pool breadth at close t (share of pool stocks >= MA60) + optional causal regime shield
        above = total_b = 0
        for sd in sym_data.values():
            i = sd["idx"].get(day)
            if i is not None and sd["ma60"][i] is not None:
                total_b += 1
                if sd["ac"][i] >= sd["ma60"][i]:
                    above += 1
        breadth = (above / total_b) if total_b > 0 else 0.0
        c_pos = cal_pos.get(day) if need_pool_regime else None
        b20_now = b20_by_day.get(day, 0.0) if need_pool_regime else 1.0
        b20_slope = (
            (b20_list[c_pos] - b20_list[c_pos - 5])
            if (need_pool_regime and c_pos is not None and c_pos >= 5)
            else 0.0
        )
        pool_entry_ok = True
        if pool_ma_entry_w is not None and c_pos is not None:
            pma = pool_ma_entry_arr[c_pos]
            pool_entry_ok = (pma is not None) and (pool_idx_series[c_pos] >= pma)
        pool_exit_hit = False
        if pool_ma_exit_w is not None and c_pos is not None:
            pmx = pool_ma_exit_arr[c_pos]
            pool_exit_hit = (pmx is not None) and (pool_idx_series[c_pos] < pmx)
        b20_entry_ok = (breadth20_entry_f is None) or (b20_now >= breadth20_entry_f)
        b20_exit_hit = (breadth20_exit_f is not None) and (b20_now < breadth20_exit_f)
        b_slope_ok = (breadth_slope_min is None) or (b20_slope >= breadth_slope_min)

        # Exits at close t (T+1 open execution)
        pending_sells = {item[0] for item in pending if item[1] == "sell"}
        for sym, hld in holdings.items():
            if sym in pending_sells:
                continue
            sd = sym_data[sym]
            i = sd["idx"].get(day)
            if i is None:
                continue
            ac = sd["ac"][i]
            hit_hard = ac <= hld["entry_ac"] * (1.0 - stop_loss_pct)
            hit_trail = ac <= hld["peak_ac"] * (1.0 - trail_stop_pct)
            hit_ma = bool(sd["ma_exit"] is not None and sd["ma_exit"][i] is not None and ac < sd["ma_exit"][i])
            hit_br = bool(breadth_exit_f is not None and breadth < breadth_exit_f)
            hit_time = bool(
                time_stop_days is not None
                and (day_idx - int(hld.get("entry_day_idx", day_idx))) >= time_stop_days
                and ac < hld["entry_ac"] * 1.01
            )
            if hit_hard or hit_trail or hit_ma or hit_br or b20_exit_hit or pool_exit_hit or hit_time:
                pending.append((sym, "sell", hit_hard))
                pending_sells.add(sym)

        # Entries at close t (T+1 open execution)
        free_slots = max_positions - (len(holdings) - len(pending_sells))
        if free_slots > 0 and breadth >= breadth_entry_min and b20_entry_ok and b_slope_ok and pool_entry_ok and (not b20_exit_hit) and (not pool_exit_hit):
            cands: list[tuple[float, str]] = []
            for sym, sd in sym_data.items():
                if sym in holdings or day_idx < cooldown_until_idx.get(sym, -1):
                    continue
                i = sd["idx"].get(day)
                if i is None or i < max(breakout_w + skip_days + 5, slow_ma_w + 10):
                    continue
                ac = sd["ac"][i]
                mf = sd["ma_fast"][i]
                ms = sd["ma_slow"][i]
                ms_prev = sd["ma_slow"][i - 10]
                s20 = sd["std20"][i]
                if not mf or not ms or not ms_prev or not s20 or s20 <= 1e-6 or ms_prev <= 0:
                    continue
                if not (ac > mf > ms):
                    continue
                if max_ext_fast is not None and (ac / mf - 1.0) > max_ext_fast:
                    continue
                if (ms / ms_prev - 1.0) < slow_slope_min:
                    continue
                if squeeze_max is not None:
                    s10, s40 = sd["std10"][i], sd["std40"][i]
                    if not s10 or not s40 or s40 <= 1e-6 or (s10 / s40) > float(squeeze_max):
                        continue
                if entry_mode == "rotation":
                    ref_end = i - skip_days
                    ref_start = ref_end - breakout_w
                    if ref_start < 0 or sd["ac"][ref_start] <= 0:
                        continue
                    mom = sd["ac"][ref_end] / sd["ac"][ref_start] - 1.0
                    if mom <= 0.05:
                        continue
                    score = mom / (s20 * math.sqrt(breakout_w))
                else:
                    hi = max(sd["ac"][i - breakout_w : i])
                    if ac <= hi:
                        continue
                    ref_p = sd["ac"][i - breakout_w]
                    if ref_p <= 0:
                        continue
                    score = (ac / ref_p - 1.0) / (s20 * math.sqrt(breakout_w))
                cands.append((score, sym))
            cands.sort(reverse=True)
            for _, sym in cands[:free_slots]:
                pending.append((sym, "buy", False))
                signal_events.append((day, sym))

    end_eq = daily_equity[-1][1] if daily_equity else initial_cash
    net_pnl = end_eq - initial_cash
    trade_pnls = [t["pnl"] for t in closed_trades_log]
    wins = [p for p in trade_pnls if p > 0]
    losses = [abs(p) for p in trade_pnls if p <= 0]
    win_rate = len(wins) / len(trade_pnls) if trade_pnls else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 1e-9 else (2.0 if avg_win > 0 else 0.0)
    expectancy = sum(trade_pnls) / len(trade_pnls) if trade_pnls else 0.0

    # 4 chronological subwindows
    n_days = len(days)
    chunk = max(1, n_days // 4)
    subwindows = []
    for k in range(4):
        s_idx = k * chunk
        e_idx = n_days if k == 3 else min(n_days, (k + 1) * chunk)
        if s_idx >= n_days:
            break
        w_start, w_end = days[s_idx], days[e_idx - 1]
        eq_start = daily_equity[s_idx - 1][1] if s_idx > 0 else initial_cash
        eq_end = daily_equity[e_idx - 1][1]
        w_trades = [t["pnl"] for t in closed_trades_log if w_start <= t["day"] <= w_end]
        subwindows.append(
            {
                "id": f"W{k + 1}",
                "period": f"{w_start}..{w_end}",
                "net_pnl": _round(eq_end - eq_start, 2),
                "closed_trades": len(w_trades),
                "win_rate": _round(sum(1 for p in w_trades if p > 0) / len(w_trades), 4) if w_trades else 0.0,
            }
        )

    top1_sym, top1_pnl = "", 0.0
    if pnl_by_symbol:
        top1_sym, top1_pnl = max(pnl_by_symbol.items(), key=lambda kv: kv[1])
    total_pos_sym_pnl = sum(v for v in pnl_by_symbol.values() if v > 0)
    top1_share = (top1_pnl / total_pos_sym_pnl) if total_pos_sym_pnl > 1e-9 and top1_pnl > 0 else 0.0
    net_ex_top1 = net_pnl - max(0.0, top1_pnl)

    return {
        "net_pnl": _round(net_pnl, 2),
        "net_return": _round(net_pnl / initial_cash, 4),
        "max_drawdown": _round(max_dd, 4),
        "closed_trades": len(trade_pnls),
        "win_rate": _round(win_rate, 4),
        "realized_payoff": _round(payoff, 4),
        "closed_expectancy": _round(expectancy, 2),
        "eval_days": len(days),
        "eval_start": start,
        "eval_end": end,
        "top1_symbol": top1_sym,
        "top1_profit_share": _round(top1_share, 4),
        "net_pnl_ex_top1": _round(net_ex_top1, 2),
        "blocked_fills": blocked_fills,
        "subwindows": subwindows,
        "signal_days": signal_events,
        "trade_pnls": trade_pnls,
        "daily_equity": [(d, _round(v, 2)) for d, v in daily_equity],
        "closed_trade_log": [
            {"day": t["day"], "symbol": t["symbol"], "pnl": _round(t["pnl"], 2), "is_stop": bool(t["is_stop"])}
            for t in closed_trades_log
        ],
        "open_positions": [],
        "pending_orders": [],
    }


def verify_right_trend(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Run paired baseline vs candidate replay + T-1 causality + 1.5x stress + OOS validation for right_trend_v1."""
    verifier_cfg = contract.get("verifier_config") or {}
    gates_cfg = contract.get("gates") or {}
    dataset, source_label = _load_osc_dataset(verifier_cfg.get("dataset_path"))

    baseline_spec = dict(verifier_cfg.get("baseline_spec") or {"entry_mode": "breakout", "breakout_window": 20, "trail_stop_pct": 0.12, "stop_loss_pct": 0.08, "breadth_entry_min": 0.0, "breadth_exit_min": None, "vol_target_pos": None, "max_positions": 5})
    cand_spec = {**baseline_spec, **(candidate_spec or {})}
    eval_start, eval_end = _resolve_eval_window(dataset, verifier_cfg)

    base = _simulate_right_trend_portfolio(dataset, baseline_spec, cost_multiplier=1.0, eval_start=eval_start, eval_end=eval_end)
    cand = _simulate_right_trend_portfolio(dataset, cand_spec, cost_multiplier=1.0, eval_start=eval_start, eval_end=eval_end)
    stress = _simulate_right_trend_portfolio(dataset, cand_spec, cost_multiplier=1.5, eval_start=eval_start, eval_end=eval_end)

    # T-1 truncation causality check
    eval_cal = [d for d in dataset["calendar"] if eval_start <= d <= eval_end]
    mid_day = eval_cal[len(eval_cal) // 2] if len(eval_cal) >= 20 else eval_cal[-1]
    trunc = _simulate_right_trend_portfolio(dataset, cand_spec, cost_multiplier=1.0, truncate_before=mid_day, eval_start=eval_start, eval_end=eval_end)
    full_prefix = [ev for ev in cand["signal_days"] if ev[0] <= mid_day]
    trunc_prefix = [ev for ev in trunc["signal_days"] if ev[0] <= mid_day]
    causality_ok = full_prefix == trunc_prefix

    min_trades = int(gates_cfg.get("min_closed_trades", 30))
    min_expectancy = float(gates_cfg.get("min_closed_expectancy", 0.0))
    min_payoff = float(gates_cfg.get("min_realized_payoff", 1.8))
    max_dd = float(gates_cfg.get("max_drawdown", 0.22))
    min_pos_sub = int(gates_cfg.get("min_positive_subwindows", 2))
    max_top1_share = float(gates_cfg.get("max_top1_profit_share", 0.45))

    paired_subs = [
        {**cw, "baseline_net_pnl": bw["net_pnl"], "beat_baseline": (cw["net_pnl"] or 0.0) > (bw["net_pnl"] or 0.0)}
        for cw, bw in zip(cand["subwindows"], base["subwindows"])
    ]
    pos_subs = sum(1 for w in paired_subs if (w["net_pnl"] or 0.0) > 0.0)
    beat_subs = sum(1 for w in paired_subs if w["beat_baseline"])

    # Independent OOS window (2020-09..2024-07)
    oos_cfg = verifier_cfg.get("oos_validation") or {}
    oos_block: dict[str, Any] | None = None
    if oos_cfg.get("dataset_path"):
        oos_ds, oos_src = _load_osc_dataset(oos_cfg.get("dataset_path"))
        oos_s = str(oos_cfg.get("eval_start") or "2020-09-01")
        oos_e = str(oos_cfg.get("eval_end") or "2024-07-31")
        oos_base = _simulate_right_trend_portfolio(oos_ds, baseline_spec, cost_multiplier=1.5, eval_start=oos_s, eval_end=oos_e)
        oos_cand = _simulate_right_trend_portfolio(oos_ds, cand_spec, cost_multiplier=1.0, eval_start=oos_s, eval_end=oos_e)
        oos_stress = _simulate_right_trend_portfolio(oos_ds, cand_spec, cost_multiplier=1.5, eval_start=oos_s, eval_end=oos_e)
        oos_subs = [
            {**cw, "baseline_net_pnl": bw["net_pnl"], "beat_baseline": (cw["net_pnl"] or 0.0) > (bw["net_pnl"] or 0.0)}
            for cw, bw in zip(oos_cand["subwindows"], oos_base["subwindows"])
        ]
        oos_pos_subs = sum(1 for w in oos_subs if (w["net_pnl"] or 0.0) > 0.0)
        oos_min_pos = int(oos_cfg.get("min_positive_subwindows", 2))
        oos_max_top1 = float(oos_cfg.get("max_top1_profit_share", max_top1_share))
        oos_passed = (
            (oos_stress["net_pnl"] or 0.0) > 0.0
            and (oos_cand["closed_expectancy"] or 0.0) > 0.0
            and (oos_stress["max_drawdown"] or 0.0) <= max_dd
            and oos_pos_subs >= oos_min_pos
            and (oos_cand["top1_profit_share"] or 0.0) <= oos_max_top1
            and (oos_cand["net_pnl_ex_top1"] or 0.0) > 0.0
        )
        oos_block = {
            "status": "ok",
            "label": str(oos_cfg.get("label") or "独立远期窗复核"),
            "data_source": oos_src,
            "window": f"{oos_cand['eval_start']}..{oos_cand['eval_end']}",
            "eval_days": oos_cand["eval_days"],
            "passed": bool(oos_passed),
            "net_pnl": oos_cand["net_pnl"],
            "stress_1_5x_net_pnl": oos_stress["net_pnl"],
            "closed_trades": oos_cand["closed_trades"],
            "win_rate": oos_cand["win_rate"],
            "realized_payoff": oos_cand["realized_payoff"],
            "closed_expectancy": oos_cand["closed_expectancy"],
            "max_drawdown": oos_stress["max_drawdown"],
            "top1_profit_share": oos_cand["top1_profit_share"],
            "net_pnl_ex_top1": oos_cand["net_pnl_ex_top1"],
            "trade_t_stat": _trade_t_stat(oos_cand["trade_pnls"]),
            "positive_subwindows": oos_pos_subs,
            "baseline_net_pnl": oos_base["net_pnl"],
            "baseline_closed_trades": oos_base["closed_trades"],
            "baseline_closed_expectancy": oos_base["closed_expectancy"],
            "subwindows": oos_subs,
        }

    # Independent Validation Holdout Pool (Three-Pool Protocol: Design / Validation / Sealed)
    holdout_cfg = verifier_cfg.get("holdout_validation") or {}
    holdout_block: dict[str, Any] | None = None
    if holdout_cfg.get("dataset_path"):
        ho_ds, ho_src = _load_osc_dataset(holdout_cfg.get("dataset_path"))
        if ho_ds.get("_source") != "synthetic_fixture":
            ho_s = str(holdout_cfg.get("eval_start") or "2020-09-01")
            ho_e = str(holdout_cfg.get("eval_end") or "2026-08-31")
            ho_base = _simulate_right_trend_portfolio(ho_ds, baseline_spec, cost_multiplier=1.5, eval_start=ho_s, eval_end=ho_e)
            ho_full = _simulate_right_trend_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start=ho_s, eval_end=ho_e)
            ho_oos = _simulate_right_trend_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start="2020-09-01", eval_end="2024-07-31")
            ho_main = _simulate_right_trend_portfolio(ho_ds, cand_spec, cost_multiplier=1.5, eval_start="2024-08-01", eval_end="2026-08-31")
            ho_max_dd = float(holdout_cfg.get("max_drawdown", max_dd))
            ho_passed = (
                (ho_full["net_pnl"] or 0.0) > 0.0
                and (ho_full["max_drawdown"] or 0.0) <= ho_max_dd
                and (ho_full["net_pnl_ex_top1"] or 0.0) > 0.0
                and (ho_main["net_pnl"] or 0.0) > 0.0
                and (ho_oos["net_pnl"] or 0.0) > 0.0
            )
            holdout_block = {
                "status": "ok",
                "pool_role": "validation_holdout",
                "label": str(holdout_cfg.get("label") or "独立验证池盲测（0 重叠 60 股）"),
                "data_source": ho_src,
                "window": f"{ho_full['eval_start']}..{ho_full['eval_end']}",
                "passed": bool(ho_passed),
                "stress_1_5x_net_pnl": ho_full["net_pnl"],
                "max_drawdown": ho_full["max_drawdown"],
                "closed_trades": ho_full["closed_trades"],
                "win_rate": ho_full["win_rate"],
                "realized_payoff": ho_full["realized_payoff"],
                "closed_expectancy": ho_full["closed_expectancy"],
                "top1_profit_share": ho_full["top1_profit_share"],
                "net_pnl_ex_top1": ho_full["net_pnl_ex_top1"],
                "baseline_1_5x_net_pnl": ho_base["net_pnl"],
                "oos_20_24_1_5x": ho_oos["net_pnl"],
                "oos_20_24_dd": ho_oos["max_drawdown"],
                "main_24_26_1_5x": ho_main["net_pnl"],
                "main_24_26_dd": ho_main["max_drawdown"],
            }

    delta_net = _round((cand["net_pnl"] or 0.0) - (base["net_pnl"] or 0.0), 2)
    delta_exp = _round((cand["closed_expectancy"] or 0.0) - (base["closed_expectancy"] or 0.0), 2)
    gates = [
        {"name": "T-1 因果截断校验", "passed": causality_ok, "actual": causality_ok, "required": True},
        {"name": "1.5x 成本压力净利", "passed": (stress["net_pnl"] or 0.0) > 0.0, "actual": stress["net_pnl"], "required": "> 0"},
        {"name": "已平仓样本数", "passed": cand["closed_trades"] >= min_trades, "actual": cand["closed_trades"], "required": f">= {min_trades}"},
        {"name": "单笔期望", "passed": (cand["closed_expectancy"] or 0.0) > min_expectancy, "actual": cand["closed_expectancy"], "required": f"> {min_expectancy}"},
        {"name": "右侧盈亏比", "passed": (cand["realized_payoff"] or 0.0) >= min_payoff, "actual": cand["realized_payoff"], "required": f">= {min_payoff}"},
        {"name": "最大回撤上限", "passed": (stress["max_drawdown"] or 0.0) <= max_dd, "actual": stress["max_drawdown"], "required": f"<= {max_dd}"},
        {"name": "多周期子窗稳健", "passed": pos_subs >= min_pos_sub, "actual": f"{pos_subs}/4 (胜基线 {beat_subs}/4)", "required": f"盈利>={min_pos_sub}/4"},
        {"name": "单股集中度护栏", "passed": (cand["top1_profit_share"] or 0.0) <= max_top1_share and (cand["net_pnl_ex_top1"] or 0.0) > 0.0, "actual": f"Top1 {(cand['top1_profit_share'] or 0)*100:.1f}% / 剔除后 {cand['net_pnl_ex_top1']}", "required": f"<={max_top1_share*100:.0f}% 且剔除后>0"},
    ]
    if oos_block:
        gates.append(
            {
                "name": "设计池远期窗复核 (2020–2024)",
                "passed": bool(oos_block["passed"]),
                "actual": f"1.5x {oos_block['stress_1_5x_net_pnl']:+.0f} · DD {oos_block['max_drawdown']*100:.1f}% · 子窗 {oos_block['positive_subwindows']}/4",
                "required": f"1.5x>0, DD<={max_dd*100:.0f}%, 子窗>=2/4, 剔Top1>0",
            }
        )
    if holdout_block:
        gates.append(
            {
                "name": "独立验证池盲测 (三池协议 · 0重叠60股)",
                "passed": bool(holdout_block["passed"]),
                "actual": f"6年1.5x {holdout_block['stress_1_5x_net_pnl']:+.0f} · DD {holdout_block['max_drawdown']*100:.1f}% · 20-24 {holdout_block['oos_20_24_1_5x']:+.0f} · 剔Top1 {holdout_block['net_pnl_ex_top1']:+.0f}",
                "required": f"6年>0, 20-24>0, 24-26>0, DD<={max_dd*100:.0f}%, 剔Top1>0",
            }
        )
    else:
        # Three-pool discipline: candidates without an independent validation holdout pool cannot graduate to GO
        gates.append(
            {
                "name": "独立验证池盲测 (三池协议)",
                "passed": False,
                "actual": "未配置独立验证池（仅设计池样本内评估，上限 RE_ESTIMATE）",
                "required": "必须通过独立验证池盲测方可晋级 GO",
            }
        )

    failures = [f"{g['name']}未达标（实测 {g['actual']}，要求 {g['required']}）" for g in gates if not g["passed"]]
    all_passed = all(g["passed"] for g in gates)
    if not causality_ok:
        verdict = "FAIL_CLOSED"
    elif all_passed:
        verdict = "GO"
    elif (stress["net_pnl"] or 0.0) > 0.0 or (oos_block and (oos_block["stress_1_5x_net_pnl"] or 0.0) > 0.0):
        verdict = "RE_ESTIMATE"
    else:
        verdict = "NO_EFFECT"

    oos_bonus = min(35.0, max(-25.0, float((oos_block or {}).get("stress_1_5x_net_pnl") or 0.0) / 2500.0)) if oos_block else 0.0
    ho_bonus = min(25.0, max(-30.0, float((holdout_block or {}).get("stress_1_5x_net_pnl") or 0.0) / 3000.0)) if holdout_block else 0.0
    score = _round(
        (float(stress["net_pnl"] or 0.0) / 3000.0)
        + oos_bonus
        + ho_bonus
        + (float(cand["realized_payoff"] or 0.0) * 6.0)
        - (float(stress["max_drawdown"] or 0.0) * 80.0)
        + (18.0 if all_passed else 0.0),
        3,
    )
    summary = (
        f"[{verdict}] 设计池主窗 1.5x {stress['net_pnl']:+.0f}（DD {stress['max_drawdown']*100:.1f}% · {cand['closed_trades']}笔 · 盈亏比 {cand['realized_payoff']:.2f}）"
        + (f" ｜ 设计池20-24 {oos_block['stress_1_5x_net_pnl']:+.0f}（DD {oos_block['max_drawdown']*100:.1f}%）" if oos_block else "")
        + (f" ｜ 独立验证池6年 {holdout_block['stress_1_5x_net_pnl']:+.0f}（DD {holdout_block['max_drawdown']*100:.1f}% · 20-24 {holdout_block['oos_20_24_1_5x']:+.0f} · {'通过' if holdout_block['passed'] else '未达标'}）" if holdout_block else " ｜ 缺独立验证池")
    )
    from .strategy_factory import equity_to_daily_returns

    rt_eq = stress.get("daily_equity") or cand.get("daily_equity") or []
    return {
        "schema": SCHEMA,
        "verifier_id": "right_trend_v1",
        "data_source": source_label,
        "passed": all_passed,
        "verdict": verdict,
        "score": score,
        "summary": summary,
        "metrics": {
            **{k: v for k, v in cand.items() if k not in {"signal_days", "trade_pnls", "daily_equity", "closed_trade_log", "open_positions", "pending_orders", "subwindows"}},
            "max_drawdown": stress["max_drawdown"],
            "stress_1_5x_net_pnl": stress["net_pnl"],
            "positive_subwindows": pos_subs,
            "beat_baseline_subwindows": beat_subs,
            "trade_t_stat": _trade_t_stat(cand["trade_pnls"]),
        },
        "baseline_metrics": {
            "net_pnl": base["net_pnl"],
            "max_drawdown": base["max_drawdown"],
            "closed_trades": base["closed_trades"],
            "win_rate": base["win_rate"],
            "realized_payoff": base["realized_payoff"],
            "closed_expectancy": base["closed_expectancy"],
        },
        "increment": {"delta_net_pnl": delta_net, "delta_expectancy": delta_exp},
        "daily_returns": equity_to_daily_returns(rt_eq),
        "subwindows": paired_subs,
        "oos_validation": oos_block,
        "holdout_validation": holdout_block,
        "gates": gates,
        "checks": [
            {"name": "T-1 因果截断校验", "passed": causality_ok, "detail": f"截断日 {mid_day} 前信号一致 ({len(full_prefix)} 条)"},
            {"name": "A 股执行阻断统计", "passed": True, "detail": f"涨跌停/停牌阻塞 {cand['blocked_fills']} 次"},
        ],
        "failure_reasons": failures,
    }


def verify_physics_envelope(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Deterministic engineering & physics envelope verifier with tolerance margin checks.

    Evaluates numeric metrics in `candidate_spec` (either under `candidate_spec["metrics"]` or
    top-level numeric keys) against `contract["verifier_config"]["constraints"]`.
    Each constraint supports:
      {"metric": str, "label": str, "op": "<="|">="|"<"|">"|"between",
       "limit": float (or "low"/"high"), "unit": str, "hard": bool, "tolerance_pct": float}
    """
    vcfg = contract.get("verifier_config") or {}
    constraints = vcfg.get("constraints") or []
    spec_metrics_raw = candidate_spec.get("metrics") if isinstance(candidate_spec.get("metrics"), dict) else {}
    measured: dict[str, float] = {}
    for src in (candidate_spec, spec_metrics_raw):
        if not isinstance(src, dict):
            continue
        for k, v in src.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                measured[str(k)] = float(v)

    # Support optional safe derived formulas in verifier_config.derived_formulas
    derived_formulas = vcfg.get("derived_formulas") or {}
    if isinstance(derived_formulas, dict):
        for name, expr in derived_formulas.items():
            if str(name) not in measured and isinstance(expr, str) and expr.strip():
                try:
                    measured[str(name)] = _safe_eval_expr(expr, measured)
                except Exception:
                    pass

    default_tol = float((contract.get("gates") or {}).get("min_margin_pct", vcfg.get("min_margin_pct", 5.0)))
    if not constraints:
        if not measured:
            return {
                "schema": SCHEMA,
                "verifier_id": "physics_envelope_v1",
                "passed": False,
                "verdict": "FAIL_CLOSED",
                "score": -100.0,
                "summary": "候选方案缺少可核验的物理/工程数值参数（metrics 为空），已拒绝放行。",
                "metrics": {"constraints_passed": 0, "constraints_total": 0},
                "gates": [{"name": "物理数值 spec 非空校验", "passed": False, "actual": "empty", "threshold": ">=1 numeric metric"}],
                "checks": [],
                "failure_reasons": ["未提供可核验的数值指标字段"],
            }
        return {
            "schema": SCHEMA,
            "verifier_id": "physics_envelope_v1",
            "passed": True,
            "verdict": "RE_ESTIMATE",
            "score": 45.0,
            "summary": f"已记录 {len(measured)} 项数值指标，但课题契约尚未配置包络硬约束列表（verifier_config.constraints）。",
            "metrics": {**measured, "constraints_passed": 0, "constraints_total": 0},
            "gates": [{"name": "契约约束配置完备性", "passed": False, "actual": "0 constraints", "threshold": ">=1 constraint"}],
            "checks": [],
            "failure_reasons": ["请在课题契约 verifier_config.constraints 中补充硬约束上下界"],
        }

    gates: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    missing_fields: list[str] = []
    hard_violations = 0
    soft_violations = 0
    passed_count = 0
    margins: list[float] = []

    for c in constraints:
        if not isinstance(c, dict):
            continue
        metric_key = str(c.get("metric") or "").strip()
        if not metric_key:
            continue
        label = str(c.get("label") or metric_key)
        op = str(c.get("op") or "<=").strip()
        unit = str(c.get("unit") or "").strip()
        hard = bool(c.get("hard", True))
        tol_pct = float(c.get("tolerance_pct", default_tol))

        if metric_key not in measured:
            missing_fields.append(metric_key)
            failures.append(f"缺少必填物理量 `{metric_key}`（{label}）")
            gates.append({"name": label, "passed": False, "actual": "缺失", "threshold": f"{op} {c.get('limit', c.get('low'))} {unit}".strip()})
            continue

        val = measured[metric_key]
        ok = False
        margin_pct = 0.0
        thresh_txt = ""

        if op == "<=":
            lim = float(c["limit"])
            ok = val <= lim + 1e-12
            denom = max(abs(lim), 1e-9)
            margin_pct = ((lim - val) / denom) * 100.0
            thresh_txt = f"<= {lim:g} {unit}".strip()
        elif op == "<":
            lim = float(c["limit"])
            ok = val < lim
            denom = max(abs(lim), 1e-9)
            margin_pct = ((lim - val) / denom) * 100.0
            thresh_txt = f"< {lim:g} {unit}".strip()
        elif op == ">=":
            lim = float(c["limit"])
            ok = val >= lim - 1e-12
            denom = max(abs(lim), 1e-9)
            margin_pct = ((val - lim) / denom) * 100.0
            thresh_txt = f">= {lim:g} {unit}".strip()
        elif op == ">":
            lim = float(c["limit"])
            ok = val > lim
            denom = max(abs(lim), 1e-9)
            margin_pct = ((val - lim) / denom) * 100.0
            thresh_txt = f"> {lim:g} {unit}".strip()
        elif op == "between":
            lo = float(c["low"])
            hi = float(c["high"])
            ok = (lo - 1e-12) <= val <= (hi + 1e-12)
            span = max(hi - lo, 1e-9)
            margin_pct = (min(val - lo, hi - val) / span) * 100.0
            thresh_txt = f"[{lo:g}, {hi:g}] {unit}".strip()
        else:
            missing_fields.append(metric_key)
            failures.append(f"不支持的约束操作符 `{op}`（{label}）")
            continue

        margins.append(margin_pct)
        actual_txt = f"{val:g} {unit}".strip()
        gates.append({"name": label, "passed": ok, "actual": actual_txt, "threshold": thresh_txt})
        checks.append(
            {
                "name": f"{label} 安全裕度",
                "passed": ok and margin_pct >= tol_pct,
                "detail": f"实测 {actual_txt} vs 边界 {thresh_txt}（裕度 {margin_pct:+.1f}%，要求 >= {tol_pct:.1f}%）",
            }
        )
        if ok:
            passed_count += 1
        else:
            if hard:
                hard_violations += 1
                failures.append(f"{label} 越界：实测 {actual_txt} 不满足硬边界 {thresh_txt}")
            else:
                soft_violations += 1
                failures.append(f"{label} 未达目标：实测 {actual_txt}（建议 {thresh_txt}）")

    total = len(gates)
    min_margin = round(min(margins), 2) if margins else -100.0
    margin_ok = bool(margins) and min_margin >= default_tol

    if missing_fields:
        verdict = "FAIL_CLOSED"
        passed = False
        score = round(-40.0 - 10.0 * len(missing_fields), 2)
        summary = f"输入口径缺失（缺 {len(missing_fields)} 项物理量：{', '.join(missing_fields[:4])}），Fail-Closed 拦截。"
    elif hard_violations > 0:
        verdict = "NO_EFFECT"
        passed = False
        ratio = passed_count / max(total, 1)
        score = round(ratio * 45.0 - hard_violations * 18.0, 2)
        summary = f"证伪淘汰：{passed_count}/{total} 项满足，触发 {hard_violations} 项物理硬边界越界（最小裕度 {min_margin:+.1f}%）。"
    elif soft_violations > 0 or not margin_ok:
        verdict = "RE_ESTIMATE"
        passed = False
        score = round(62.0 + max(0.0, min(18.0, min_margin)), 2)
        if not margin_ok:
            failures.append(f"工艺容差裕度偏紧：最小安全裕度 {min_margin:+.1f}% < 阈值 {default_tol:.1f}%")
        summary = f"硬边界全部满足（{passed_count}/{total}），但最小容差裕度 {min_margin:+.1f}% 偏紧或存在软约束偏差，建议收紧稳健性后复测。"
    else:
        verdict = "GO"
        passed = True
        score = round(min(100.0, 82.0 + min(18.0, min_margin * 0.45)), 2)
        summary = f"物理包络全项放行（{passed_count}/{total}），最小工艺容差裕度 {min_margin:+.1f}% >= {default_tol:.1f}%。"

    return {
        "schema": SCHEMA,
        "verifier_id": "physics_envelope_v1",
        "passed": passed,
        "verdict": verdict,
        "score": score,
        "summary": summary,
        "metrics": {
            **{k: _round(v, 5) for k, v in measured.items()},
            "constraints_passed": passed_count,
            "constraints_total": total,
            "hard_violations": hard_violations,
            "min_margin_pct": min_margin,
            "robustness_margin_passed": margin_ok,
        },
        "gates": gates,
        "checks": checks,
        "failure_reasons": failures,
    }


def run_verifier(
    verifier_id: str,
    candidate_spec: dict[str, Any],
    contract: dict[str, Any],
    *,
    allowed_roots: list[Path] | None = None,
) -> dict[str, Any]:
    if verifier_id == "osc_e2a2b1c_lab":
        return verify_osc_e2a2b1c(candidate_spec, contract)
    if verifier_id == "right_trend_v1":
        return verify_right_trend(candidate_spec, contract)
    if verifier_id == "walk_forward_v1":
        from .walk_forward_verifier import verify_walk_forward

        return verify_walk_forward(candidate_spec, contract)
    if verifier_id == "network_topology_v1":
        return verify_network_topology(candidate_spec, contract)
    if verifier_id == "math_counterexample_v1":
        return verify_math_counterexample(candidate_spec, contract)
    if verifier_id == "learning_rubric_v1":
        return verify_learning_rubric(candidate_spec, contract)
    if verifier_id == "physics_envelope_v1":
        return verify_physics_envelope(candidate_spec, contract)
    if verifier_id == "external_python_v1":
        return verify_external_python(candidate_spec, contract, allowed_roots=allowed_roots or [])
    raise ValueError(f"未知验证器类型: {verifier_id}")
