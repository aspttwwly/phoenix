from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd


DEFAULT_CONFIG_PATH = Path(__file__).with_name("permission_layer_left.json")
STATE_SCORE_MAP = {"green": 100.0, "yellow": 60.0, "red": 20.0}
STATE_RANK = {"normal": 0, "selective": 1, "wait": 2}


def load_state_config(config_path=None):
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _safe_float(value, default=np.nan):
    try:
        out = float(value)
    except Exception:
        return default
    return out if np.isfinite(out) else default


def _safe_ratio(num, den, neutral=0.5):
    den = float(den)
    if den <= 0:
        return float(neutral)
    return float(num) / den


def _safe_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return int(default)


def _state_higher_is_better(value, yellow_floor, green_floor):
    if not np.isfinite(value):
        return "yellow", 60.0
    if value >= green_floor:
        return "green", 100.0
    if value >= yellow_floor:
        return "yellow", 60.0
    return "red", 20.0


def _state_lower_is_better(value, green_ceiling, yellow_ceiling):
    if not np.isfinite(value):
        return "yellow", 60.0
    if value <= green_ceiling:
        return "green", 100.0
    if value <= yellow_ceiling:
        return "yellow", 60.0
    return "red", 20.0


def _grade_rank(grade):
    return {"C": 0, "B": 1, "A": 2}.get(str(grade or "").upper(), 0)


def _max_state(a, b):
    return a if STATE_RANK.get(str(a), 0) >= STATE_RANK.get(str(b), 0) else b


def _downgrade_state(state, steps=1):
    order = ["normal", "selective", "wait"]
    try:
        idx = order.index(str(state or "normal"))
    except ValueError:
        idx = 0
    return order[min(len(order) - 1, idx + max(1, int(steps)))]


def pointer_text(state):
    return {
        "normal": "正常交易",
        "selective": "选择性交易",
        "wait": "等待期",
    }.get(str(state or "normal"), "正常交易")


def load_state_history(path):
    file_path = Path(path)
    if not file_path.exists():
        return []
    rows = []
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    rows.sort(key=lambda x: str(x.get("date", "")))
    return rows


def append_state_history(path, payload):
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")


def write_latest_state(path, payload):
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def extract_indicator_state_streak(history, symbol, indicator_key, target_state):
    streak = 0
    for item in reversed(history):
        symbols = item.get("symbols", {}) or {}
        indicators = ((symbols.get(symbol, {}) or {}).get("indicators", {}) or {})
        state = str((indicators.get(indicator_key, {}) or {}).get("state", ""))
        if state == target_state:
            streak += 1
        else:
            break
    return streak


def extract_global_indicator_streak(history, indicator_key, allowed_states):
    allowed_states = set(allowed_states or [])
    streak = 0
    for item in reversed(history):
        global_ind = (item.get("global", {}) or {}).get("indicators", {}) or {}
        state = str((global_ind.get(indicator_key, {}) or {}).get("state", ""))
        if state in allowed_states:
            streak += 1
        else:
            break
    return streak


