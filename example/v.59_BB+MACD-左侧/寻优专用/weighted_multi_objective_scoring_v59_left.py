#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
左侧策略多轮寻优评分脚本

读取 roundX/PRODUCTION_PARAMS_REVIEW.xlsx，
按多维指标 + 高分参数密集区，为每只股票选出更稳健的一组参数。
"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd


BEST_SCORE_FILE = "左侧多轮寻优_加权综合评分表.csv"
DETAIL_REPORT_FILE = "左侧多轮寻优_最终详细报告.csv"
OUTPUT_JSON = "PRODUCTION_PARAMS_MULTI_ROUND.json"
OUTPUT_REVIEW_XLSX = "PRODUCTION_PARAMS_MULTI_ROUND_REVIEW.xlsx"
FORMAL_JSON = "PRODUCTION_PARAMS.json"
FORMAL_REVIEW_XLSX = "PRODUCTION_PARAMS_REVIEW.xlsx"
BACKUP_DIRNAME = "multi_round_release_backups"
ACCU_JSON = "PRODUCTION_PARAMS_ACCU.json"
ACCU_REVIEW_XLSX = "PRODUCTION_PARAMS_REVIEW_ACCU.xlsx"
MIN_UPDATE_GAP_DAYS = 20

PARAM_COLS = [
    "bb_n",
    "bb_k",
    "bounce_days",
    "macd_fast",
    "macd_slow",
    "macd_signal",
    "macd_mode",
    "macd_window",
    "atr_n",
    "a1",
    "b1",
    "b2",
    "add_on",
    "cooldown",
]

METRIC_COLS = {
    "ann_ret": "M_ann_ret",
    "sharpe": "M_sharpe",
    "mdd": "M_mdd",
    "calmar": "M_calmar",
    "r2": "M_r_squared",
    "hit_rate": "M_hit_rate",
    "n_trades": "M_n_trades",
}

WEIGHTS = {
    "w_calmar": 0.30,
    "w_r2": 0.20,
    "w_annret": 0.20,
    "w_sharpe": 0.10,
    "w_hit": 0.10,
    "w_param": 0.10,
}

HIGH_SCORE_MIN_COUNT = 3
HIGH_SCORE_RATIO = 0.50
DENSE_KNN_NEIGHBORS = 2
DENSE_KNN_WEIGHT = 0.60
DENSE_CENTER_WEIGHT = 0.40


def normalize(series: pd.Series, ascending: bool = True) -> pd.Series:
    s = pd.to_numeric(series, errors="coerce").fillna(0.0)
    if len(s) == 0:
        return pd.Series(dtype=float, index=series.index)
    max_v = float(s.max())
    min_v = float(s.min())
    if math.isclose(max_v, min_v):
        return pd.Series([50.0] * len(s), index=s.index)
    if ascending:
        out = (s - min_v) / (max_v - min_v) * 100.0
    else:
        out = (max_v - s) / (max_v - min_v) * 100.0
    return out.reindex(series.index)


def discover_round_folders(script_dir: Path) -> List[Path]:
    round_dirs = []
    for p in script_dir.iterdir():
        if p.is_dir() and re.fullmatch(r"round\d+", p.name, flags=re.IGNORECASE):
            round_dirs.append(p)
    return sorted(round_dirs, key=lambda x: int(re.search(r"\d+", x.name).group()))


def load_round_review(round_dir: Path) -> pd.DataFrame:
    xlsx_path = round_dir / "PRODUCTION_PARAMS_REVIEW.xlsx"
    json_path = round_dir / "PRODUCTION_PARAMS.json"

    if xlsx_path.exists():
        df = pd.read_excel(xlsx_path)
    elif json_path.exists():
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        df = pd.json_normalize(data)
        df.columns = [
            c.replace("next_month_params.", "").replace("backtest_metrics.", "M_")
            for c in df.columns
        ]
    else:
        raise FileNotFoundError(f"{round_dir.name} 下既没有 PRODUCTION_PARAMS_REVIEW.xlsx，也没有 PRODUCTION_PARAMS.json")

    if df.empty:
        return df

    df = df.copy()
    if "symbol" not in df.columns:
        raise KeyError(f"{round_dir.name} 缺少 symbol 列")

    if "data_end_date" in df.columns:
        df["data_end_date"] = pd.to_datetime(df["data_end_date"], errors="coerce")
    if "created_at" in df.columns:
        df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")

    sort_cols = [c for c in ["symbol", "data_end_date", "created_at"] if c in df.columns]
    if sort_cols:
        asc = [True] + [False] * (len(sort_cols) - 1)
        df = df.sort_values(sort_cols, ascending=asc)
    df = df.drop_duplicates(subset=["symbol"], keep="first").reset_index(drop=True)
    df["Round"] = round_dir.name
    return df


