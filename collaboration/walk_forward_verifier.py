"""Strictly T-1 causal Monthly Walk-Forward Optimization (WFO) verifier (`walk_forward_v1`).

Mirrors the user's real-world monthly quant workflow (D:\\quant_stock):
  1. Multi-factor composite index: weighted blend of normalized momentum, MA trend, VWAP deviation & quietness.
  2. Monthly dynamic stock-pool selection (AR70/STE30-style cross-sectional scoring with optional
     Main / ChiNext / STAR balanced board quotas).
  3. Sliding-window dynamic parameter & cycle optimizer with Weighted Multi-Objective Dense-Region scoring
     (Calmar + AnnRet + R^2 + HitRate + Neighbor Plateau Density - low-trade penalty).
  4. Five clean freedom tiers in one apples-to-apples 72-month OOS framework:
       * WFO-0: static_all + static             (frozen pool & frozen params — control baseline)
       * WFO-1: monthly_balanced + static       (monthly pool refresh only)
       * WFO-2: monthly_balanced + pool_level   (monthly pool + pool-level sliding optimizer)
       * WFO-3: monthly_balanced + per_stock_shrunk (per-stock sliding optimizer + Empirical Bayes shrinkage)
       * WFO-4: monthly_balanced + per_stock_free   (unconstrained per-stock sliding optimizer)
  5. Optional strictly causal 511260.SH (10Y Treasury ETF) idle hibernation parking, benchmarked honestly
     against passive 511260.SH Buy & Hold so bond beta is never mistaken for equity alpha.
"""

from __future__ import annotations

import calendar as _cal_mod
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .wfo_fast_kernel import NUMBA_AVAILABLE, NUMBA_VERSION, fused_stock_window_score_nb

SCHEMA = "phoenix-studio-verifier/v1"
WFO_DEFAULT_DATA = (
    Path(__file__).resolve().parents[1]
    / ".quant_v1"
    / "collaboration_data"
    / "osc_datasets"
    / "osc-wfo-universe120-2020-202608.json"
)
CANDIDATE_CYCLES = (20, 40, 60)
ALL_SUPPORTED_CYCLES = (10, 20, 40, 60, 90)
MF_DEFAULT_CYCLES = (10, 20, 60, 90)
VALID_OPT_OBJECTIVES = ("sharpe", "return", "drawdown", "balanced")

_WFO_DS_CACHE: dict[tuple[str, float, int], dict[str, Any]] = {}
_WFO_FEAT_CACHE: dict[tuple[int, str | None, str | None], dict[str, Any]] = {}
_WFO_OPT_CACHE: dict[tuple[Any, ...], tuple[dict[str, dict[str, Any]], dict[str, Any]]] = {}
_WFO_ENGINE_STATS: dict[str, Any] = {
    "ds_cache_hits": 0,
    "ds_cache_misses": 0,
    "feat_cache_hits": 0,
    "feat_cache_misses": 0,
    "comp_vector_reuses": 0,
    "numba_calls": 0,
    "kernel_backend": "numba_njit_float64" if NUMBA_AVAILABLE else "python_float64",
    "numba_version": NUMBA_VERSION or None,
    "deterministic_tie_precision": 1e-10,
    "dtype": "float64",
}


def get_wfo_engine_stats() -> dict[str, Any]:
    """Return live WFO causal-cache reuse & batch-invariant determinism diagnostics."""
    return {
        **_WFO_ENGINE_STATS,
        "ds_cache_entries": len(_WFO_DS_CACHE),
        "feat_cache_entries": len(_WFO_FEAT_CACHE),
        "batch_invariant_reduction": True,
    }


def _deterministic_rank_key(score: float, tie_break: tuple[Any, ...]) -> tuple[float, tuple[Any, ...]]:
    """Batch-invariant float64 ranking key quantized to 1e-10 with explicit canonical tie-breaker."""
    q_score = round(float(score), 10) if math.isfinite(score) else -1e9
    return (q_score, tie_break)


def _add_months_iso(iso_date: str, delta_months: int) -> str:
    """Shift an ISO date string ``YYYY-MM-DD`` by exact calendar months (clamping day to month end)."""
    parts = iso_date.split("-")
    y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
    total = (y * 12 + (m - 1)) + int(delta_months)
    ny, nm = divmod(total, 12)
    nm += 1
    max_d = _cal_mod.monthrange(ny, nm)[1]
    return f"{ny:04d}-{nm:02d}-{min(d, max_d):02d}"


def _build_wfo_folds(
    days: list[str],
    *,
    eval_start: str,
    step_months: int,
    allow_partial_tail: bool = True,
) -> list[dict[str, Any]]:
    """Partition ``days`` into consecutive ``step_months`` calendar folds; keep trailing partial fold by default."""
    if not days:
        return []
    step = max(1, int(step_months))
    anchor_ym = (eval_start or days[0])[:7]
    fold_start = f"{anchor_ym}-01"
    last_day = days[-1]
    folds: list[dict[str, Any]] = []
    idx = 0
    while fold_start <= last_day:
        next_start = _add_months_iso(fold_start, step)
        fold_days = [d for d in days if fold_start <= d < next_start]
        if fold_days:
            distinct_months = len({d[:7] for d in fold_days})
            is_partial = (fold_days[-1] == last_day) and (distinct_months < step) and (next_start > last_day)
            if is_partial and not allow_partial_tail:
                break
            folds.append(
                {
                    "fold_index": idx + 1,
                    "fold_start": fold_start,
                    "fold_end_excl": next_start,
                    "first_day": fold_days[0],
                    "last_day": fold_days[-1],
                    "days": fold_days,
                    "months_covered": distinct_months,
                    "is_partial_tail": is_partial,
                }
            )
            idx += 1
        fold_start = next_start
    return folds


def _round(v: float | None, digits: int = 4) -> float | None:
    if v is None or not math.isfinite(v):
        return None
    return round(float(v), digits)


def _synthetic_wfo_dataset() -> dict[str, Any]:
    """Deterministic compact synthetic 12-stock + 511260 dataset for unit tests."""
    import datetime as dt

    days: list[str] = []
    d = dt.date(2022, 1, 3)
    while len(days) < 520:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += dt.timedelta(days=1)

    symbols: dict[str, Any] = {}
    boards = ["main", "main", "main", "main", "chinext", "chinext", "chinext", "chinext", "star", "star", "star", "star"]
    prefixes = ["600", "600", "000", "000", "300", "300", "300", "300", "688", "688", "688", "688"]
    for idx in range(12):
        sym = f"{prefixes[idx]}{idx + 1:03d}.{'SH' if prefixes[idx] in ('600', '688') else 'SZ'}"
        board = boards[idx]
        price = 18.0 + idx * 1.5
        bars = []
        for t, day in enumerate(days):
            drift = 0.0005 * (1 if idx % 3 != 0 else -0.4)
            cyc = 0.022 * math.sin(t / (7.0 + (idx % 4) * 3.0) + idx)
            shock = 0.012 * math.cos(t * 0.23 + idx * 1.7)
            r = drift + cyc * 0.18 + shock
            op = max(2.0, price * (1.0 + 0.3 * r))
            cl = max(2.0, price * (1.0 + r))
            hi = max(op, cl) * 1.015
            lo = min(op, cl) * 0.985
            vol = 100000.0 * (1.0 + 0.25 * math.sin(t * 0.19 + idx))
            bars.append(
                {
                    "trade_date": day,
                    "open": round(op, 2),
                    "high": round(hi, 2),
                    "low": round(lo, 2),
                    "close": round(cl, 2),
                    "adj_factor": 1.0,
                    "vol": round(vol, 1),
                    "amount": round(cl * vol / 10.0, 2),
                    "limit_status": "LIMITED",
                    "up_limit": round(price * (1.2 if board != "main" else 1.1), 2),
                    "down_limit": round(price * (0.8 if board != "main" else 0.9), 2),
                    "open_execution_status": "NORMAL",
                }
            )
            price = cl
        symbols[sym] = {
            "board": board,
            "quantity_rules": {"minimum": 200, "step": 1, "maximum": 10000000}
            if board == "star"
            else {"minimum": 100, "step": 100, "maximum": 10000000},
            "bars": bars,
        }

    etf_bars = []
    ep = 110.0
    for t, day in enumerate(days):
        ep *= 1.00016 + 0.0003 * math.sin(t * 0.1)
        etf_bars.append({"trade_date": day, "open": round(ep, 4), "close": round(ep, 4), "adj_factor": 1.0})

    return {
        "schema": "wfo-universe/v1",
        "pool_name": "synthetic_wfo_fixture",
        "research_end": days[-1],
        "deployment": {"start": days[180], "end": days[-1]},
        "fee": {"commission_rate": 0.00025, "sell_stamp_rate": 0.0005, "etf_oneway_cost": 0.0006},
        "slippage": 0.001,
        "calendar": days,
        "symbols": symbols,
        "etf_benchmarks": {"511260.SH": etf_bars},
        "_source": "synthetic_fixture",
    }


def load_wfo_dataset(dataset_path: str | Path | None) -> tuple[dict[str, Any], str]:
    target = Path(dataset_path) if dataset_path else WFO_DEFAULT_DATA
    if target.is_file():
        st = target.stat()
        key = (str(target.resolve()), float(st.st_mtime), int(st.st_size))
        cached = _WFO_DS_CACHE.get(key)
        if cached is not None:
            _WFO_ENGINE_STATS["ds_cache_hits"] += 1
            return cached, str(target)
        _WFO_ENGINE_STATS["ds_cache_misses"] += 1
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("symbols"), dict) and raw.get("calendar"):
            if len(_WFO_DS_CACHE) >= 4:
                _WFO_DS_CACHE.clear()
            _WFO_DS_CACHE[key] = raw
            return raw, str(target)
    return _synthetic_wfo_dataset(), "synthetic_wfo_fixture"


def _rolling_mean_np(arr: np.ndarray, w: int) -> np.ndarray:
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < w or w <= 0:
        return out
    cs = np.cumsum(np.insert(arr, 0, 0.0))
    out[w - 1 :] = (cs[w:] - cs[:-w]) / float(w)
    return out


def _rolling_std_np(arr: np.ndarray, w: int) -> np.ndarray:
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < w or w <= 1:
        return out
    cs = np.cumsum(np.insert(arr, 0, 0.0))
    cs2 = np.cumsum(np.insert(arr * arr, 0, 0.0))
    s = cs[w:] - cs[:-w]
    s2 = cs2[w:] - cs2[:-w]
    var = np.maximum(0.0, (s2 - (s * s) / float(w)) / float(w - 1))
    out[w - 1 :] = np.sqrt(var)
    return out