def collect_entry_events(df, features, config):
    open_ = df["open"].to_numpy(dtype=float)
    close = np.asarray(features["close"], dtype=float)
    high = np.asarray(features["high"], dtype=float)
    low = np.asarray(features["low"], dtype=float)
    atrv = np.asarray(features["atr"], dtype=float)
    entry_half = np.asarray(features["entry_half"], dtype=bool)

    windows = config.get("windows", {})
    follow_days = _safe_int(windows.get("followthrough_days"), 5)
    fast_days = _safe_int(windows.get("fast_days"), 10)
    success_atr_mult = _safe_float(windows.get("success_atr_mult"), 0.8)
    failure_atr_mult = _safe_float(windows.get("failure_atr_mult"), 1.0)

    events = []
    idxs = np.where(entry_half)[0]
    for idx in idxs:
        exec_idx = idx + 1
        if exec_idx >= len(df):
            continue
        entry_price = float(open_[exec_idx])
        entry_atr = float(atrv[idx]) if idx < len(atrv) else np.nan
        if not np.isfinite(entry_price) or entry_price <= 0 or not np.isfinite(entry_atr) or entry_atr <= 0:
            continue

        follow_end = min(len(df) - 1, exec_idx + follow_days - 1)
        if follow_end < exec_idx:
            continue
        follow_high = float(np.nanmax(high[exec_idx:follow_end + 1]))
        follow_low = float(np.nanmin(low[exec_idx:follow_end + 1]))
        follow_close = float(close[follow_end])
        success = bool(
            follow_high >= entry_price + success_atr_mult * entry_atr
            and follow_close >= entry_price
        )
        fail = bool(
            (follow_high < entry_price + 0.5 * entry_atr)
            and (
                follow_low <= entry_price - failure_atr_mult * entry_atr
                or follow_close < entry_price
            )
        )

        stale = False
        fast_end = exec_idx + fast_days - 1
        if fast_days > 0 and fast_end < len(df):
            fast_high = float(np.nanmax(high[exec_idx:fast_end + 1]))
            fast_close = float(close[fast_end])
            stale = bool(
                fast_high < entry_price + success_atr_mult * entry_atr
                and fast_close < entry_price
            )

        events.append(
            {
                "signal_idx": int(idx),
                "exec_idx": int(exec_idx),
                "entry_price": entry_price,
                "entry_atr": entry_atr,
                "success": success,
                "fail": fail,
                "stale": stale,
            }
        )
    return events


def derive_signal_grade(params_entry, config):
    if not params_entry:
        return {
            "grade": "A",
            "reason": "缺少评分元数据，沿用执行层兼容默认A",
            "selection_hint": "",
            "final_score": None,
            "metric_score": None,
            "dense_region_score": None,
            "calmar": None,
            "sharpe": None,
            "hit_rate": None,
            "r_squared": None,
            "n_trades": None,
        }

    metrics = deepcopy(((params_entry or {}).get("backtest_metrics") or {}))
    selection_hint = str(
        metrics.get("selection_hint")
        or metrics.get("M_selection_hint")
        or params_entry.get("selection_hint", "")
    ).strip()
    final_score = _safe_float(
        metrics.get("final_score", metrics.get("M_final_score", params_entry.get("final_score")))
    )
    metric_score = _safe_float(metrics.get("metric_score", metrics.get("M_metric_score")))
    dense_region_score = _safe_float(metrics.get("dense_region_score", metrics.get("M_dense_region_score")))
    calmar = _safe_float(metrics.get("calmar", metrics.get("M_calmar")))
    sharpe = _safe_float(metrics.get("sharpe", metrics.get("M_sharpe")))
    hit_rate = _safe_float(metrics.get("hit_rate", metrics.get("M_hit_rate")))
    r_squared = _safe_float(metrics.get("r_squared", metrics.get("M_r_squared")))
    n_trades = _safe_float(metrics.get("n_trades", metrics.get("M_n_trades")))

    a_hints = {"高分密集核心", "指标冠军且位于密集核心"}
    b_hints = {"高分候选", "指标冠军"}

    if selection_hint in a_hints or (np.isfinite(final_score) and final_score >= 75.0):
        grade = "A"
        reason = f"selection_hint={selection_hint or 'A规则'} final_score={final_score:.2f}" if np.isfinite(final_score) else f"selection_hint={selection_hint}"
    elif selection_hint in b_hints or (np.isfinite(final_score) and final_score >= 60.0):
        grade = "B"
        reason = f"selection_hint={selection_hint or 'B规则'} final_score={final_score:.2f}" if np.isfinite(final_score) else f"selection_hint={selection_hint}"
    elif np.isfinite(final_score):
        grade = "C"
        reason = f"final_score={final_score:.2f}"
    else:
        fallback_cfg = (config or {}).get("signal_grade", {}).get("fallback_metrics", {})
        votes_a = 0
        votes_b = 0
        for name, value in (("calmar", calmar), ("sharpe", sharpe), ("hit_rate", hit_rate), ("r_squared", r_squared)):
            if np.isfinite(value) and value >= _safe_float((fallback_cfg.get("A", {}) or {}).get(name), np.inf):
                votes_a += 1
            if np.isfinite(value) and value >= _safe_float((fallback_cfg.get("B", {}) or {}).get(name), np.inf):
                votes_b += 1
        if votes_a >= _safe_int((fallback_cfg.get("A", {}) or {}).get("min_votes"), 3):
            grade = "A"
        elif votes_b >= _safe_int((fallback_cfg.get("B", {}) or {}).get("min_votes"), 2):
            grade = "B"
        else:
            grade = "C"
        reason = f"fallback calmar={calmar:.2f} sharpe={sharpe:.2f} hit_rate={hit_rate:.3f} r2={r_squared:.3f}"

    return {
        "grade": grade,
        "reason": reason,
        "selection_hint": selection_hint,
        "final_score": None if not np.isfinite(final_score) else round(final_score, 4),
        "metric_score": None if not np.isfinite(metric_score) else round(metric_score, 4),
        "dense_region_score": None if not np.isfinite(dense_region_score) else round(dense_region_score, 4),
        "calmar": None if not np.isfinite(calmar) else round(calmar, 4),
        "sharpe": None if not np.isfinite(sharpe) else round(sharpe, 4),
        "hit_rate": None if not np.isfinite(hit_rate) else round(hit_rate, 4),
        "r_squared": None if not np.isfinite(r_squared) else round(r_squared, 4),
        "n_trades": None if not np.isfinite(n_trades) else round(n_trades, 4),
    }