def validate_round_stock_sets(round_map: Dict[str, pd.DataFrame]) -> None:
    sets = {name: set(df["symbol"].astype(str).tolist()) for name, df in round_map.items() if not df.empty}
    if not sets:
        raise RuntimeError("未发现任何有效的 round 数据")

    base_name = next(iter(sets))
    base_set = sets[base_name]
    for name, current in sets.items():
        if current != base_set:
            missing = sorted(list(base_set - current))
            extra = sorted(list(current - base_set))
            raise RuntimeError(
                f"股票集合不一致: {name} vs {base_name}; "
                f"缺少={missing[:10]}{'...' if len(missing) > 10 else ''}; "
                f"多出={extra[:10]}{'...' if len(extra) > 10 else ''}"
            )


def prepare_param_matrix(df: pd.DataFrame, cols: List[str]) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    for col in cols:
        s = df[col] if col in df.columns else pd.Series(index=df.index, dtype=object)
        if s.empty:
            out[col] = 0.0
            continue

        numeric = pd.to_numeric(s, errors="coerce")
        if numeric.notna().sum() == len(s.dropna()):
            fill_val = float(numeric.median()) if numeric.notna().any() else 0.0
            out[col] = numeric.fillna(fill_val)
            continue

        s_str = s.astype(str).str.strip().replace({"": np.nan, "nan": np.nan, "None": np.nan})
        if s_str.dropna().isin(["True", "False", "0", "1"]).all():
            mapped = s_str.map({"False": 0.0, "0": 0.0, "True": 1.0, "1": 1.0})
            fill_val = float(mapped.mode(dropna=True).iloc[0]) if mapped.notna().any() else 0.0
            out[col] = mapped.fillna(fill_val)
            continue

        filled = s_str.fillna(s_str.mode(dropna=True).iloc[0] if not s_str.mode(dropna=True).empty else "UNKNOWN")
        out[col] = pd.Categorical(filled).codes.astype(float)
    return out


def score_high_density_region(df_stock: pd.DataFrame) -> pd.DataFrame:
    out = df_stock.copy()
    out["Metric_Score"] = (
        out["s_calmar"] * WEIGHTS["w_calmar"]
        + out["s_r2"] * WEIGHTS["w_r2"]
        + out["s_annret"] * WEIGHTS["w_annret"]
        + out["s_sharpe"] * WEIGHTS["w_sharpe"]
        + out["s_hit"] * WEIGHTS["w_hit"]
    )

    out["is_metric_champion"] = False
    out.loc[out["Metric_Score"].idxmax(), "is_metric_champion"] = True

    high_n = min(
        len(out),
        max(HIGH_SCORE_MIN_COUNT, int(np.ceil(len(out) * HIGH_SCORE_RATIO))),
    )
    high_idx = out.nlargest(high_n, "Metric_Score").index
    out["is_high_score_candidate"] = False
    out.loc[high_idx, "is_high_score_candidate"] = True

    out["dense_knn_dist"] = np.nan
    out["dense_center_dist"] = np.nan
    out["s_dense_knn"] = 0.0
    out["s_dense_center"] = 0.0
    out["dense_region_score"] = 0.0
    out["is_dense_core"] = False

    high_df = out.loc[high_idx].copy()
    if len(high_df) == 1:
        idx = high_df.index[0]
        out.loc[idx, ["s_dense_knn", "s_dense_center", "dense_region_score"]] = 100.0
        out.loc[idx, "is_dense_core"] = True
    else:
        mat = prepare_param_matrix(high_df, PARAM_COLS)
        center = mat.mean()
        scale = mat.std(ddof=0).replace(0, 1.0)
        z = ((mat - center) / scale).to_numpy(dtype=float)

        center_dist = np.linalg.norm(z, axis=1)
        pairwise = np.sqrt(((z[:, None, :] - z[None, :, :]) ** 2).sum(axis=2))
        np.fill_diagonal(pairwise, np.inf)
        k = min(DENSE_KNN_NEIGHBORS, len(high_df) - 1)
        knn_dist = np.sort(pairwise, axis=1)[:, :k].mean(axis=1)

        knn_series = pd.Series(knn_dist, index=high_df.index)
        center_series = pd.Series(center_dist, index=high_df.index)
        s_knn = normalize(knn_series, ascending=False)
        s_center = normalize(center_series, ascending=False)
        dense_score = s_knn * DENSE_KNN_WEIGHT + s_center * DENSE_CENTER_WEIGHT

        out.loc[high_df.index, "dense_knn_dist"] = knn_series
        out.loc[high_df.index, "dense_center_dist"] = center_series
        out.loc[high_df.index, "s_dense_knn"] = s_knn
        out.loc[high_df.index, "s_dense_center"] = s_center
        out.loc[high_df.index, "dense_region_score"] = dense_score
        out.loc[dense_score.idxmax(), "is_dense_core"] = True

    out["Final_Score"] = out["Metric_Score"] + out["dense_region_score"] * WEIGHTS["w_param"]
    out["selection_hint"] = "普通候选"
    out.loc[out["is_high_score_candidate"], "selection_hint"] = "高分候选"
    out.loc[out["is_dense_core"], "selection_hint"] = "高分密集核心"
    out.loc[out["is_metric_champion"], "selection_hint"] = "指标冠军"
    out.loc[
        out["is_metric_champion"] & out["is_dense_core"],
        "selection_hint",
    ] = "指标冠军且位于密集核心"
    return out


