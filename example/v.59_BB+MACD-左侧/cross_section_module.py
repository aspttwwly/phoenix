from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


def load_industry_map(base_dir):
    base_dir = Path(base_dir)
    candidates = [
        base_dir / "industry_map.csv",
        base_dir / "industry_map.json",
        base_dir / "stock_industry_map.csv",
        base_dir / "stock_industry_map.json",
        base_dir.parent / "industry_map.csv",
        base_dir.parent / "industry_map.json",
    ]
    for path in candidates:
        if not path.exists():
            continue
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip()}
        else:
            df = pd.read_csv(path, encoding="utf-8-sig")
            cols = {str(c).strip(): c for c in df.columns}
            code_col = cols.get("symbol") or cols.get("代码") or cols.get("stock") or cols.get("code")
            ind_col = cols.get("industry") or cols.get("行业") or cols.get("申万一级") or cols.get("一级行业")
            if code_col and ind_col:
                out = {}
                for _, row in df.iterrows():
                    code = str(row.get(code_col, "")).strip()
                    industry = str(row.get(ind_col, "")).strip()
                    if code and industry:
                        out[code] = industry
                if out:
                    return out
    return {}


def _safe_float(value, default=np.nan):
    try:
        out = float(value)
    except Exception:
        return default
    return out if np.isfinite(out) else default


def _calc_threshold(history_df, col, q, fallback):
    if history_df.empty or col not in history_df.columns:
        return float(fallback)
    arr = pd.to_numeric(history_df[col], errors="coerce").dropna()
    if len(arr) < 10:
        return float(fallback)
    return float(arr.quantile(q))


def compute_cross_section(scan_rows, config=None, history_rows=None):
    config = config or {}
    rows = pd.DataFrame(scan_rows or [])
    if rows.empty:
        return {
            "eligible_universe_count": 0,
            "eligible_industry_count": 0,
            "signal_count": 0,
            "signal_industry_count": 0,
            "A_count": 0,
            "B_count": 0,
            "C_count": 0,
            "OSS_w": 0.0,
            "IBR": 0.0,
            "Top1_share": 0.0,
            "Top3_share": 0.0,
            "HHI": 0.0,
            "overlay_state": "normal",
            "comment": "无可用横截面样本",
            "industry_coverage_ratio": 0.0,
        }

    rows["eligible"] = rows.get("eligible", pd.Series(dtype=bool)).fillna(False).astype(bool)
    rows["signal_grade"] = rows.get("signal_grade", pd.Series(dtype=object)).astype(str).str.upper()
    rows["industry"] = rows.get("industry", pd.Series(dtype=object)).fillna("").astype(str).str.strip()
    rows["has_signal"] = rows.get("has_signal", pd.Series(dtype=bool)).fillna(False).astype(bool)

    eligible = rows[rows["eligible"]].copy()
    signaled = eligible[eligible["has_signal"]].copy()
    ab_signaled = signaled[signaled["signal_grade"].isin(["A", "B"])].copy()

    a_count = int((signaled["signal_grade"] == "A").sum())
    b_count = int((signaled["signal_grade"] == "B").sum())
    c_count = int((signaled["signal_grade"] == "C").sum())
    eligible_universe_count = int(len(eligible))

    oss_w = (
        (1.0 * a_count + 0.6 * b_count + 0.2 * c_count) / eligible_universe_count
        if eligible_universe_count > 0 else 0.0
    )

    eligible_industries = sorted({x for x in eligible["industry"] if x})
    signal_industries = sorted({x for x in ab_signaled["industry"] if x})
    eligible_industry_count = int(len(eligible_industries))
    signal_industry_count = int(len(signal_industries))
    industry_coverage_ratio = (len([x for x in eligible["industry"] if x]) / eligible_universe_count) if eligible_universe_count > 0 else 0.0
    min_industry_coverage = _safe_float((config.get("cross_section", {}) or {}).get("industry_min_coverage"), 0.8)
    industry_metrics_reliable = bool(industry_coverage_ratio >= min_industry_coverage and eligible_industry_count > 0)
    ibr = signal_industry_count / eligible_industry_count if eligible_industry_count > 0 else 0.0

    by_industry = ab_signaled.groupby("industry").size().sort_values(ascending=False)
    total_signal = int(len(ab_signaled))
    top1_share = float(by_industry.iloc[0] / total_signal) if total_signal > 0 and len(by_industry) else 0.0
    top3_share = float(by_industry.head(3).sum() / total_signal) if total_signal > 0 else 0.0
    hhi = float(((by_industry / total_signal) ** 2).sum()) if total_signal > 0 else 0.0

    history_df = pd.DataFrame(history_rows or [])
    rolling_cfg = (config.get("cross_section", {}) or {})
    oss_wait = _calc_threshold(history_df, "OSS_w", _safe_float(rolling_cfg.get("oss_wait_quantile"), 0.10), 0.02)
    oss_selective = _calc_threshold(history_df, "OSS_w", _safe_float(rolling_cfg.get("oss_selective_quantile"), 0.20), 0.04)
    ibr_wait = _calc_threshold(history_df, "IBR", _safe_float(rolling_cfg.get("ibr_wait_quantile"), 0.10), 0.15)
    ibr_selective = _calc_threshold(history_df, "IBR", _safe_float(rolling_cfg.get("ibr_selective_quantile"), 0.20), 0.25)
    top1_wait = _calc_threshold(history_df, "Top1_share", _safe_float(rolling_cfg.get("top1_wait_quantile"), 0.90), 0.60)
    top3_wait = _calc_threshold(history_df, "Top3_share", _safe_float(rolling_cfg.get("top3_wait_quantile"), 0.90), 0.85)

    overlay_state = "normal"
    comments = []
    if eligible_universe_count <= 0 or total_signal <= 0:
        overlay_state = "selective"
        comments.append("机会集为空或当日无A/B信号")
    if oss_w <= oss_wait:
        overlay_state = "wait"
        comments.append("OSS_w处于极低分位")
    elif oss_w <= oss_selective and overlay_state != "wait":
        overlay_state = "selective"
        comments.append("OSS_w偏低")

    if industry_metrics_reliable:
        if ibr <= ibr_wait and top1_share >= top1_wait:
            overlay_state = "wait"
            comments.append("行业广度过低且信号拥挤")
        elif overlay_state != "wait" and ibr <= ibr_selective and top3_share >= min(0.75, top3_wait):
            overlay_state = "selective"
            comments.append("行业广度偏低且前三行业集中")

    if industry_coverage_ratio < min_industry_coverage:
        comments.append("行业映射覆盖不足，横截面结果偏保守")

    return {
        "eligible_universe_count": eligible_universe_count,
        "eligible_industry_count": eligible_industry_count,
        "signal_count": int(len(signaled)),
        "signal_industry_count": signal_industry_count,
        "A_count": a_count,
        "B_count": b_count,
        "C_count": c_count,
        "OSS_w": round(float(oss_w), 6),
        "IBR": round(float(ibr), 6),
        "Top1_share": round(float(top1_share), 6),
        "Top3_share": round(float(top3_share), 6),
        "HHI": round(float(hhi), 6),
        "overlay_state": overlay_state,
        "comment": "；".join(comments) if comments else "横截面健康",
        "industry_coverage_ratio": round(float(industry_coverage_ratio), 6),
    }