def _extract_history_values(history, indicator_key, scope="symbols", value_key="smoothed_value", train_days=60):
    rows = history[-int(train_days):] if train_days > 0 else history
    values = []
    sizes = []
    if scope == "global":
        for item in rows:
            ind = ((item.get("global", {}) or {}).get("indicators", {}) or {}).get(indicator_key, {}) or {}
            val = _safe_float(ind.get(value_key))
            n = _safe_float(ind.get("sample_size"), 0.0)
            if np.isfinite(val):
                values.append(val)
                sizes.append(max(0.0, n))
    else:
        for item in rows:
            for sym_data in ((item.get("symbols", {}) or {}).values()):
                ind = ((sym_data.get("indicators", {}) or {}).get(indicator_key, {}) or {})
                val = _safe_float(ind.get(value_key))
                n = _safe_float(ind.get("sample_size"), 0.0)
                if np.isfinite(val):
                    values.append(val)
                    sizes.append(max(0.0, n))
    return values, sizes


def _estimate_beta_prior(history, indicator_key, scope, default_mean, config):
    smoothing_cfg = (config or {}).get("smoothing", {})
    train_days = _safe_int(smoothing_cfg.get("train_window_days"), 60)
    prior_strength = max(1.0, _safe_float(smoothing_cfg.get("prior_strength"), 8.0))
    values, sizes = _extract_history_values(history, indicator_key, scope=scope, train_days=train_days)

    if values and np.sum(sizes) > 0:
        weighted_mean = float(np.average(np.asarray(values, dtype=float), weights=np.asarray(sizes, dtype=float)))
    elif values:
        weighted_mean = float(np.mean(np.asarray(values, dtype=float)))
    else:
        weighted_mean = float(default_mean)

    weighted_mean = min(0.999, max(0.001, weighted_mean))
    return weighted_mean * prior_strength, (1.0 - weighted_mean) * prior_strength, weighted_mean