def recalculate_best_params(script_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    round_dirs = discover_round_folders(script_dir)
    if not round_dirs:
        raise RuntimeError("当前目录下未找到任何 round 数字文件夹")

    round_map: Dict[str, pd.DataFrame] = {}
    for round_dir in round_dirs:
        df = load_round_review(round_dir)
        if df.empty:
            raise RuntimeError(f"{round_dir.name} 的 REVIEW 文件为空")
        round_map[round_dir.name] = df

    validate_round_stock_sets(round_map)

    all_rows = []
    combined = pd.concat(round_map.values(), ignore_index=True)
    for stock, df_stock in combined.groupby("symbol", sort=True):
        df_stock = df_stock.copy().reset_index(drop=True)
        for col in METRIC_COLS.values():
            if col not in df_stock.columns:
                df_stock[col] = np.nan

        df_stock["s_calmar"] = normalize(df_stock[METRIC_COLS["calmar"]], ascending=True)
        df_stock["s_r2"] = normalize(df_stock[METRIC_COLS["r2"]], ascending=True)
        df_stock["s_annret"] = normalize(df_stock[METRIC_COLS["ann_ret"]], ascending=True)
        df_stock["s_sharpe"] = normalize(df_stock[METRIC_COLS["sharpe"]], ascending=True)
        df_stock["s_hit"] = normalize(df_stock[METRIC_COLS["hit_rate"]], ascending=True)

        if METRIC_COLS["n_trades"] in df_stock.columns:
            trade_penalty = pd.to_numeric(df_stock[METRIC_COLS["n_trades"]], errors="coerce").fillna(0)
            df_stock["trade_penalty"] = np.where(trade_penalty < 3, -20.0, 0.0)
        else:
            df_stock["trade_penalty"] = 0.0

        df_stock = score_high_density_region(df_stock)
        df_stock["Final_Score"] = df_stock["Final_Score"] + df_stock["trade_penalty"]
        df_stock["Stock"] = stock
        all_rows.extend(df_stock.to_dict("records"))

    df_all = pd.DataFrame(all_rows)
    if df_all.empty:
        raise RuntimeError("未生成任何评分记录")

    df_best = (
        df_all.sort_values(
            ["Stock", "Final_Score", "Metric_Score", METRIC_COLS["calmar"], METRIC_COLS["ann_ret"]],
            ascending=[True, False, False, False, False],
        )
        .groupby("Stock", as_index=False)
        .first()
    )
    return df_all, df_best


def build_output_json(df_best: pd.DataFrame) -> List[dict]:
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for _, row in df_best.iterrows():
        params = {col: row.get(col) for col in PARAM_COLS if col in row.index}
        metrics = {
            "ann_ret": row.get(METRIC_COLS["ann_ret"]),
            "sharpe": row.get(METRIC_COLS["sharpe"]),
            "mdd": row.get(METRIC_COLS["mdd"]),
            "calmar": row.get(METRIC_COLS["calmar"]),
            "r_squared": row.get(METRIC_COLS["r2"]),
            "hit_rate": row.get(METRIC_COLS["hit_rate"]),
            "n_trades": row.get(METRIC_COLS["n_trades"]),
            "round": row.get("Round"),
            "metric_score": row.get("Metric_Score"),
            "dense_region_score": row.get("dense_region_score"),
            "final_score": row.get("Final_Score"),
            "selection_hint": row.get("selection_hint"),
        }
        rows.append(
            {
                "symbol": row.get("Stock"),
                "created_at": created_at,
                "data_end_date": (
                    pd.to_datetime(row.get("data_end_date"), errors="coerce").strftime("%Y-%m-%d")
                    if pd.notna(pd.to_datetime(row.get("data_end_date"), errors="coerce"))
                    else None
                ),
                "source_round": row.get("Round"),
                "next_month_params": json.loads(json.dumps(params, default=str)),
                "backtest_metrics": json.loads(json.dumps(metrics, default=str)),
            }
        )
    return rows


def backup_if_exists(path: Path, backup_dir: Path) -> Path | None:
    if not path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"{path.stem}_{ts}{path.suffix}"
    if backup_path.exists():
        backup_path.unlink()
    path.replace(backup_path)
    return backup_path


def normalize_date_text(v) -> str:
    if v is None:
        return ""
    try:
        ts = pd.to_datetime(v, errors="coerce")
        if pd.isna(ts):
            return str(v).strip()
        return ts.strftime("%Y-%m-%d")
    except Exception:
        return str(v).strip()


def load_json_safe(path: Path) -> List[dict]:
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return []
        data = json.loads(content)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def warn_short_update_gap_json(final_list: List[dict], min_days: int = MIN_UPDATE_GAP_DAYS) -> None:
    bucket: Dict[str, List[pd.Timestamp]] = {}
    for item in final_list:
        symbol = str(item.get("symbol", "")).strip()
        d = normalize_date_text(item.get("data_end_date"))
        if not symbol or not d:
            continue
        ts = pd.to_datetime(d, errors="coerce")
        if pd.isna(ts):
            continue
        bucket.setdefault(symbol, []).append(ts)

    issues = []
    for symbol, arr in bucket.items():
        arr = sorted(set(arr))
        for i in range(1, len(arr)):
            gap = (arr[i] - arr[i - 1]).days
            if gap < min_days:
                issues.append((symbol, arr[i - 1], arr[i], gap))

    if issues:
        print(f"提示: 检测到 {len(issues)} 条参数更新时间间隔 < {min_days} 天（允许写入，仅提示）")
        for symbol, d0, d1, gap in issues[:20]:
            print(f"  - {symbol}: {d0.date()} -> {d1.date()}，间隔 {gap} 天")


def warn_short_update_gap_df(df: pd.DataFrame, min_days: int = MIN_UPDATE_GAP_DAYS) -> None:
    if df is None or df.empty:
        return
    if "symbol" not in df.columns or "data_end_date" not in df.columns:
        return

    tmp = df[["symbol", "data_end_date"]].copy()
    tmp["symbol"] = tmp["symbol"].astype(str).str.strip()
    tmp["data_end_date"] = pd.to_datetime(tmp["data_end_date"], errors="coerce")
    tmp = tmp.dropna(subset=["symbol", "data_end_date"])
    if tmp.empty:
        return

    tmp = tmp.sort_values(["symbol", "data_end_date"])
    tmp["prev_date"] = tmp.groupby("symbol")["data_end_date"].shift(1)
    tmp["gap_days"] = (tmp["data_end_date"] - tmp["prev_date"]).dt.days
    issues = tmp[tmp["gap_days"].notna() & (tmp["gap_days"] < int(min_days))]
    if not issues.empty:
        print(f"提示: 检测到 {len(issues)} 条 ACCU 参数更新时间间隔 < {min_days} 天（允许写入，仅提示）")
        for _, row in issues.head(20).iterrows():
            print(
                f"  - {row['symbol']}: {row['prev_date'].date()} -> "
                f"{row['data_end_date'].date()}，间隔 {int(row['gap_days'])} 天"
            )


def accumulate_to_parent(script_dir: Path, payload: List[dict], df_review: pd.DataFrame) -> tuple[Path, Path]:
    target_dir = script_dir.parent
    accu_json_path = target_dir / ACCU_JSON
    accu_review_path = target_dir / ACCU_REVIEW_XLSX

    existing = load_json_safe(accu_json_path)
    accu_map: Dict[tuple[str, str], dict] = {}
    for item in existing:
        symbol = str(item.get("symbol", "")).strip()
        d = normalize_date_text(item.get("data_end_date"))
        if not symbol or not d:
            continue
        item["symbol"] = symbol
        item["data_end_date"] = d
        accu_map[(symbol, d)] = item

    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for item in payload:
        symbol = str(item.get("symbol", "")).strip()
        d = normalize_date_text(item.get("data_end_date"))
        if not symbol or not d:
            continue
        new_item = json.loads(json.dumps(item, default=str))
        new_item["symbol"] = symbol
        new_item["data_end_date"] = d
        new_item["accumulated_at"] = now_ts
        accu_map[(symbol, d)] = new_item

    final_list = list(accu_map.values())
    final_list.sort(key=lambda x: (x.get("symbol", ""), x.get("data_end_date", "")))
    warn_short_update_gap_json(final_list, min_days=MIN_UPDATE_GAP_DAYS)
    with open(accu_json_path, "w", encoding="utf-8") as f:
        json.dump(final_list, f, ensure_ascii=False, indent=2)

    review_new = df_review.copy()
    review_new["accumulated_at"] = now_ts
    if "data_end_date" in review_new.columns:
        review_new["data_end_date"] = pd.to_datetime(review_new["data_end_date"], errors="coerce").dt.strftime("%Y-%m-%d")

    if accu_review_path.exists():
        review_old = pd.read_excel(accu_review_path)
        if "data_end_date" in review_old.columns:
            review_old["data_end_date"] = pd.to_datetime(review_old["data_end_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        review_all = pd.concat([review_old, review_new], ignore_index=True)
    else:
        review_all = review_new

    if "symbol" in review_all.columns and "data_end_date" in review_all.columns:
        review_all = review_all.drop_duplicates(subset=["symbol", "data_end_date"], keep="last")
        review_all = review_all.sort_values(["symbol", "data_end_date"])
        warn_short_update_gap_df(review_all, min_days=MIN_UPDATE_GAP_DAYS)

    review_all.to_excel(accu_review_path, index=False, engine="openpyxl")
    return accu_json_path, accu_review_path


def main():
    script_dir = Path(__file__).resolve().parent
    print(f"脚本运行目录: {script_dir}")
    print("开始汇总 left 多轮寻优结果...")

    df_all, df_best = recalculate_best_params(script_dir)

    detail_path = script_dir / DETAIL_REPORT_FILE
    best_path = script_dir / BEST_SCORE_FILE
    json_path = script_dir / OUTPUT_JSON
    review_path = script_dir / OUTPUT_REVIEW_XLSX
    formal_json_path = script_dir / FORMAL_JSON
    formal_review_path = script_dir / FORMAL_REVIEW_XLSX
    backup_dir = script_dir / BACKUP_DIRNAME

    df_all = df_all.sort_values(["Stock", "Final_Score"], ascending=[True, False]).reset_index(drop=True)
    df_best = df_best.sort_values(["Stock"]).reset_index(drop=True)

    df_all.to_csv(detail_path, index=False, encoding="utf-8-sig")
    df_best.to_csv(best_path, index=False, encoding="utf-8-sig")

    payload = build_output_json(df_best)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    df_review = pd.json_normalize(payload)
    df_review.columns = [
        c.replace("next_month_params.", "").replace("backtest_metrics.", "M_")
        for c in df_review.columns
    ]
    df_review.to_excel(review_path, index=False, engine="openpyxl")

    backup_json = backup_if_exists(formal_json_path, backup_dir)
    backup_review = backup_if_exists(formal_review_path, backup_dir)

    with open(formal_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    df_review.to_excel(formal_review_path, index=False, engine="openpyxl")
    accu_json_path, accu_review_path = accumulate_to_parent(script_dir, payload, df_review)

    print(f"1. 详细报告已生成: {detail_path.name}")
    print(f"2. 综合评分表已生成: {best_path.name}")
    print(f"3. 多轮版参数 JSON 已生成: {json_path.name}")
    print(f"4. 多轮版参数 REVIEW 已生成: {review_path.name}")
    print(f"5. 正式参数 JSON 已发布: {formal_json_path.name}")
    print(f"6. 正式参数 REVIEW 已发布: {formal_review_path.name}")
    print(f"7. 上级 ACCU JSON 已更新: {accu_json_path.name}")
    print(f"8. 上级 ACCU REVIEW 已更新: {accu_review_path.name}")
    if backup_json or backup_review:
        print(f"9. 旧正式文件已备份到: {backup_dir.name}")
    print(f"完成，共选出 {len(df_best)} 只股票的多轮稳健参数。")


if __name__ == "__main__":
    main()