def _precompute_wfo_features(
    dataset: dict[str, Any],
    truncate_before: str | None,
    data_start: str | None = None,
) -> dict[str, Any]:
    """Precompute strictly causal per-symbol arrays in ``[data_start .. truncate_before]``."""
    ck = (id(dataset), truncate_before, data_start)
    cached = _WFO_FEAT_CACHE.get(ck)
    if cached is not None:
        _WFO_ENGINE_STATS["feat_cache_hits"] += 1
        return cached
    _WFO_ENGINE_STATS["feat_cache_misses"] += 1

    cal = [
        str(d)
        for d in dataset["calendar"]
        if (data_start is None or str(d) >= data_start) and (truncate_before is None or str(d) <= truncate_before)
    ]
    cal_idx = {d: i for i, d in enumerate(cal)}
    n_cal = len(cal)

    sym_feats: dict[str, dict[str, Any]] = {}
    for sym, pack in dataset["symbols"].items():
        bars = [
            b
            for b in pack["bars"]
            if (data_start is None or str(b["trade_date"]) >= data_start)
            and (truncate_before is None or str(b["trade_date"]) <= truncate_before)
        ]
        bars.sort(key=lambda b: str(b["trade_date"]))
        if len(bars) < 30:
            continue
        dates = [str(b["trade_date"]) for b in bars]
        idx_map = {d: i for i, d in enumerate(dates)}
        opens = np.array([float(b["open"]) for b in bars], dtype=np.float64)
        closes = np.array([float(b["close"]) for b in bars], dtype=np.float64)
        adjs = np.array([float(b.get("adj_factor") or 1.0) for b in bars], dtype=np.float64)
        vols = np.array([float(b.get("vol") or 0.0) for b in bars], dtype=np.float64)
        amts = np.array([float(b.get("amount") or 0.0) for b in bars], dtype=np.float64)
        ac = closes * adjs
        ao = opens * adjs
        n = len(bars)
        rets = np.zeros(n, dtype=np.float64)
        prev = ac[:-1]
        valid_p = prev > 1e-12
        rets[1:] = np.where(valid_p, ac[1:] / np.where(valid_p, prev, 1.0) - 1.0, 0.0)

        std10 = _rolling_std_np(rets, 10)
        std20 = _rolling_std_np(rets, 20)
        std40 = _rolling_std_np(rets, 40)
        ma10 = _rolling_mean_np(ac, 10)
        ma20 = _rolling_mean_np(ac, 20)
        ma60 = _rolling_mean_np(ac, 60)
        ma90 = _rolling_mean_np(ac, 90)
        vol_ma10 = _rolling_mean_np(vols, 10)

        # Quietness / volatility-compression index (strictly causal)
        vr_arr = np.where((vol_ma10 > 1e-9) & np.isfinite(vol_ma10), vols / np.where(vol_ma10 > 1e-9, vol_ma10, 1.0), 1.0)
        vs_arr = np.where((std40 > 1e-9) & np.isfinite(std40) & np.isfinite(std10), std10 / np.where(std40 > 1e-9, std40, 1.0), 1.0)
        i_quiet = np.clip((1.0 - vr_arr) * 0.6 + (1.0 - vs_arr) * 0.8, -2.5, 2.5)

        # Cycle-dependent sub-indicators for ALL_SUPPORTED_CYCLES = (10, 20, 40, 60, 90)
        by_cycle: dict[int, dict[str, np.ndarray]] = {}
        cs_amt = np.cumsum(np.insert(amts * 10.0 * adjs, 0, 0.0))
        cs_vol = np.cumsum(np.insert(vols, 0, 0.0))
        for cw in ALL_SUPPORTED_CYCLES:
            fast_w = max(5, cw // 2)
            ma_f = _rolling_mean_np(ac, fast_w)
            ma_s = _rolling_mean_np(ac, cw)
            s20_safe = np.where(np.isfinite(std20) & (std20 > 1e-4), std20, 0.025)
            i_ma = np.where(
                np.isfinite(ma_f) & np.isfinite(ma_s) & (ma_s > 1e-9),
                (ma_f / np.where(ma_s > 1e-9, ma_s, 1.0) - 1.0) / (s20_safe * math.sqrt(cw * 0.25)),
                0.0,
            )
            mom = np.zeros(n, dtype=np.float64)
            if n > cw:
                base_p = ac[:-cw]
                ok_p = base_p > 1e-9
                mom[cw:] = np.where(ok_p, ac[cw:] / np.where(ok_p, base_p, 1.0) - 1.0, 0.0)
            i_mom = np.clip(mom / (s20_safe * math.sqrt(float(cw))), -3.5, 3.5)

            # VWAP deviation over cw//2 window (min 10d for medium-frequency stability)
            vw = max(10, cw // 2)
            vwap = np.full(n, np.nan, dtype=np.float64)
            if n >= vw:
                sa = cs_amt[vw:] - cs_amt[:-vw]
                sv = cs_vol[vw:] - cs_vol[:-vw]
                vwap[vw - 1 :] = np.where(sv > 1e-9, sa / np.where(sv > 1e-9, sv, 1.0), ma_f[vw - 1 :])
            i_vwap = np.where(
                np.isfinite(vwap) & (vwap > 1e-9),
                (ac - vwap) / np.maximum(1e-6, vwap * s20_safe * 1.4),
                0.0,
            )
            i_vwap = np.clip(i_vwap, -3.5, 3.5)
            by_cycle[cw] = {
                "i_mom": i_mom,
                "i_ma": np.clip(i_ma, -3.5, 3.5),
                "i_vwap": i_vwap,
                "ma_f": ma_f,
                "ma_s": ma_s,
            }

        sym_feats[sym] = {
            "board": str(pack.get("board") or ("star" if sym.startswith("688") else ("chinext" if sym.startswith(("300", "301")) else "main"))),
            "qrules": pack.get("quantity_rules"),
            "dates": dates,
            "idx": idx_map,
            "open": opens,
            "close": closes,
            "adj": adjs,
            "ac": ac,
            "ao": ao,
            "rets": rets,
            "ma10": ma10,
            "ma20": ma20,
            "ma60": ma60,
            "ma90": ma90,
            "std20": std20,
            "i_quiet": i_quiet,
            "by_cycle": by_cycle,
            "lim": [str(b.get("limit_status") or "") for b in bars],
            "oex": [str(b.get("open_execution_status") or "") for b in bars],
            "up_lim": [float(b["up_limit"]) if b.get("up_limit") is not None else None for b in bars],
            "dn_lim": [float(b["down_limit"]) if b.get("down_limit") is not None else None for b in bars],
        }

    # Causal pool breadth (share >= MA60) and ETF 511260 daily returns strictly <= truncate_before
    breadth60: dict[str, float] = {}
    for d in cal:
        ab = tot = 0
        for sf in sym_feats.values():
            si = sf["idx"].get(d)
            if si is not None and np.isfinite(sf["ma60"][si]):
                tot += 1
                if sf["ac"][si] >= sf["ma60"][si]:
                    ab += 1
        breadth60[d] = (ab / tot) if tot > 0 else 0.0

    etf_ret: dict[str, float] = {}
    etf_ac: dict[str, float] = {}
    raw_etf = (dataset.get("etf_benchmarks") or {}).get("511260.SH") or []
    etf_filt = [b for b in raw_etf if truncate_before is None or str(b["trade_date"]) <= truncate_before]
    etf_filt.sort(key=lambda b: str(b["trade_date"]))
    prev_eac = None
    for b in etf_filt:
        d = str(b["trade_date"])
        eac = float(b["close"]) * float(b.get("adj_factor") or 1.0)
        etf_ac[d] = eac
        if prev_eac and prev_eac > 0:
            etf_ret[d] = eac / prev_eac - 1.0
        else:
            etf_ret[d] = 0.0
        prev_eac = eac

    res = {
        "calendar": cal,
        "cal_idx": cal_idx,
        "n_cal": n_cal,
        "syms": sym_feats,
        "breadth60": breadth60,
        "etf_ret": etf_ret,
        "etf_ac": etf_ac,
    }
    if len(_WFO_FEAT_CACHE) >= 6:
        _WFO_FEAT_CACHE.clear()
    _WFO_FEAT_CACHE[ck] = res
    return res


def _resolve_train_start_index(
    sf: dict[str, Any],
    end_i: int,
    train_days: int,
    cycle_w: int,
    train_start_date: str | None = None,
) -> int:
    if train_start_date is not None:
        dates = sf["dates"]
        lo = 0
        hi = end_i + 1
        while lo < hi:
            mid = (lo + hi) // 2
            if dates[mid] < train_start_date:
                lo = mid + 1
            else:
                hi = mid
        return max(cycle_w + 5, lo)
    return max(cycle_w + 5, end_i - train_days + 1)


def _fast_stock_window_score(
    sf: dict[str, Any],
    end_i: int,
    train_days: int,
    cycle_w: int,
    entry_th: float,
    trail_stop: float,
    weights: tuple[float, float, float, float],
    style: str,
    *,
    train_start_date: str | None = None,
    opt_objective: str = "balanced",
    precomputed_slice: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
    use_numba: bool = True,
) -> tuple[float, int]:
    """Fast strictly-causal single-stock sliding-window backtest score.

    Evaluates ONLY bars in ``[start_i .. end_i]`` (strictly ``<= cut_day``!).
    Supports ``opt_objective`` in ``('sharpe', 'return', 'drawdown', 'balanced')``.
    Accepts optional ``precomputed_slice=(comp, ac, ma_s)`` to reuse causal composite
    factor vectors across (entry_th, trail_stop) parameter combinations without drift.
    """
    if precomputed_slice is not None:
        comp, ac, ma_s = precomputed_slice
    else:
        start_i = _resolve_train_start_index(sf, end_i, train_days, cycle_w, train_start_date)
        if end_i - start_i < 45:
            return -9.0, 0
        cyc = sf["by_cycle"][cycle_w]
        w_mom, w_ma, w_vwap, w_quiet = weights
        comp = (
            w_mom * cyc["i_mom"][start_i : end_i + 1]
            + w_ma * cyc["i_ma"][start_i : end_i + 1]
            + w_vwap * cyc["i_vwap"][start_i : end_i + 1]
            + w_quiet * sf["i_quiet"][start_i : end_i + 1]
        )
        ac = sf["ac"][start_i : end_i + 1]
        ma_s = cyc["ma_s"][start_i : end_i + 1]
    if use_numba and NUMBA_AVAILABLE:
        _WFO_ENGINE_STATS["numba_calls"] += 1
        return fused_stock_window_score_nb(
            comp,
            ac,
            ma_s,
            entry_th,
            trail_stop,
            style=style,
            opt_objective=opt_objective,
        )
    n = len(ac)

    in_pos = False
    entry_p = 0.0
    peak_p = 0.0
    eq = 1.0
    peak_eq = 1.0
    max_dd = 0.0
    wins = 0
    trades = 0
    eq_curve = np.ones(n, dtype=np.float64)
    stop_pct = min(0.08, trail_stop * 0.6)

    for k in range(1, n):
        p_prev = ac[k - 1]
        p_now = ac[k]
        if in_pos:
            if p_now > peak_p:
                peak_p = p_now
            r_day = (p_now / p_prev - 1.0) if p_prev > 0 else 0.0
            eq *= max(0.5, 1.0 + r_day)
            if eq > peak_eq:
                peak_eq = eq
            dd = (peak_eq - eq) / peak_eq
            if dd > max_dd:
                max_dd = dd
            # Exit decision on close k -> takes effect k+1 (approx with 0.25% friction)
            if style == "oscillation":
                exit_hit = (p_now >= entry_p * (1.0 + trail_stop)) or (p_now <= entry_p * (1.0 - stop_pct))
            else:
                exit_hit = (p_now <= peak_p * (1.0 - trail_stop)) or (p_now <= entry_p * (1.0 - stop_pct))
            if exit_hit:
                eq *= 0.9975
                trades += 1
                if p_now > entry_p * 1.0025:
                    wins += 1
                in_pos = False
        else:
            sig_prev = comp[k - 1]
            trend_ok = (np.isfinite(ma_s[k - 1]) and ac[k - 1] >= ma_s[k - 1] * (0.94 if style == "oscillation" else 1.0))
            if sig_prev >= entry_th and trend_ok:
                in_pos = True
                entry_p = p_now
                peak_p = p_now
                eq *= 0.9988
        eq_curve[k] = eq

    if in_pos and entry_p > 0:
        trades += 1
        if ac[-1] > entry_p * 1.0025:
            wins += 1

    ann_ret = (eq ** (243.0 / max(20, n))) - 1.0
    calmar = (ann_ret / max(0.03, max_dd)) if ann_ret > 0 else (ann_ret * 2.0)
    hit = (wins / trades) if trades > 0 else 0.0
    eq_rets = np.diff(eq_curve) / np.maximum(1e-9, eq_curve[:-1])
    std_r = float(np.std(eq_rets)) if len(eq_rets) > 5 else 0.0
    sharpe = (float(np.mean(eq_rets)) / std_r * math.sqrt(243.0)) if std_r > 1e-8 else 0.0
    # Equity curve linearity R^2 (mirrors optimization_scoring.py M_r_squared)
    x = np.arange(n, dtype=np.float64)
    y = np.log(np.maximum(1e-6, eq_curve))
    y_std = float(np.std(y))
    if y_std > 1e-8 and ann_ret > 0:
        r_corr = float(np.corrcoef(x, y)[0, 1])
        r2 = max(0.0, r_corr * r_corr) if r_corr > 0 else 0.0
    else:
        r2 = 0.0
    trade_pen = -0.35 if trades < 2 else (-0.12 if trades < 3 else 0.0)
    obj = str(opt_objective or "sharpe").strip().lower()
    if obj == "sharpe":
        score = (
            0.55 * math.tanh(sharpe / 2.0)
            + 0.20 * math.tanh(calmar / 2.5)
            + 0.15 * r2
            + 0.10 * (hit - 0.45)
            + trade_pen
        )
    elif obj == "return":
        score = (
            0.55 * math.tanh(ann_ret / 0.35)
            + 0.20 * math.tanh(sharpe / 2.0)
            + 0.15 * r2
            + 0.10 * (hit - 0.45)
            + trade_pen
        )
    elif obj == "drawdown":
        score = (
            0.50 * math.tanh(calmar / 2.5)
            + 0.25 * (1.0 - min(1.0, max_dd / 0.20))
            + 0.15 * r2
            + 0.10 * math.tanh(sharpe / 2.0)
            + trade_pen
        )
    else:
        score = (
            0.35 * math.tanh(calmar / 2.5)
            + 0.25 * math.tanh(ann_ret / 0.30)
            + 0.20 * r2
            + 0.15 * (hit - 0.45)
            + trade_pen
        )
    return float(score), trades


def _select_monthly_pool(
    feats: dict[str, Any],
    cut_day: str,
    *,
    pool_mode: str,
    pool_size: int,
    selector_win: int,
    style: str,
    frozen_initial: list[str] | None = None,
) -> list[str]:
    """Strictly causal AR70/STE30-style cross-sectional monthly stock pool selection."""
    if pool_mode == "static_all":
        if frozen_initial is not None:
            return list(frozen_initial)
        return sorted(feats["syms"].keys())[:pool_size] if pool_size > 0 else sorted(feats["syms"].keys())

    scored: list[tuple[float, str, str]] = []
    for sym, sf in feats["syms"].items():
        si = sf["idx"].get(cut_day)
        if si is None or si < max(60, selector_win // 2):
            continue
        lo = max(0, si - selector_win + 1)
        ac = sf["ac"][lo : si + 1]
        if len(ac) < 40 or ac[0] <= 1e-9:
            continue
        # AR70 (return/risk) + STE30 (stability / low drawdown / oscillation quality)
        seg_ret = float(ac[-1] / ac[0] - 1.0)
        r_seg = sf["rets"][lo + 1 : si + 1]
        vol = float(np.std(r_seg)) * math.sqrt(243.0) if len(r_seg) > 5 else 0.5
        peaks = np.maximum.accumulate(ac)
        mdd = float(np.max((peaks - ac) / np.maximum(1e-9, peaks)))
        ar_score = math.tanh((seg_ret / max(0.12, vol)) * 1.2)
        if style == "oscillation":
            # Kaufman ER (lower = better range oscillation) + healthy structure (no delist collapse)
            path_len = float(np.sum(np.abs(np.diff(ac))))
            er = abs(float(ac[-1] - ac[0])) / max(1e-9, path_len)
            ste_score = (1.0 - er) * 0.7 - mdd * 1.1
            comp_score = 0.45 * ar_score + 0.55 * ste_score
        else:
            x = np.arange(len(ac), dtype=np.float64)
            y = np.log(np.maximum(1e-6, ac))
            r_c = float(np.corrcoef(x, y)[0, 1]) if float(np.std(y)) > 1e-8 else 0.0
            r2_pos = (r_c * r_c) if r_c > 0 else -0.3
            ste_score = 0.65 * r2_pos - 0.85 * mdd
            comp_score = 0.70 * ar_score + 0.30 * ste_score
        scored.append((comp_score, sym, sf["board"]))

    scored.sort(key=lambda item: (-round(float(item[0]), 10), item[1]))
    if pool_mode == "monthly_top":
        return [sym for _, sym, _ in scored[:pool_size]]

    # monthly_balanced: mirror selection_policy.py board-balanced quotas (main / chinext / star)
    q_each = max(1, pool_size // 3)
    rem = pool_size - q_each * 3
    quotas = {"main": q_each + rem, "chinext": q_each, "star": q_each}
    picked: list[str] = []
    picked_set: set[str] = set()
    used = {"main": 0, "chinext": 0, "star": 0}
    for _, sym, brd in scored:
        if used.get(brd, 0) < quotas.get(brd, 0):
            picked.append(sym)
            picked_set.add(sym)
            used[brd] = used.get(brd, 0) + 1
            if len(picked) >= pool_size:
                break
    if len(picked) < pool_size:
        for _, sym, _ in scored:
            if sym not in picked_set:
                picked.append(sym)
                picked_set.add(sym)
                if len(picked) >= pool_size:
                    break
    return picked


def _optimize_month_params(
    feats: dict[str, Any],
    pool_syms: list[str],
    cut_day: str,
    *,
    opt_mode: str,
    train_windows: list[int],
    default_params: dict[str, Any],
    shrinkage: float,
    style: str,
    cycle_candidates: tuple[int, ...] = CANDIDATE_CYCLES,
    train_start_dates: list[str | None] | None = None,
    opt_objective: str = "balanced",
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Run strictly T-1 sliding-window Dense-Region optimization on ``pool_syms`` up to ``cut_day``."""
    base_weights = (
        float(default_params["w_mom"]),
        float(default_params["w_ma"]),
        float(default_params["w_vwap"]),
        float(default_params["w_quiet"]),
    )
    if opt_mode == "static":
        return {s: dict(default_params) for s in pool_syms}, {
            "mode": "static",
            "opt_objective": opt_objective,
            "pool_cycle": default_params["cycle_w"],
            "pool_entry_th": default_params["entry_th"],
            "pool_trail": default_params["trail_stop"],
            "train_win": train_windows[0],
        }

    # Structured compact parameter grid (mirrors multi-cycle + threshold + trail plateau search)
    cycles = tuple(c for c in cycle_candidates if c in ALL_SUPPORTED_CYCLES) or CANDIDATE_CYCLES
    th_grid = (0.55, 0.85, 1.15) if style != "oscillation" else (0.50, 0.80, 1.10)
    tr_grid = (0.10, 0.14) if style != "oscillation" else (0.07, 0.10)
    grid: list[tuple[int, float, float]] = [
        (cw, th, tr) for cw in cycles for th in th_grid for tr in tr_grid
    ]

    # Step 1: Evaluate dense-region score across pool & candidate train windows to find pool consensus
    # Use canonical sorted symbol order + precomputed causal composite vectors per (sym, cycle_w)
    # so float64 summation and ranking are 100% batch-invariant regardless of input pool order.
    ordered_pool_syms = sorted(pool_syms)
    w_mom, w_ma, w_vwap, w_quiet = base_weights
    best_pool_key = (-1e9, (0, 0.0, 0.0))
    best_pool_cfg = (int(default_params["cycle_w"]), float(default_params["entry_th"]), float(default_params["trail_stop"]))
    best_tw = int(train_windows[0])
    best_ts_date: str | None = train_start_dates[0] if train_start_dates else None
    per_sym_scores: dict[str, list[tuple[float, int]]] = {}

    win_pairs: list[tuple[int, str | None]] = (
        [(int(tw), ts) for tw, ts in zip(train_windows, train_start_dates)]
        if train_start_dates
        else [(int(tw), None) for tw in train_windows]
    )
    for tw, ts_date in win_pairs:
        # Precompute strictly causal composite factor vectors once per (symbol, cycle_w) across all (th, tr) pairs
        sym_cycle_slices: dict[tuple[str, int], tuple[np.ndarray, np.ndarray, np.ndarray] | None] = {}
        for sym in ordered_pool_syms:
            sf = feats["syms"].get(sym)
            if not sf:
                continue
            si = sf["idx"].get(cut_day)
            if si is None:
                continue
            for cw in cycles:
                start_i = _resolve_train_start_index(sf, si, tw, cw, ts_date)
                if si - start_i < 45:
                    sym_cycle_slices[(sym, cw)] = None
                    continue
                cyc = sf["by_cycle"][cw]
                comp_vec = (
                    w_mom * cyc["i_mom"][start_i : si + 1]
                    + w_ma * cyc["i_ma"][start_i : si + 1]
                    + w_vwap * cyc["i_vwap"][start_i : si + 1]
                    + w_quiet * sf["i_quiet"][start_i : si + 1]
                )
                sym_cycle_slices[(sym, cw)] = (
                    comp_vec,
                    sf["ac"][start_i : si + 1],
                    cyc["ma_s"][start_i : si + 1],
                )

        grid_avg = []
        sym_grid_res: dict[str, list[tuple[float, int]]] = {}
        for g_idx, (cw, th, tr) in enumerate(grid):
            vals = []
            for sym in ordered_pool_syms:
                sf = feats["syms"].get(sym)
                if not sf:
                    continue
                si = sf["idx"].get(cut_day)
                if si is None:
                    continue
                cached_slice = sym_cycle_slices.get((sym, cw))
                if cached_slice is None:
                    sc, n_tr = -9.0, 0
                else:
                    _WFO_ENGINE_STATS["comp_vector_reuses"] += 1
                    sc, n_tr = _fast_stock_window_score(
                        sf,
                        si,
                        tw,
                        cw,
                        th,
                        tr,
                        base_weights,
                        style,
                        train_start_date=ts_date,
                        opt_objective=opt_objective,
                        precomputed_slice=cached_slice,
                    )
                vals.append(sc)
                sym_grid_res.setdefault(sym, []).append((sc, n_tr))
            grid_avg.append(sum(vals) / len(vals) if vals else -9.0)

        # Dense-region neighbor averaging (mirrors dense_region_score in optimization_scoring.py!)
        dense_avg = []
        for idx, g_sc in enumerate(grid_avg):
            cw0, th0, tr0 = grid[idx]
            nbrs = [
                grid_avg[j]
                for j, (cw1, th1, tr1) in enumerate(grid)
                if abs(cw1 - cw0) <= 30 and abs(th1 - th0) <= 0.35 and abs(tr1 - tr0) <= 0.05
            ]
            dense_avg.append(0.80 * g_sc + 0.20 * (sum(nbrs) / len(nbrs)))

        best_idx = max(
            range(len(dense_avg)),
            key=lambda i: _deterministic_rank_key(dense_avg[i], (-grid[i][0], -grid[i][1], -grid[i][2])),
        )
        cand_key = _deterministic_rank_key(dense_avg[best_idx], (-grid[best_idx][0], -grid[best_idx][1], -grid[best_idx][2]))
        if cand_key > best_pool_key:
            best_pool_key = cand_key
            best_pool_cfg = grid[best_idx]
            best_tw = tw
            best_ts_date = ts_date
            per_sym_scores = sym_grid_res

    pool_cw, pool_th, pool_tr = best_pool_cfg
    pool_locked = {
        **default_params,
        "cycle_w": pool_cw,
        "entry_th": pool_th,
        "trail_stop": pool_tr,
    }
    meta = {
        "mode": opt_mode,
        "opt_objective": opt_objective,
        "pool_cycle": pool_cw,
        "pool_entry_th": pool_th,
        "pool_trail": pool_tr,
        "train_win": best_tw,
        "train_start": best_ts_date,
    }
    if opt_mode == "pool_level":
        return {s: dict(pool_locked) for s in pool_syms}, meta

    # Per-stock sliding optimization (WFO-3 shrunk vs WFO-4 free)
    eff_shrink = max(0.0, min(1.0, float(shrinkage))) if opt_mode == "per_stock_shrunk" else 0.0
    out_map: dict[str, dict[str, Any]] = {}
    for sym in pool_syms:
        s_scores = per_sym_scores.get(sym)
        if not s_scores or len(s_scores) != len(grid):
            out_map[sym] = dict(pool_locked)
            continue
        # Dense-region scoring per stock with batch-invariant deterministic tie-breaker
        best_si = 0
        best_skey = (-1e9, (0, 0.0, 0.0))
        best_tr_cnt = 0
        for idx, (sc, n_tr) in enumerate(s_scores):
            cw0, th0, tr0 = grid[idx]
            nbrs = [
                s_scores[j][0]
                for j, (cw1, th1, tr1) in enumerate(grid)
                if abs(cw1 - cw0) <= 30 and abs(th1 - th0) <= 0.35 and abs(tr1 - tr0) <= 0.05
            ]
            d_sc = 0.80 * sc + 0.20 * (sum(nbrs) / len(nbrs))
            skey = _deterministic_rank_key(d_sc, (-cw0, -th0, -tr0))
            if skey > best_skey:
                best_skey = skey
                best_si = idx
                best_tr_cnt = n_tr

        s_cw, s_th, s_tr = grid[best_si]
        # Empirical Bayes shrinkage toward pool consensus (stronger if single stock had < 3 trades)
        lam = eff_shrink
        if opt_mode == "per_stock_shrunk" and best_tr_cnt < 3:
            lam = max(lam, 0.70)
        final_th = round((1.0 - lam) * s_th + lam * pool_th, 3)
        final_tr = round((1.0 - lam) * s_tr + lam * pool_tr, 3)
        # Snap discrete cycle toward pool consensus under heavy shrinkage
        final_cw = pool_cw if lam >= 0.65 else s_cw
        out_map[sym] = {
            **default_params,
            "cycle_w": final_cw,
            "entry_th": final_th,
            "trail_stop": final_tr,
        }
    return out_map, meta


def _calc_qty_board(budget: float, price: float, qrules: dict[str, Any] | None, sym: str) -> int:
    if budget <= 0 or price <= 0:
        return 0
    qr = qrules or {}
    is_star = sym.startswith("688")
    min_q = int(qr.get("minimum") or (200 if is_star else 100))
    step = int(qr.get("step") or (1 if is_star else 100))
    raw = int(budget // price)
    if raw < min_q:
        return 0
    return min_q + ((raw - min_q) // max(1, step)) * max(1, step)


def _simulate_walk_forward(
    dataset: dict[str, Any],
    spec: dict[str, Any],
    *,
    cost_multiplier: float = 1.0,
    truncate_before: str | None = None,
    eval_start: str | None = None,
    eval_end: str | None = None,
    data_start: str | None = None,
    lookback_months: int | None = None,
    reopt_step_months: int | None = None,
    allow_partial_tail: bool = True,
    opt_objective: str | None = None,
    cycle_candidates: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Run strictly T-1 causal Walk-Forward portfolio simulation.

    Supports both legacy monthly (``reopt_step_months=1``) and the standardized
    quarterly-step multi-lookback WFO protocol (``data_start='2023-01-01'``,
    ``lookback_months in (12, 18, 24)``, ``reopt_step_months=3``, partial tail accepted,
    ``opt_objective in ('sharpe', 'return', 'drawdown')`` with ``'sharpe'`` default).
    """
    eff_data_start = str(data_start or spec.get("data_start") or "").strip() or None
    feats = _precompute_wfo_features(dataset, truncate_before, eff_data_start)
    cal = feats["calendar"]
    if not cal:
        return {
            "net_pnl": 0.0,
            "net_return": 0.0,
            "cagr_pct": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "closed_trades": 0,
            "win_rate": 0.0,
            "realized_payoff": 0.0,
            "closed_expectancy": 0.0,
            "eval_days": 0,
            "eval_start": eval_start or "",
            "eval_end": eval_end or "",
            "reopt_folds": 0,
            "partial_tail_days": 0,
            "top1_symbol": "",
            "top1_profit_share": 0.0,
            "net_pnl_ex_top1": 0.0,
            "blocked_fills": 0,
            "positive_years": 0,
            "total_years": 0,
            "yearly_returns": {},
            "subwindows": [],
            "signal_days": [],
            "monthly_pools_sig": [],
            "fold_params_sig": [],
            "avg_pool_turnover": 0.0,
            "etf_hibernation_pct": 0.0,
            "benchmark_511260_net": 0.0,
            "excess_vs_511260": 0.0,
            "daily_equity": [],
            "monthly_audit": [],
        }

    start = eval_start or str(dataset.get("deployment", {}).get("start") or cal[min(160, len(cal) // 2)])
    end = eval_end or str(cal[-1])
    if truncate_before is not None and truncate_before < end:
        end = truncate_before
    days = [d for d in cal if start <= d <= end]
    if len(days) < 10:
        return {
            "net_pnl": 0.0,
            "net_return": 0.0,
            "cagr_pct": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "closed_trades": 0,
            "win_rate": 0.0,
            "realized_payoff": 0.0,
            "closed_expectancy": 0.0,
            "eval_days": len(days),
            "eval_start": start,
            "eval_end": end,
            "reopt_folds": 0,
            "partial_tail_days": 0,
            "top1_symbol": "",
            "top1_profit_share": 0.0,
            "net_pnl_ex_top1": 0.0,
            "blocked_fills": 0,
            "positive_years": 0,
            "total_years": 0,
            "yearly_returns": {},
            "subwindows": [],
            "signal_days": [],
            "monthly_pools_sig": [],
            "fold_params_sig": [],
            "avg_pool_turnover": 0.0,
            "etf_hibernation_pct": 0.0,
            "benchmark_511260_net": 0.0,
            "excess_vs_511260": 0.0,
            "daily_equity": [],
            "monthly_audit": [],
        }

    pool_mode = str(spec.get("pool_mode") or "monthly_balanced").strip().lower()
    opt_mode = str(spec.get("opt_mode") or "per_stock_shrunk").strip().lower()
    style = str(spec.get("strategy_style") or "momentum").strip().lower()
    pool_size = max(6, min(120, int(spec.get("pool_size", 21))))
    selector_win = max(60, min(500, int(spec.get("selector_window", 180))))

    eff_lookback = lookback_months if lookback_months is not None else spec.get("lookback_months")
    eff_lookback_int = max(3, min(48, int(eff_lookback))) if eff_lookback is not None else None
    eff_step = int(
        reopt_step_months
        if reopt_step_months is not None
        else (spec.get("reopt_step_months") or (3 if eff_lookback_int is not None else 1))
    )
    eff_step = max(1, min(12, eff_step))
    eff_partial = bool(spec.get("allow_partial_tail_step", allow_partial_tail))

    raw_obj = opt_objective or spec.get("opt_objective") or ("sharpe" if eff_lookback_int is not None else "balanced")
    eff_obj = str(raw_obj).strip().lower()
    if eff_obj not in VALID_OPT_OBJECTIVES:
        eff_obj = "sharpe"

    raw_cc = cycle_candidates or spec.get("cycle_candidates")
    if isinstance(raw_cc, (list, tuple)) and raw_cc:
        eff_cycles = tuple(int(c) for c in raw_cc if int(c) in ALL_SUPPORTED_CYCLES) or MF_DEFAULT_CYCLES
    elif eff_lookback_int is not None:
        eff_cycles = MF_DEFAULT_CYCLES
    else:
        eff_cycles = CANDIDATE_CYCLES

    raw_tws = spec.get("train_window_candidates")
    if eff_lookback_int is not None:
        train_windows = [max(60, int(round(eff_lookback_int * 20.25)))]
    elif isinstance(raw_tws, list) and raw_tws:
        train_windows = [max(60, min(500, int(x))) for x in raw_tws[:3]]
    else:
        train_windows = [max(60, min(500, int(spec.get("train_window_days", 180))))]
    shrinkage = float(spec.get("shrinkage", 0.45))
    dropoff_policy = str(spec.get("dropoff_policy") or "keep_until_exit").strip().lower()
    max_positions = max(2, min(12, int(spec.get("max_positions", 7))))
    vol_target = float(spec.get("vol_target_pos", 0.0024))
    breadth_entry_min = float(spec.get("breadth_entry_min", 0.45))
    breadth_exit_min = spec.get("breadth_exit_min")
    breadth_exit_f = float(breadth_exit_min) if breadth_exit_min is not None else None
    dd_throttle_pct = float(spec["dd_throttle_pct"]) if spec.get("dd_throttle_pct") is not None else None
    dd_smooth_span = float(spec["dd_smooth_span"]) if spec.get("dd_smooth_span") is not None else None
    dd_smooth_floor = max(0.15, min(0.95, float(spec.get("dd_smooth_floor", 0.50))))
    max_hold_days = max(3, min(120, int(spec["max_hold_days"]))) if spec.get("max_hold_days") is not None else None
    cooldown_days = max(0, min(30, int(spec.get("cooldown_days", 5))))
    idle_etf_511260 = bool(spec.get("idle_etf_511260", False))

    raw_cw = int(spec.get("cycle_window", 20 if eff_lookback_int is not None else 40))
    default_params = {
        "cycle_w": raw_cw if raw_cw in ALL_SUPPORTED_CYCLES else (20 if eff_lookback_int is not None else 40),
        "entry_th": float(spec.get("entry_threshold", 0.85)),
        "trail_stop": float(spec.get("trail_stop_pct", 0.14 if style != "oscillation" else 0.08)),
        "stop_loss": float(spec.get("stop_loss_pct", 0.07)),
        "w_mom": float(spec.get("w_mom", 0.45 if style != "oscillation" else -0.10)),
        "w_ma": float(spec.get("w_ma", 0.35 if style != "oscillation" else 0.25)),
        "w_vwap": float(spec.get("w_vwap", 0.10 if style != "oscillation" else -0.55)),
        "w_quiet": float(spec.get("w_quiet", 0.10 if style != "oscillation" else 0.30)),
    }

    folds = _build_wfo_folds(days, eval_start=start, step_months=eff_step, allow_partial_tail=eff_partial)
    day_to_fold: dict[str, dict[str, Any]] = {}
    exec_days: list[str] = []
    for fld in folds:
        for fd in fld["days"]:
            day_to_fold[fd] = fld
            exec_days.append(fd)
    days = exec_days
    if len(days) < 5:
        return {
            "net_pnl": 0.0,
            "net_return": 0.0,
            "cagr_pct": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "closed_trades": 0,
            "win_rate": 0.0,
            "realized_payoff": 0.0,
            "closed_expectancy": 0.0,
            "eval_days": len(days),
            "eval_start": start,
            "eval_end": end,
            "reopt_folds": len(folds),
            "partial_tail_days": 0,
            "top1_symbol": "",
            "top1_profit_share": 0.0,
            "net_pnl_ex_top1": 0.0,
            "blocked_fills": 0,
            "positive_years": 0,
            "total_years": 0,
            "yearly_returns": {},
            "subwindows": [],
            "signal_days": [],
            "monthly_pools_sig": [],
            "fold_params_sig": [],
            "avg_pool_turnover": 0.0,
            "etf_hibernation_pct": 0.0,
            "benchmark_511260_net": 0.0,
            "excess_vs_511260": 0.0,
            "daily_equity": [],
            "monthly_audit": [],
        }

    initial_cash = 200000.0
    cap_slot = initial_cash / max_positions
    fee_rate = float(dataset.get("fee", {}).get("commission_rate", 0.00025)) * cost_multiplier
    stamp = float(dataset.get("fee", {}).get("sell_stamp_rate", 0.0005)) * cost_multiplier
    slippage = float(dataset.get("slippage") or 0.001) * cost_multiplier
    etf_oneway = float(dataset.get("fee", {}).get("etf_oneway_cost", 0.0004)) * cost_multiplier

    cash = initial_cash
    holdings: dict[str, dict[str, Any]] = {}
    pending: list[tuple[str, str, bool]] = []
    cooldown_until: dict[str, int] = {}
    closed_trades_log: list[dict[str, Any]] = []
    pnl_by_symbol: dict[str, float] = {}
    signal_events: list[tuple[str, str]] = []
    monthly_pools_sig: list[tuple[str, tuple[str, ...]]] = []
    fold_params_sig: list[tuple[str, tuple[tuple[str, int, float, float], ...]]] = []
    monthly_audit: list[dict[str, Any]] = []
    daily_equity: list[tuple[str, float]] = []
    peak_eq = initial_cash
    max_dd = 0.0
    blocked_fills = 0

    # Frozen initial pool (for WFO-0 static_all control)
    prior_days = [d for d in cal if d < days[0]]
    init_cut = prior_days[-1] if prior_days else days[0]
    frozen_initial = (
        _select_monthly_pool(
            feats, init_cut, pool_mode="monthly_balanced", pool_size=pool_size, selector_win=selector_win, style=style
        )
        if pool_mode == "static_all"
        else None
    )

    cur_fold_key = ""
    active_pool: list[str] = []
    active_pool_set: set[str] = set()
    param_by_sym: dict[str, dict[str, Any]] = {}
    turnovers: list[float] = []

    # 511260.SH cash hibernation state (strictly T-1 causal: enters after observing a flat-cash close)
    in_etf = False
    was_flat_prev = True
    etf_days = 0
    etf_ret = feats["etf_ret"]

    for day_idx, day in enumerate(days):
        fld = day_to_fold[day]
        fold_key = fld["fold_start"]
        if fold_key != cur_fold_key:
            # Strictly causal fold cutoff: last trading day STRICTLY BEFORE this fold's first day!
            prev_cal_idx = feats["cal_idx"][day] - 1
            cut_day = cal[prev_cal_idx] if prev_cal_idx >= 0 else day
            train_start_dates: list[str | None] | None = None
            if eff_lookback_int is not None:
                lb_start = _add_months_iso(fold_key, -eff_lookback_int)
                if eff_data_start and lb_start < eff_data_start:
                    lb_start = eff_data_start
                train_start_dates = [lb_start]
            prev_set = set(active_pool_set)
            active_pool = _select_monthly_pool(
                feats,
                cut_day,
                pool_mode=pool_mode,
                pool_size=pool_size,
                selector_win=selector_win,
                style=style,
                frozen_initial=frozen_initial,
            )
            active_pool_set = set(active_pool)
            if prev_set:
                turnovers.append(len(active_pool_set - prev_set) / max(1, len(active_pool_set)))
            monthly_pools_sig.append((fold_key, tuple(sorted(active_pool))))
            opt_ck = (
                id(dataset),
                truncate_before,
                eff_data_start,
                cut_day,
                tuple(active_pool),
                opt_mode,
                eff_obj,
                eff_cycles,
                tuple(train_windows),
                tuple(train_start_dates) if train_start_dates else None,
                round(shrinkage, 4),
                style,
                default_params["w_mom"],
                default_params["w_ma"],
                default_params["w_vwap"],
                default_params["w_quiet"],
                default_params["cycle_w"],
                default_params["entry_th"],
                default_params["trail_stop"],
                default_params["stop_loss"],
            )
            cached_opt = _WFO_OPT_CACHE.get(opt_ck)
            if cached_opt is not None:
                param_by_sym, opt_meta = cached_opt
            else:
                param_by_sym, opt_meta = _optimize_month_params(
                    feats,
                    active_pool,
                    cut_day,
                    opt_mode=opt_mode,
                    train_windows=train_windows,
                    default_params=default_params,
                    shrinkage=shrinkage,
                    style=style,
                    cycle_candidates=eff_cycles,
                    train_start_dates=train_start_dates,
                    opt_objective=eff_obj,
                )
                if len(_WFO_OPT_CACHE) >= 2400:
                    _WFO_OPT_CACHE.clear()
                _WFO_OPT_CACHE[opt_ck] = (param_by_sym, opt_meta)
            fold_params_sig.append(
                (
                    fold_key,
                    tuple(
                        (s, int(param_by_sym[s]["cycle_w"]), float(param_by_sym[s]["entry_th"]), float(param_by_sym[s]["trail_stop"]))
                        for s in sorted(param_by_sym.keys())
                    ),
                )
            )
            # Optional force-exit on dropped stocks at start of new fold
            if dropoff_policy == "force_exit" and prev_set:
                for held_sym in list(holdings.keys()):
                    if held_sym not in active_pool_set and not any(p[0] == held_sym and p[1] == "sell" for p in pending):
                        pending.append((held_sym, "sell", False))
            if len(monthly_audit) < 72:
                monthly_audit.append(
                    {
                        "fold": fld["fold_index"],
                        "period": f"{fld['first_day']}..{fld['last_day']}",
                        "month": fold_key[:7],
                        "cut_day": cut_day,
                        "pool_n": len(active_pool),
                        "is_partial_tail": fld["is_partial_tail"],
                        **opt_meta,
                    }
                )
            cur_fold_key = fold_key

        # 511260.SH hibernation return on confirmed flat-cash days (strictly T-1)
        is_flat_morning = (not holdings) and (not any(side == "buy" for _, side, _ in pending))
        if idle_etf_511260:
            if is_flat_morning and was_flat_prev:
                if not in_etf:
                    cash *= 1.0 - etf_oneway
                    in_etf = True
                cash *= 1.0 + etf_ret.get(day, 0.0)
                etf_days += 1
            elif in_etf:
                cash *= 1.0 - etf_oneway
                in_etf = False

        # Execute pending T+1 open orders
        carried_sells: list[tuple[str, str, bool]] = []
        for sym, side, is_stop in pending:
            sf = feats["syms"].get(sym)
            if not sf:
                continue
            si = sf["idx"].get(day)
            if si is None:
                if side == "sell":
                    carried_sells.append((sym, side, is_stop))
                continue
            op = float(sf["open"][si])
            oex = sf["oex"][si]
            lim = sf["lim"][si]
            if (oex and oex != "NORMAL") or op <= 0:
                blocked_fills += 1
                if side == "sell":
                    carried_sells.append((sym, side, is_stop))
                continue
            if side == "sell":
                dn = sf["dn_lim"][si]
                if lim == "limit_down_open" or (lim == "LIMITED" and dn is not None and op <= dn + 1e-6):
                    blocked_fills += 1
                    carried_sells.append((sym, side, is_stop))
                    continue
                hld = holdings.pop(sym, None)
                if not hld:
                    continue
                cur_adj = float(sf["adj"][si]) if sf["adj"][si] > 0 else hld["entry_adj"]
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
                    cooldown_until[sym] = day_idx + cooldown_days
            else:
                up = sf["up_lim"][si]
                if sym in holdings or len(holdings) >= max_positions:
                    continue
                if lim == "limit_up_open" or (lim == "LIMITED" and up is not None and op >= up - 1e-6):
                    blocked_fills += 1
                    continue
                px = round(op * (1.0 + slippage), 4)
                s20 = float(sf["std20"][si - 1]) if si > 0 and np.isfinite(sf["std20"][si - 1]) else 0.03
                vol_budget = (vol_target * initial_cash) / max(0.015, s20)
                budget = min(cash, cap_slot, vol_budget)
                if dd_smooth_span is not None and dd_smooth_span > 1e-6 and peak_eq > 0:
                    cur_est = cash + sum(h["last_val"] for h in holdings.values())
                    cur_dd = max(0.0, (peak_eq - cur_est) / peak_eq)
                    damp = 1.0 - (1.0 - dd_smooth_floor) * min(1.0, cur_dd / dd_smooth_span)
                    budget *= damp
                elif dd_throttle_pct is not None and peak_eq > 0:
                    cur_est = cash + sum(h["last_val"] for h in holdings.values())
                    if (peak_eq - cur_est) / peak_eq >= dd_throttle_pct:
                        budget *= 0.5
                qty = _calc_qty_board(budget, px, sf["qrules"], sym)
                if qty <= 0:
                    continue
                notional = qty * px
                fee = max(5.0 * cost_multiplier, notional * fee_rate)
                if notional + fee > cash:
                    continue
                cash -= notional + fee
                entry_adj = float(sf["adj"][si]) if sf["adj"][si] > 0 else 1.0
                prm = param_by_sym.get(sym) or default_params
                holdings[sym] = {
                    "qty": qty,
                    "entry": px,
                    "cost": notional + fee,
                    "entry_adj": entry_adj,
                    "entry_ac": float(sf["ao"][si]),
                    "peak_ac": float(sf["ac"][si]),
                    "last_val": qty * float(sf["close"][si]),
                    "trail_stop": float(prm["trail_stop"]),
                    "stop_loss": float(prm["stop_loss"]),
                    "entry_day_idx": day_idx,
                }
        pending = carried_sells

        # Mark to market (suspended days keep last_val)
        eq = cash
        for sym, hld in holdings.items():
            sf = feats["syms"][sym]
            si = sf["idx"].get(day)
            if si is not None:
                cur_adj = float(sf["adj"][si]) if sf["adj"][si] > 0 else hld["entry_adj"]
                hld["last_val"] = hld["qty"] * float(sf["close"][si]) * (cur_adj / hld["entry_adj"])
                if float(sf["ac"][si]) > hld["peak_ac"]:
                    hld["peak_ac"] = float(sf["ac"][si])
            eq += hld["last_val"]
        daily_equity.append((day, eq))
        if eq > peak_eq:
            peak_eq = eq
        if peak_eq > 0:
            max_dd = max(max_dd, (peak_eq - eq) / peak_eq)

        was_flat_prev = len(holdings) == 0
        breadth = feats["breadth60"].get(day, 0.0)

        # Exits at close t (T+1 open)
        pending_sells = {p[0] for p in pending if p[1] == "sell"}
        for sym, hld in holdings.items():
            if sym in pending_sells:
                continue
            sf = feats["syms"][sym]
            si = sf["idx"].get(day)
            if si is None:
                continue
            ac_v = float(sf["ac"][si])
            hit_hard = ac_v <= hld["entry_ac"] * (1.0 - hld["stop_loss"])
            if style == "oscillation":
                hit_tp = ac_v >= hld["entry_ac"] * (1.0 + hld["trail_stop"])
                hit_ma = False
            else:
                hit_tp = ac_v <= hld["peak_ac"] * (1.0 - hld["trail_stop"])
                hit_ma = bool(np.isfinite(sf["ma20"][si]) and ac_v < float(sf["ma20"][si]))
            hit_br = bool(breadth_exit_f is not None and breadth < breadth_exit_f)
            hit_time = bool(max_hold_days is not None and (day_idx - int(hld.get("entry_day_idx", day_idx))) >= max_hold_days)
            if hit_hard or hit_tp or hit_ma or hit_br or hit_time:
                pending.append((sym, "sell", hit_hard))
                pending_sells.add(sym)

        # Entries at close t (ONLY from Month M's active_pool using Month M's locked param_by_sym!)
        free_slots = max_positions - (len(holdings) - len(pending_sells))
        if free_slots > 0 and breadth >= breadth_entry_min:
            cands: list[tuple[float, str]] = []
            for sym in active_pool:
                if sym in holdings or day_idx < cooldown_until.get(sym, -1):
                    continue
                sf = feats["syms"].get(sym)
                if not sf:
                    continue
                si = sf["idx"].get(day)
                prm = param_by_sym.get(sym) or default_params
                cw = int(prm["cycle_w"])
                if si is None or si < cw + 5:
                    continue
                cyc = sf["by_cycle"][cw]
                ms = cyc["ma_s"][si]
                if not np.isfinite(ms) or ms <= 1e-9:
                    continue
                ac_v = float(sf["ac"][si])
                if style == "oscillation":
                    if ac_v < float(ms) * 0.92:
                        continue
                else:
                    if ac_v <= float(ms):
                        continue
                comp_v = (
                    float(prm["w_mom"]) * float(cyc["i_mom"][si])
                    + float(prm["w_ma"]) * float(cyc["i_ma"][si])
                    + float(prm["w_vwap"]) * float(cyc["i_vwap"][si])
                    + float(prm["w_quiet"]) * float(sf["i_quiet"][si])
                )
                if comp_v >= float(prm["entry_th"]):
                    cands.append((comp_v, sym))
            cands.sort(key=lambda x: (-x[0], x[1]))
            for _, sym in cands[:free_slots]:
                pending.append((sym, "buy", False))
                signal_events.append((day, sym))

    end_eq = daily_equity[-1][1]
    net_pnl = end_eq - initial_cash
    years_f = max(0.25, len(days) / 243.0)
    cagr_pct = ((end_eq / initial_cash) ** (1.0 / years_f) - 1.0) * 100.0 if end_eq > 0 else -100.0
    calmar = (cagr_pct / (max_dd * 100.0)) if max_dd > 1e-9 else 0.0
    eq_vals = np.array([e for _, e in daily_equity], dtype=np.float64)
    eq_rets = np.diff(eq_vals) / np.maximum(1e-9, eq_vals[:-1]) if len(eq_vals) > 2 else np.zeros(0)
    eq_std = float(np.std(eq_rets)) if len(eq_rets) > 5 else 0.0
    sharpe = (float(np.mean(eq_rets)) / eq_std * math.sqrt(243.0)) if eq_std > 1e-8 else 0.0
    partial_tail_days = sum(len(f["days"]) for f in folds if f["is_partial_tail"])

    pnls = [t["pnl"] for t in closed_trades_log]
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p <= 0]
    closed_n = len(pnls)
    win_rate = len(wins) / closed_n if closed_n else 0.0
    payoff = ((sum(wins) / len(wins)) / (sum(losses) / len(losses))) if (wins and losses) else (2.0 if wins else 0.0)
    expectancy = sum(pnls) / closed_n if closed_n else 0.0

    # Concentration
    pos_syms = sorted(((s, v) for s, v in pnl_by_symbol.items() if v > 0), key=lambda x: x[1], reverse=True)
    tot_pos = sum(v for _, v in pos_syms)
    top1_sym = pos_syms[0][0] if pos_syms else ""
    top1_prof = pos_syms[0][1] if pos_syms else 0.0
    top1_share = (top1_prof / tot_pos) if tot_pos > 1e-9 else 0.0
    net_ex_top1 = net_pnl - top1_prof

    # Calendar-year breakdown
    yearly: dict[str, float] = {}
    by_yr: dict[str, list[float]] = {}
    for d, e in daily_equity:
        by_yr.setdefault(d[:4], []).append(e)
    prev_yr_end = initial_cash
    for yr in sorted(by_yr.keys()):
        yr_end = by_yr[yr][-1]
        yearly[yr] = round(yr_end - prev_yr_end, 2)
        prev_yr_end = yr_end
    pos_years = sum(1 for v in yearly.values() if v > 0.0)

    # 4 chronological subwindows
    n_days = len(days)
    chunk = max(1, n_days // 4)
    subwindows = []
    prev_sw_eq = initial_cash
    for k in range(4):
        s_i = k * chunk
        e_i = n_days if k == 3 else min(n_days, (k + 1) * chunk)
        if s_i >= n_days:
            break
        w_s, w_e = days[s_i], days[e_i - 1]
        sw_end = daily_equity[e_i - 1][1]
        w_pnl = sw_end - prev_sw_eq
        prev_sw_eq = sw_end
        wt = [t["pnl"] for t in closed_trades_log if w_s <= t["day"] <= w_e]
        subwindows.append(
            {
                "id": f"W{k + 1}",
                "period": f"{w_s}..{w_e}",
                "net_pnl": _round(w_pnl, 2),
                "closed_trades": len(wt),
                "win_rate": _round(sum(1 for p in wt if p > 0) / len(wt), 4) if wt else 0.0,
            }
        )

    # Passive 511260.SH Buy & Hold benchmark on exact same days
    eac = feats["etf_ac"]
    bh_days = [d for d in days if d in eac]
    if len(bh_days) >= 2 and eac[bh_days[0]] > 0:
        bh_net = initial_cash * (eac[bh_days[-1]] / eac[bh_days[0]] - 1.0)
    else:
        bh_net = 0.0

    # Bear (2020-2024) vs Bull (2024-2026) split
    eq_map = dict(daily_equity)
    bear_days = [d for d in days if "2020-09-01" <= d <= "2024-07-31"]
    bull_days = [d for d in days if "2024-08-01" <= d <= "2026-08-31"]
    bear_net = (eq_map[bear_days[-1]] - eq_map[bear_days[0]]) if len(bear_days) >= 2 else 0.0
    bull_net = (eq_map[bull_days[-1]] - eq_map[bull_days[0]]) if len(bull_days) >= 2 else 0.0

    return {
        "net_pnl": _round(net_pnl, 2),
        "net_return": _round(net_pnl / initial_cash, 4),
        "cagr_pct": _round(cagr_pct, 2),
        "sharpe": _round(sharpe, 2),
        "max_drawdown": _round(max_dd, 4),
        "calmar": _round(calmar, 2),
        "closed_trades": closed_n,
        "win_rate": _round(win_rate, 4),
        "realized_payoff": _round(payoff, 4),
        "closed_expectancy": _round(expectancy, 2),
        "eval_days": len(days),
        "eval_start": days[0],
        "eval_end": days[-1],
        "reopt_folds": len(folds),
        "partial_tail_days": partial_tail_days,
        "top1_symbol": top1_sym,
        "top1_profit_share": _round(top1_share, 4),
        "net_pnl_ex_top1": _round(net_ex_top1, 2),
        "blocked_fills": blocked_fills,
        "positive_years": pos_years,
        "total_years": len(yearly),
        "yearly_returns": yearly,
        "bear_20_24_net": _round(bear_net, 2),
        "bull_24_26_net": _round(bull_net, 2),
        "subwindows": subwindows,
        "signal_days": signal_events,
        "monthly_pools_sig": monthly_pools_sig,
        "fold_params_sig": fold_params_sig,
        "avg_pool_turnover": _round(sum(turnovers) / len(turnovers), 4) if turnovers else 0.0,
        "etf_hibernation_pct": _round((etf_days / max(1, len(days))) * 100.0, 1),
        "benchmark_511260_net": _round(bh_net, 2),
        "excess_vs_511260": _round(net_pnl - bh_net, 2),
        "daily_equity": [(d, _round(e, 2)) for d, e in daily_equity],
        "monthly_audit": monthly_audit[-12:],
    }


def verify_walk_forward(candidate_spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Run strictly T-1 causal Walk-Forward evaluation (supports 12/18/24M 3-month-step & legacy 72M monthly)."""
    vcfg = contract.get("verifier_config") or {}
    gates_cfg = contract.get("gates") or {}
    if isinstance(vcfg.get("dataset_obj"), dict):
        dataset = vcfg["dataset_obj"]
        source_label = str(vcfg.get("dataset_label") or dataset.get("_source") or "in_memory_dataset")
    else:
        dataset, source_label = load_wfo_dataset(vcfg.get("dataset_path"))
    is_synth = dataset.get("_source") == "synthetic_fixture"

    cal = dataset["calendar"]
    data_start = str(vcfg.get("data_start") or "").strip() or None
    if is_synth and data_start and data_start > cal[len(cal) // 2]:
        data_start = None
    eval_start = str(vcfg.get("eval_start") or dataset.get("deployment", {}).get("start") or cal[len(cal) // 3])
    if is_synth and eval_start > cal[-20]:
        eval_start = str(dataset.get("deployment", {}).get("start") or cal[len(cal) // 3])
    allow_latest = bool(vcfg.get("allow_latest_data", False))
    if is_synth or allow_latest:
        eval_end = str(vcfg.get("eval_end") or cal[-1])
    else:
        eval_end = min(str(vcfg.get("eval_end") or "2026-08-31"), "2026-08-31")

    raw_lb_wins = vcfg.get("lookback_windows_months")
    lb_windows: list[int] = (
        [max(3, min(48, int(w))) for w in raw_lb_wins]
        if isinstance(raw_lb_wins, (list, tuple)) and raw_lb_wins and not is_synth
        else []
    )
    reopt_step = vcfg.get("reopt_step_months")
    reopt_step_int = int(reopt_step) if reopt_step is not None else (3 if lb_windows else None)
    allow_partial = bool(vcfg.get("allow_partial_tail_step", True))
    default_obj = str(vcfg.get("opt_objective") or ("sharpe" if lb_windows else "balanced")).strip().lower()
    raw_cycles = vcfg.get("cycle_candidates")
    default_cycles = (
        tuple(int(c) for c in raw_cycles if int(c) in ALL_SUPPORTED_CYCLES)
        if isinstance(raw_cycles, (list, tuple)) and raw_cycles
        else (MF_DEFAULT_CYCLES if lb_windows else CANDIDATE_CYCLES)
    )

    base_spec = dict(
        vcfg.get("baseline_spec")
        or {
            "pool_mode": "static_all",
            "opt_mode": "static",
            "strategy_style": "momentum",
            "pool_size": 21,
            "cycle_window": 20 if lb_windows else 40,
            "entry_threshold": 0.85,
            "trail_stop_pct": 0.14,
            "stop_loss_pct": 0.07,
            "breadth_entry_min": 0.45,
            "breadth_exit_min": 0.30,
            "dd_throttle_pct": None if lb_windows else 0.10,
            "max_positions": 7,
            "idle_etf_511260": False,
        }
    )
    cand_spec = {**base_spec, **(candidate_spec or {})}
    eff_obj = str(cand_spec.get("opt_objective") or default_obj).strip().lower()
    if eff_obj not in VALID_OPT_OBJECTIVES:
        eff_obj = "sharpe"
    primary_lb = (
        int(cand_spec.get("lookback_months") or vcfg.get("primary_lookback_months") or max(lb_windows))
        if lb_windows
        else (int(cand_spec["lookback_months"]) if cand_spec.get("lookback_months") is not None else None)
    )
    sim_kw: dict[str, Any] = {
        "eval_start": eval_start,
        "eval_end": eval_end,
        "data_start": data_start,
        "lookback_months": primary_lb,
        "reopt_step_months": reopt_step_int,
        "allow_partial_tail": allow_partial,
        "opt_objective": eff_obj,
        "cycle_candidates": default_cycles,
    }

    # Control baseline (WFO-0 static) at 1.5x cost
    base_15 = _simulate_walk_forward(dataset, base_spec, cost_multiplier=1.5, **sim_kw)
    cand_10 = _simulate_walk_forward(dataset, cand_spec, cost_multiplier=1.0, **sim_kw)
    cand_15 = _simulate_walk_forward(dataset, cand_spec, cost_multiplier=1.5, **sim_kw)

    # Multi-window 12 / 18 / 24 month aligned evaluation when configured
    window_comparison: list[dict[str, Any]] = []
    if lb_windows:
        for lb_m in lb_windows:
            if lb_m == primary_lb:
                w15, w10 = cand_15, cand_10
            else:
                w_kw = {**sim_kw, "lookback_months": lb_m}
                w15 = _simulate_walk_forward(dataset, cand_spec, cost_multiplier=1.5, **w_kw)
                w10 = _simulate_walk_forward(dataset, cand_spec, cost_multiplier=1.0, **w_kw)
            window_comparison.append(
                {
                    "lookback_months": lb_m,
                    "net_pnl_1_5x": w15["net_pnl"],
                    "net_pnl_1x": w10["net_pnl"],
                    "cagr_pct": w15["cagr_pct"],
                    "sharpe": w15["sharpe"],
                    "max_drawdown": w15["max_drawdown"],
                    "calmar": w15["calmar"],
                    "closed_trades": w15["closed_trades"],
                    "reopt_folds": w15["reopt_folds"],
                    "partial_tail_days": w15["partial_tail_days"],
                    "excess_vs_511260": w15["excess_vs_511260"],
                    "passed_positive": (w15["net_pnl"] or 0.0) > 0.0,
                }
            )

    # Witness 1: Strictly causal T-1 Walk-Forward midpoint truncation (fold pools + per-stock params + daily signals!)
    eval_days = [d for d in cal if eval_start <= d <= eval_end]
    mid_day = eval_days[len(eval_days) // 2] if len(eval_days) >= 10 else eval_days[-1]
    trunc = _simulate_walk_forward(dataset, cand_spec, cost_multiplier=1.0, truncate_before=mid_day, **sim_kw)
    full_sig_prefix = [s for s in cand_10["signal_days"] if s[0] <= mid_day]
    full_pool_prefix = [p for p in cand_10["monthly_pools_sig"] if p[0] <= mid_day]
    trunc_pool_prefix = [p for p in trunc["monthly_pools_sig"] if p[0] <= mid_day]
    full_param_prefix = [p for p in cand_10["fold_params_sig"] if p[0] <= mid_day]
    trunc_param_prefix = [p for p in trunc["fold_params_sig"] if p[0] <= mid_day]
    causality_ok = (
        (full_sig_prefix == trunc["signal_days"])
        and (full_pool_prefix == trunc_pool_prefix)
        and (full_param_prefix == trunc_param_prefix)
    )

    # Witness 2: Parameter sensitivity guard (perturb breadth_entry_min which affects all opt_modes)
    cur_br = float(cand_spec.get("breadth_entry_min", 0.45))
    pert_br = min(0.96, cur_br + 0.35) if cur_br < 0.60 else max(0.05, cur_br - 0.35)
    pert = _simulate_walk_forward(
        dataset,
        {**cand_spec, "breadth_entry_min": pert_br},
        cost_multiplier=1.5,
        **sim_kw,
    )
    sensitivity_ok = (len(cand_15["signal_days"]) == 0) or (pert["signal_days"] != cand_15["signal_days"])

    min_trades = int(gates_cfg.get("min_closed_trades", 5 if is_synth else (20 if lb_windows else 45)))
    max_dd = float(gates_cfg.get("max_drawdown", 0.35 if is_synth else 0.18))
    default_min_pos_y = 1 if (is_synth or (cand_15["total_years"] <= 2)) else 4
    min_pos_years = min(int(gates_cfg.get("min_positive_years", default_min_pos_y)), max(1, cand_15["total_years"]))
    max_top1 = float(gates_cfg.get("max_top1_profit_share", 0.90 if is_synth else 0.45))

    delta_vs_static = _round((cand_15["net_pnl"] or 0.0) - (base_15["net_pnl"] or 0.0), 2)
    is_self_control = cand_spec.get("pool_mode") == "static_all" and cand_spec.get("opt_mode") == "static" and not cand_spec.get("idle_etf_511260")
    beat_static = True if is_self_control else ((delta_vs_static or 0.0) > 0.0)
    uses_etf = bool(cand_spec.get("idle_etf_511260"))
    beats_bond = (cand_15["excess_vs_511260"] or 0.0) > 0.0
    pos_lb_wins = sum(1 for w in window_comparison if w["passed_positive"])
    min_pos_wins = int(gates_cfg.get("min_positive_windows", 2)) if lb_windows else 0

    window_label = f"{primary_lb}月回看/步长{reopt_step_int or 1}月" if lb_windows else "72月样本外"
    gates = [
        {"name": "T-1 滚动因果截断校验", "passed": causality_ok, "actual": f"截断日 {mid_day} 池+逐股参数+信号完全一致" if causality_ok else "检测到未来函数泄漏", "threshold": "100%一致"},
        {"name": f"{window_label} 1.5x 净利", "passed": (cand_15["net_pnl"] or 0.0) > 0.0, "actual": f"{cand_15['net_pnl']:+.0f} (CAGR {cand_15['cagr_pct']}% · Sharpe {cand_15['sharpe']})", "threshold": "> 0"},
        {"name": "已平仓样本数", "passed": cand_15["closed_trades"] >= min_trades, "actual": cand_15["closed_trades"], "threshold": f">= {min_trades}"},
        {"name": "最大回撤上限", "passed": (cand_15["max_drawdown"] or 0.0) <= max_dd, "actual": f"{(cand_15['max_drawdown'] or 0)*100:.1f}%", "threshold": f"<= {max_dd*100:.0f}%"},
        {"name": "年度正收益覆盖", "passed": cand_15["positive_years"] >= min_pos_years, "actual": f"{cand_15['positive_years']}/{cand_15['total_years']} 年", "threshold": f">= {min_pos_years} 年"},
        {"name": "单股集中度护栏", "passed": (cand_15["top1_profit_share"] or 0.0) <= max_top1 and (cand_15["net_pnl_ex_top1"] or 0.0) > 0.0, "actual": f"Top1 {(cand_15['top1_profit_share'] or 0)*100:.1f}% / 剔Top1 {cand_15['net_pnl_ex_top1']:+.0f}", "threshold": f"<={max_top1*100:.0f}% 且剔Top1>0"},
        {"name": "跑赢静态对照 (WFO-0)", "passed": beat_static, "actual": f"Δ静态 {delta_vs_static:+.0f} (静态基线 {base_15['net_pnl']:+.0f})", "threshold": "> 0"},
    ]
    if lb_windows:
        win_brief = " / ".join(f"{w['lookback_months']}M:{w['net_pnl_1_5x']:+.0f}" for w in window_comparison)
        gates.append(
            {
                "name": "三窗滚动稳定性 (12/18/24月)",
                "passed": pos_lb_wins >= min_pos_wins,
                "actual": f"{pos_lb_wins}/{len(window_comparison)} 窗正收益 ({win_brief})",
                "threshold": f">= {min_pos_wins}/{len(window_comparison)} 窗 > 0",
            }
        )
    if uses_etf and not is_synth:
        gates.append(
            {
                "name": "跑赢纯国债 511260 基准",
                "passed": beats_bond,
                "actual": f"超额 {cand_15['excess_vs_511260']:+.0f} (纯511260 {cand_15['benchmark_511260_net']:+.0f})",
                "threshold": "> 0 (证明有真股票Alpha)",
            }
        )

    witness_ok = causality_ok and sensitivity_ok
    all_passed = witness_ok and all(g["passed"] for g in gates)
    if not witness_ok:
        verdict = "FAIL_CLOSED"
    elif all_passed:
        verdict = "GO"
    elif (cand_15["net_pnl"] or 0.0) > 0.0 or (delta_vs_static or 0.0) > 0.0:
        verdict = "RE_ESTIMATE"
    else:
        verdict = "NO_EFFECT"

    score = _round(
        (float(cand_15["net_pnl"] or 0.0) / 2500.0)
        + (float(cand_15["calmar"] or 0.0) * 35.0)
        + (float(cand_15["sharpe"] or 0.0) * 12.0 if lb_windows else 0.0)
        + (cand_15["positive_years"] * 5.0)
        + (pos_lb_wins * 4.0 if lb_windows else 0.0)
        - (float(cand_15["max_drawdown"] or 0.0) * 90.0)
        + (15.0 if all_passed else 0.0)
        - (100.0 if not witness_ok else 0.0),
        3,
    )
    paired_subs = [
        {**cw, "baseline_net_pnl": bw["net_pnl"], "beat_baseline": (cw["net_pnl"] or 0.0) > (bw["net_pnl"] or 0.0)}
        for cw, bw in zip(cand_15["subwindows"], base_15["subwindows"])
    ]
    etf_note = f" ｜ 511260休眠 {cand_15['etf_hibernation_pct']}%（超额国债 {cand_15['excess_vs_511260']:+.0f}）" if uses_etf else ""
    win_parts = [f"{w['lookback_months']}M:{w['net_pnl_1_5x']:+.0f}" for w in window_comparison]
    win_note = f" ｜ 三窗 {'/'.join(win_parts)}" if win_parts else ""
    summary = (
        f"[{verdict} · {cand_spec['pool_mode']}/{cand_spec['opt_mode']} · {eff_obj}] "
        f"{window_label} 1.5x {cand_15['net_pnl']:+.0f}（CAGR {cand_15['cagr_pct']}% · Sharpe {cand_15['sharpe']} · DD {(cand_15['max_drawdown'] or 0)*100:.1f}% · "
        f"Calmar {cand_15['calmar']} · {cand_15['closed_trades']}笔 · {cand_15['reopt_folds']}期滚动 · 胜率 {(cand_15['win_rate'] or 0)*100:.1f}% · "
        f"正年 {cand_15['positive_years']}/{cand_15['total_years']}）"
        f" ｜ Δ静态WFO-0 {delta_vs_static:+.0f}{win_note}{etf_note}"
    )

    skip_k = {"signal_days", "monthly_pools_sig", "fold_params_sig", "daily_equity", "subwindows", "monthly_audit"}
    cand_metrics = {k: v for k, v in cand_15.items() if k not in skip_k}
    cand_metrics["stress_1_5x_net_pnl"] = cand_15["net_pnl"]
    cand_metrics["net_pnl_1x"] = cand_10["net_pnl"]
    if window_comparison:
        cand_metrics["positive_lookback_windows"] = pos_lb_wins
        for w in window_comparison:
            cand_metrics[f"wfo_{w['lookback_months']}m_net"] = w["net_pnl_1_5x"]
    base_metrics = {k: v for k, v in base_15.items() if k not in skip_k}
    base_metrics["stress_1_5x_net_pnl"] = base_15["net_pnl"]

    from .strategy_factory import equity_to_daily_returns

    return {
        "schema": SCHEMA,
        "verifier_id": "walk_forward_v1",
        "yardstick_version": "wfo_3win_qstep_v2" if lb_windows else "wfo_72m_v1",
        "data_source": source_label,
        "eval_window": (
            f"{cand_15['eval_start']}..{cand_15['eval_end']} ({cand_15['eval_days']} 交易日 · "
            f"{cand_15['reopt_folds']} 期滚动/步长{reopt_step_int or 1}月"
            + (f" · 尾期{cand_15['partial_tail_days']}日" if cand_15["partial_tail_days"] else "")
            + ")"
        ),
        "passed": all_passed,
        "verdict": verdict,
        "score": score,
        "summary": summary,
        "metrics": cand_metrics,
        "baseline_metrics": base_metrics,
        "increment": {"net_pnl": delta_vs_static, "stress_1_5x_net_pnl": delta_vs_static},
        "daily_returns": equity_to_daily_returns(cand_15.get("daily_equity") or []),
        "subwindows": paired_subs,
        "window_comparison": window_comparison,
        "monthly_audit": cand_15["monthly_audit"],
        "checks": [
            {"name": "T-1 滚动因果截断校验", "passed": causality_ok, "detail": f"截断日 {mid_day} 前 {len(full_pool_prefix)} 期池+逐股参数锁与 {len(full_sig_prefix)} 条信号 100% 一致" if causality_ok else "发现前视泄漏"},
            {"name": "参数敏感性防错", "passed": sensitivity_ok, "detail": f"非静态硬编码（阻断涨跌停/停牌 {cand_15['blocked_fills']} 次 · 期均换手 {(cand_15['avg_pool_turnover'] or 0)*100:.1f}%）"},
            {"name": "1.5x 成本压力与 511260 对照", "passed": (cand_15["net_pnl"] or 0.0) > 0.0, "detail": f"1.5x 净利 {cand_15['net_pnl']:+.0f} · 纯511260基准 {cand_15['benchmark_511260_net']:+.0f}"},
        ],
        "gates": gates,
        "failure_reasons": [f"{g['name']}未达标（实测 {g['actual']}，要求 {g['threshold']}）" for g in gates if not g["passed"]],
    }