def _calibrate_thresholds(history, indicator_key, defaults, higher_is_better, scope, config):
    calibration_cfg = (config or {}).get("calibration", {})
    if not calibration_cfg.get("enabled", True):
        return dict(defaults), "fixed"

    train_days = _safe_int(calibration_cfg.get("train_window_days"), 60)
    min_values = _safe_int(calibration_cfg.get("min_history_values"), 30)
    values, _ = _extract_history_values(history, indicator_key, scope=scope, train_days=train_days)
    arr = np.asarray([v for v in values if np.isfinite(v)], dtype=float)
    if len(arr) < min_values:
        return dict(defaults), "fixed"

    indicator_cfg = ((calibration_cfg.get("indicators", {}) or {}).get(indicator_key, {}) or {})
    if higher_is_better:
        yellow_q = _safe_float(indicator_cfg.get("yellow_quantile"), 0.35)
        green_q = _safe_float(indicator_cfg.get("green_quantile"), 0.65)
        return {
            "yellow_floor": float(np.quantile(arr, yellow_q)),
            "green_floor": float(np.quantile(arr, green_q)),
        }, f"rolling_quantile_{train_days}d"
    green_q = _safe_float(indicator_cfg.get("green_quantile"), 0.35)
    yellow_q = _safe_float(indicator_cfg.get("yellow_quantile"), 0.65)
    return {
        "green_ceiling": float(np.quantile(arr, green_q)),
        "yellow_ceiling": float(np.quantile(arr, yellow_q)),
    }, f"rolling_quantile_{train_days}d"


def _build_indicator_result(
    indicator_key,
    raw_value,
    sample_size,
    defaults,
    higher_is_better,
    history,
    scope,
    config,
    prev_state="",
):
    smoothing_cfg = (config or {}).get("smoothing", {})
    min_sample = _safe_int(((smoothing_cfg.get("min_sample", {}) or {}).get(indicator_key)), 3)
    alpha, beta, prior_mean = _estimate_beta_prior(
        history=history,
        indicator_key=indicator_key,
        scope=scope,
        default_mean=raw_value if np.isfinite(raw_value) else 0.5,
        config=config,
    )
    raw_for_smooth = raw_value if np.isfinite(raw_value) else prior_mean
    success = float(raw_for_smooth) * float(max(sample_size, 0))
    smoothed_value = (success + alpha) / max(1.0, float(sample_size) + alpha + beta)
    thresholds, threshold_source = _calibrate_thresholds(
        history=history,
        indicator_key=indicator_key,
        defaults=defaults,
        higher_is_better=higher_is_better,
        scope=scope,
        config=config,
    )

    if higher_is_better:
        state, score = _state_higher_is_better(
            smoothed_value,
            thresholds["yellow_floor"],
            thresholds["green_floor"],
        )
    else:
        state, score = _state_lower_is_better(
            smoothed_value,
            thresholds["green_ceiling"],
            thresholds["yellow_ceiling"],
        )

    state_source = "smoothed"
    uncertainty = False
    effective_weight = 1.0
    if sample_size < min_sample:
        uncertainty = True
        effective_weight = max(0.25, float(sample_size) / max(1.0, float(min_sample)))
        if str(prev_state or "") in STATE_SCORE_MAP:
            state = str(prev_state)
            score = STATE_SCORE_MAP[state]
            state_source = "previous_state"
        elif sample_size <= 0:
            state = "yellow"
            score = STATE_SCORE_MAP["yellow"]
            state_source = "neutral_low_sample"

    return {
        "raw_value": None if not np.isfinite(raw_value) else round(float(raw_value), 6),
        "smoothed_value": None if not np.isfinite(smoothed_value) else round(float(smoothed_value), 6),
        "state": state,
        "score": float(score),
        "sample_size": int(max(0, sample_size)),
        "effective_weight": round(float(effective_weight), 4),
        "thresholds": {k: round(float(v), 6) for k, v in thresholds.items()},
        "threshold_source": threshold_source,
        "alpha": round(float(alpha), 6),
        "beta": round(float(beta), 6),
        "prior_mean": round(float(prior_mean), 6),
        "uncertain": bool(uncertainty),
        "state_source": state_source,
    }


def compute_global_aqi(trades_df, history, config):
    trades = trades_df.copy() if isinstance(trades_df, pd.DataFrame) else pd.DataFrame()
    trades["return_pct"] = pd.to_numeric(trades.get("return_pct"), errors="coerce")
    if "exit_date" in trades.columns:
        trades["exit_date"] = pd.to_datetime(trades.get("exit_date"), errors="coerce")
        trades = trades[trades["exit_date"].notna()].sort_values("exit_date")
    if "stage" in trades.columns:
        st = pd.to_numeric(trades.get("stage"), errors="coerce")
        trades = trades[st.isna() | (st <= 0.5 + 1e-12)]

    lookback = _safe_int(((config.get("windows", {}) or {}).get("aqi_trade_lookback")), 20)
    recent = trades.tail(lookback).copy()
    sample_size = int(len(recent))
    raw_value = float((recent["return_pct"] > 0).mean()) if sample_size else np.nan

    thresholds = ((config.get("thresholds", {}) or {}).get("action_quality_index", {}) or {})
    prev_state = ""
    if history:
        prev_state = str((((history[-1].get("global", {}) or {}).get("indicators", {}) or {}).get("action_quality_index", {}) or {}).get("state", ""))
    result = _build_indicator_result(
        indicator_key="action_quality_index",
        raw_value=raw_value,
        sample_size=sample_size,
        defaults={
            "yellow_floor": _safe_float(thresholds.get("yellow_floor"), 0.45),
            "green_floor": _safe_float(thresholds.get("green_floor"), 0.60),
        },
        higher_is_better=True,
        history=history,
        scope="global",
        config=config,
        prev_state=prev_state,
    )
    result["avg_return_pct"] = None if sample_size <= 0 else round(float(recent["return_pct"].mean()), 6)
    result["loss_count"] = int((recent["return_pct"] <= 0).sum()) if sample_size else 0
    return result, recent


def compute_recent_trade_rule(recent_final_trades):
    if recent_final_trades is None or recent_final_trades.empty:
        return {
            "trigger_selective": False,
            "avg_return_pct": np.nan,
            "loss_count": 0,
            "sample_size": 0,
        }
    recent = recent_final_trades.tail(5).copy()
    returns = pd.to_numeric(recent.get("return_pct"), errors="coerce").dropna()
    loss_count = int((returns <= 0).sum()) if len(returns) else 0
    avg_return = float(returns.mean()) if len(returns) else np.nan
    return {
        "trigger_selective": bool(len(returns) >= 3 and loss_count >= 3 and avg_return <= -2.0),
        "avg_return_pct": avg_return,
        "loss_count": loss_count,
        "sample_size": int(len(returns)),
    }


def build_controls(final_state, signal_grade, config, force_disable_add=False):
    controls_cfg = (config.get("controls", {}) or {})
    state_cfg = (controls_cfg.get(final_state, {}) or {})
    allowed_signal_grades = [str(x).upper() for x in state_cfg.get("allowed_signal_grades", ["A", "B"])]
    allow_new_open = str(signal_grade or "").upper() in allowed_signal_grades
    allow_add = (
        final_state == "normal"
        and str(signal_grade or "").upper() in [str(x).upper() for x in state_cfg.get("allow_add_grades", ["A"])]
        and not force_disable_add
    )
    return {
        "allow_new_open": bool(allow_new_open),
        "allow_add": bool(allow_add),
        "max_total_exposure": round(float(state_cfg.get("max_total_exposure", 1.0)), 4),
        "max_single_position": round(float(state_cfg.get("max_single_position", 1.0)), 4),
        "allowed_signal_grades": allowed_signal_grades,
    }


def evaluate_permission(symbol, df, features, state, params, config, params_entry=None, market_context=None):
    config = config or load_state_config()
    history = list((market_context or {}).get("state_history") or [])
    thresholds = config.get("thresholds", {}) or {}
    weights = config.get("weights", {}) or {}
    enabled_indicators = set(config.get("enabled_indicators") or [
        "trend_structure_integrity",
        "followthrough_rate",
        "false_rebound_rate",
        "action_quality_index",
        "holding_decay_pressure",
    ])

    bounced = np.asarray(features["bounced"], dtype=bool)
    macd_ok = np.asarray(features["macd_ok"], dtype=bool)
    entry_half = np.asarray(features["entry_half"], dtype=bool)

    structure_days = _safe_int((config.get("windows", {}) or {}).get("structure_days"), 10)
    raw_window = (bounced & macd_ok)[-structure_days:]
    entry_window = entry_half[-structure_days:]
    tsi_raw = _safe_ratio(entry_window.sum(), raw_window.sum(), neutral=0.5)
    prev_tsi_state = str(
        ((((history[-1].get("symbols", {}) or {}).get(symbol, {}) or {}).get("indicators", {}) or {}).get(
            "trend_structure_integrity",
            {},
        ).get("state", ""))
    ) if history else ""
    tsi_indicator = _build_indicator_result(
        indicator_key="trend_structure_integrity",
        raw_value=tsi_raw,
        sample_size=int(raw_window.sum()),
        defaults={
            "yellow_floor": _safe_float(((thresholds.get("trend_structure_integrity", {}) or {}).get("yellow_floor")), 0.35),
            "green_floor": _safe_float(((thresholds.get("trend_structure_integrity", {}) or {}).get("green_floor")), 0.60),
        },
        higher_is_better=True,
        history=history,
        scope="symbols",
        config=config,
        prev_state=prev_tsi_state,
    )

    events = collect_entry_events(df, features, config)
    follow_days = _safe_int((config.get("windows", {}) or {}).get("followthrough_days"), 5)
    completed = [e for e in events if e["exec_idx"] + follow_days - 1 < len(df)]
    lookback = _safe_int((config.get("windows", {}) or {}).get("event_lookback"), 8)
    recent_events = completed[-lookback:]

    efr_raw = float(np.mean([e["success"] for e in recent_events])) if recent_events else np.nan
    prev_efr_state = str(
        ((((history[-1].get("symbols", {}) or {}).get(symbol, {}) or {}).get("indicators", {}) or {}).get(
            "followthrough_rate",
            {},
        ).get("state", ""))
    ) if history else ""
    efr_indicator = _build_indicator_result(
        indicator_key="followthrough_rate",
        raw_value=efr_raw,
        sample_size=len(recent_events),
        defaults={
            "yellow_floor": _safe_float(((thresholds.get("followthrough_rate", {}) or {}).get("yellow_floor")), 0.35),
            "green_floor": _safe_float(((thresholds.get("followthrough_rate", {}) or {}).get("green_floor")), 0.55),
        },
        higher_is_better=True,
        history=history,
        scope="symbols",
        config=config,
        prev_state=prev_efr_state,
    )

    rfr_raw = float(np.mean([e["fail"] for e in recent_events])) if recent_events else np.nan
    prev_rfr_state = str(
        ((((history[-1].get("symbols", {}) or {}).get(symbol, {}) or {}).get("indicators", {}) or {}).get(
            "false_rebound_rate",
            {},
        ).get("state", ""))
    ) if history else ""
    rfr_indicator = _build_indicator_result(
        indicator_key="false_rebound_rate",
        raw_value=rfr_raw,
        sample_size=len(recent_events),
        defaults={
            "green_ceiling": _safe_float(((thresholds.get("false_rebound_rate", {}) or {}).get("green_ceiling")), 0.25),
            "yellow_ceiling": _safe_float(((thresholds.get("false_rebound_rate", {}) or {}).get("yellow_ceiling")), 0.40),
        },
        higher_is_better=False,
        history=history,
        scope="symbols",
        config=config,
        prev_state=prev_rfr_state,
    )

    stale_ratio = float(np.mean([e["stale"] for e in recent_events])) if recent_events else np.nan
    current_stage = _safe_float(state.get("stage"), 0.0)
    current_entry = _safe_float(state.get("entry_price"), 0.0)
    current_tp1_hit = bool(state.get("tp1_hit_entryref", False))
    current_days = _safe_int(state.get("days_held"), 0)
    current_close = float(np.asarray(features["close"], dtype=float)[-1]) if len(df) else 0.0
    fast_days = _safe_int((config.get("windows", {}) or {}).get("fast_days"), 10)
    current_stale = bool(
        current_stage > 0
        and current_days >= fast_days
        and (not current_tp1_hit)
        and current_entry > 0
        and current_close < current_entry
    )
    hdp_raw = max(stale_ratio, 1.0 if current_stale else 0.0) if np.isfinite(stale_ratio) else (1.0 if current_stale else np.nan)
    prev_hdp_state = str(
        ((((history[-1].get("symbols", {}) or {}).get(symbol, {}) or {}).get("indicators", {}) or {}).get(
            "holding_decay_pressure",
            {},
        ).get("state", ""))
    ) if history else ""
    hdp_indicator = _build_indicator_result(
        indicator_key="holding_decay_pressure",
        raw_value=hdp_raw,
        sample_size=len(recent_events),
        defaults={
            "green_ceiling": _safe_float(((thresholds.get("holding_decay_pressure", {}) or {}).get("green_ceiling")), 0.35),
            "yellow_ceiling": _safe_float(((thresholds.get("holding_decay_pressure", {}) or {}).get("yellow_ceiling")), 0.55),
        },
        higher_is_better=False,
        history=history,
        scope="symbols",
        config=config,
        prev_state=prev_hdp_state,
    )
    hdp_indicator["current_stale"] = bool(current_stale)
    hdp_indicator["historical_stale_events"] = int(sum(int(e["stale"]) for e in events))

    aqi_indicator = deepcopy((market_context or {}).get("aqi_indicator") or {})
    if not aqi_indicator:
        aqi_indicator = {
            "raw_value": None,
            "smoothed_value": None,
            "state": "yellow",
            "score": 60.0,
            "sample_size": 0,
            "effective_weight": 1.0,
            "avg_return_pct": None,
            "loss_count": 0,
        }

    signal_meta = derive_signal_grade(params_entry or {}, config)
    signal_grade = signal_meta["grade"]

    indicator_map = {
        "trend_structure_integrity": tsi_indicator,
        "followthrough_rate": efr_indicator,
        "false_rebound_rate": rfr_indicator,
        "action_quality_index": aqi_indicator,
        "holding_decay_pressure": hdp_indicator,
    }
    for key, indicator in indicator_map.items():
        if key not in enabled_indicators:
            indicator["state"] = "yellow"
            indicator["score"] = 60.0
            indicator["effective_weight"] = 0.0
            indicator["disabled"] = True

    weighted_score = 0.0
    weight_sum = 0.0
    for key, indicator in indicator_map.items():
        weight = float(weights.get(key, 0.0))
        effective_weight = float(indicator.get("effective_weight", 1.0))
        weighted_score += float(indicator.get("score", 60.0)) * weight * effective_weight
        weight_sum += weight * effective_weight
    weighted_score = weighted_score / weight_sum if weight_sum > 0 else 60.0

    final_state = "normal"
    hard_reasons = []
    state_thresholds = config.get("state_thresholds", {}) or {}
    if weighted_score >= _safe_float(state_thresholds.get("normal_floor"), 70.0):
        final_state = "normal"
    elif weighted_score >= _safe_float(state_thresholds.get("selective_floor"), 45.0):
        final_state = "selective"
    else:
        final_state = "wait"

    if {"followthrough_rate", "false_rebound_rate"}.issubset(enabled_indicators) and efr_indicator["state"] == "red" and rfr_indicator["state"] == "red":
        final_state = "wait"
        hard_reasons.append("EFR与RFR同时转红")

    holding_loss_streak = _safe_int((market_context or {}).get("holding_loss_ratio_red_streak"), 0)
    if "holding_decay_pressure" in enabled_indicators and hdp_indicator["state"] == "red" and holding_loss_streak >= 2:
        final_state = "wait"
        hard_reasons.append("HDP转红且最新持仓浮亏占比连续2天>=70%")

    recent_trade_rule = (market_context or {}).get("recent_trade_rule") or {}
    if config.get("enable_recent_trade_rule", True) and recent_trade_rule.get("trigger_selective"):
        final_state = _max_state(final_state, "selective")
        hard_reasons.append("最近5笔完整平仓中至少3笔亏损且平均收益<=-2%")

    tsi_red_streak = extract_indicator_state_streak(
        history=history,
        symbol=symbol,
        indicator_key="trend_structure_integrity",
        target_state="red",
    )
    if "trend_structure_integrity" in enabled_indicators and tsi_indicator["state"] == "red":
        tsi_red_streak += 1
    if {"trend_structure_integrity", "followthrough_rate"}.issubset(enabled_indicators) and tsi_red_streak >= 3 and efr_indicator["state"] != "green":
        final_state = _downgrade_state(final_state, 1)
        hard_reasons.append("TSI连续3天红且EFR未恢复绿灯")

    cross_section = (market_context or {}).get("cross_section") or {}
    cross_state = str(cross_section.get("overlay_state", "normal") or "normal") if config.get("enable_cross_section", True) else "normal"
    if cross_state != "normal":
        final_state = _max_state(final_state, cross_state)
        if cross_section.get("comment"):
            hard_reasons.append(str(cross_section.get("comment")))

    if "action_quality_index" in enabled_indicators:
        aqi_recovery_streak = extract_global_indicator_streak(
            history=history,
            indicator_key="action_quality_index",
            allowed_states={"yellow", "green"},
        )
        aqi_add_block = bool(aqi_indicator["state"] == "red" or aqi_recovery_streak < 3 and (market_context or {}).get("aqi_red_seen_before", False))
        if aqi_indicator["state"] == "red":
            hard_reasons.append("AQI转红，关闭BUY_ADD")
    else:
        aqi_add_block = False

    controls = build_controls(
        final_state=final_state,
        signal_grade=signal_grade,
        config=config,
        force_disable_add=aqi_add_block or (
            "followthrough_rate" in enabled_indicators and efr_indicator["state"] == "red"
        ) or (
            "false_rebound_rate" in enabled_indicators and rfr_indicator["state"] == "red"
        ) or (
            "holding_decay_pressure" in enabled_indicators and hdp_indicator["state"] == "red"
        ),
    )

    comment_items = [f"信号分级={signal_grade}"]
    comment_items.extend(hard_reasons or ["无明显异常"])
    return {
        "symbol": symbol,
        "final_state": final_state,
        "pointer_signal": pointer_text(final_state),
        "allow_new_open": controls["allow_new_open"],
        "allow_add": controls["allow_add"],
        "weighted_score": round(float(weighted_score), 2),
        "comment": "；".join(comment_items),
        "signal_grade": signal_grade,
        "signal_meta": signal_meta,
        "controls": controls,
        "indicators": indicator_map,
        "cross_section": cross_section,
        "recent_trade_rule": recent_trade_rule,
        "holding_loss_ratio_red_streak": holding_loss_streak,
        "aqi_add_block": bool(aqi_add_block),
        "tsi_red_streak": int(tsi_red_streak),
    }


def decide_execution(strategy_action, permission_result):
    action = str(strategy_action or "").strip()
    pointer_signal = permission_result.get("pointer_signal", "正常交易")

    if not action:
        return {
            "allow": True,
            "final_action": "",
            "final_execution": "无操作",
            "pointer_signal": pointer_signal,
        }

    if action == "BUY_OPEN" and not permission_result.get("allow_new_open", False):
        return {
            "allow": False,
            "final_action": "BLOCKED",
            "final_execution": "拦截 BUY_OPEN",
            "pointer_signal": pointer_signal,
        }
    if action == "BUY_ADD" and not permission_result.get("allow_add", False):
        return {
            "allow": False,
            "final_action": "BLOCKED",
            "final_execution": "拦截 BUY_ADD",
            "pointer_signal": pointer_signal,
        }

    return {
        "allow": True,
        "final_action": action,
        "final_execution": f"执行 {action}",
        "pointer_signal": pointer_signal,
    }
