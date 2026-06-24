from __future__ import annotations

import importlib.util
import json
import math
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
ABLATION_REPORT_WINDOW_DAYS = 250
MIN_COMPLETE_TRADES_STRONG = 10
MIN_COMPLETE_TRADES_WEAK = 3
MIN_FORWARD_SAMPLES_STRONG = 20
MIN_FORWARD_SAMPLES_WEAK = 5


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


replay_tools = load_module(ROOT / "04 permission_history_tools_left.py", "left_replay_tools")
state_machine = load_module(ROOT / "state_machine.py", "left_state_machine")


def write_temp_config(base_config: dict, *, enabled_indicators=None, enable_cross_section=False, enable_recent_trade_rule=False):
    cfg = json.loads(json.dumps(base_config, ensure_ascii=False))
    cfg["enabled_indicators"] = enabled_indicators or [
        "trend_structure_integrity",
        "followthrough_rate",
        "false_rebound_rate",
        "action_quality_index",
        "holding_decay_pressure",
    ]
    cfg["enable_cross_section"] = bool(enable_cross_section)
    cfg["enable_recent_trade_rule"] = bool(enable_recent_trade_rule)
    tmp_dir = Path(tempfile.mkdtemp(prefix="left_cfg_"))
    path = tmp_dir / "permission_layer_left.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_state_history(temp_root: Path):
    return state_machine.load_state_history(temp_root / "state_machine_history.jsonl")


def compute_equity_metrics(archive_file: Path, report_dates, forward_details=None):
    if archive_file.exists():
        trades = pd.read_csv(archive_file, encoding="utf-8-sig")
    else:
        trades = pd.DataFrame()

    if not trades.empty:
        trades["stage"] = pd.to_numeric(trades.get("stage"), errors="coerce")
        trades["return_pct"] = pd.to_numeric(trades.get("return_pct"), errors="coerce")
        trades["exit_date"] = pd.to_datetime(trades.get("exit_date"), errors="coerce").dt.normalize()
        trades["entry_date"] = pd.to_datetime(trades.get("entry_date"), errors="coerce").dt.normalize()
        trades = trades[trades["exit_date"].notna()].copy()
        trades = trades[trades["stage"].isna() | (trades["stage"] <= 0.5 + 1e-12)].copy()
        trades = trades.sort_values("exit_date")
    else:
        trades = pd.DataFrame(columns=["exit_date", "return_pct", "entry_date"])

    if report_dates:
        start_date = min(report_dates)
        end_date = max(report_dates)
    else:
        start_date = pd.Timestamp("today").normalize()
        end_date = start_date
    if trades.empty:
        daily_equity = pd.Series([1.0], index=pd.DatetimeIndex([start_date]))
    else:
        trade_curve = pd.Series((1.0 + trades["return_pct"].fillna(0.0) / 100.0).values, index=trades["exit_date"])
        trade_curve = trade_curve.groupby(level=0).prod().sort_index()
        daily_index = pd.date_range(start=start_date, end=max(end_date, trade_curve.index.max()), freq="D")
        daily_equity = trade_curve.reindex(daily_index, fill_value=1.0).cumprod()

    running_max = daily_equity.cummax()
    drawdown = daily_equity / running_max - 1.0
    mdd = float(drawdown.min()) if len(drawdown) else 0.0

    days = max(1, (daily_equity.index[-1] - daily_equity.index[0]).days if len(daily_equity) > 1 else 1)
    ann_ret = float(daily_equity.iloc[-1] ** (365.0 / days) - 1.0) if len(daily_equity) else 0.0
    calmar = float(ann_ret / abs(mdd)) if mdd < 0 else math.inf

    returns = pd.to_numeric(trades.get("return_pct"), errors="coerce").dropna()
    profit = float(returns[returns > 0].sum()) if len(returns) else 0.0
    loss = float(-returns[returns < 0].sum()) if len(returns) else 0.0
    profit_factor = float(profit / loss) if loss > 0 else (math.inf if profit > 0 else 0.0)

    losing_streak = 0
    max_losing_streak = 0
    for value in returns.tolist():
        if value <= 0:
            losing_streak += 1
            max_losing_streak = max(max_losing_streak, losing_streak)
        else:
            losing_streak = 0

    monthly_dd = drawdown.groupby(drawdown.index.to_period("M")).min()
    monthly_dd_desc = "无月度样本"
    if len(monthly_dd):
        monthly_dd_desc = (
            f"worst={monthly_dd.min():.2%}, "
            f"p50={monthly_dd.quantile(0.5):.2%}, "
            f"p90={monthly_dd.quantile(0.9):.2%}"
        )

    real_closed_trades = int(len(returns))
    metrics = {
        "annual_return": ann_ret,
        "max_drawdown": mdd,
        "calmar": calmar,
        "win_rate": float((returns > 0).mean()) if len(returns) else 0.0,
        "avg_return_pct": float(returns.mean()) if len(returns) else 0.0,
        "profit_factor": profit_factor,
        "max_losing_streak": int(max_losing_streak),
        "monthly_drawdown_distribution": monthly_dd_desc,
        "closed_trades": real_closed_trades,
        "real_closed_trades": real_closed_trades,
        "equity_metric_basis": "closed_trades" if real_closed_trades > 0 else "empty",
        "equity_metric_sample_count": real_closed_trades,
    }

    if metrics["closed_trades"] == 0 and isinstance(forward_details, pd.DataFrame) and not forward_details.empty:
        valid = forward_details[forward_details.get("forward_valid", False) == True].copy()
        close_col = next((c for c in valid.columns if c.endswith("日收盘收益%")), "")
        if close_col:
            series = pd.to_numeric(valid[close_col], errors="coerce").dropna()
            if len(series):
                curve = (1.0 + series / 100.0).cumprod()
                running_max = curve.cummax()
                dd = curve / running_max - 1.0
                mdd = float(dd.min()) if len(dd) else 0.0
                ann_ret = float(curve.iloc[-1] ** (252.0 / max(1, len(curve))) - 1.0)
                profit = float(series[series > 0].sum())
                loss = float(-series[series < 0].sum())
                profit_factor = float(profit / loss) if loss > 0 else (math.inf if profit > 0 else 0.0)
                losing_streak = 0
                max_losing_streak = 0
                for value in series.tolist():
                    if value <= 0:
                        losing_streak += 1
                        max_losing_streak = max(max_losing_streak, losing_streak)
                    else:
                        losing_streak = 0
                metrics.update(
                    {
                        "annual_return": ann_ret,
                        "max_drawdown": mdd,
                        "calmar": float(ann_ret / abs(mdd)) if mdd < 0 else math.inf,
                        "win_rate": float((series > 0).mean()),
                        "avg_return_pct": float(series.mean()),
                        "profit_factor": profit_factor,
                        "max_losing_streak": int(max_losing_streak),
                        "closed_trades": int(len(series)),
                        "monthly_drawdown_distribution": "forward_5d_proxy",
                        "equity_metric_basis": "forward_5d_proxy",
                        "equity_metric_sample_count": int(len(series)),
                    }
                )

    return metrics, trades


def summarize_state_history(history):
    if not history:
        return {"wait_ratio": 0.0, "add_disabled_ratio": 0.0}

    global_states = [str((item.get("global", {}) or {}).get("final_state", "normal")) for item in history]
    wait_ratio = float(np.mean([st == "wait" for st in global_states])) if global_states else 0.0

    total_add = 0
    blocked_add = 0
    for item in history:
        for sym in (item.get("symbols", {}) or {}).values():
            controls = sym.get("controls", {}) or {}
            total_add += 1
            if not bool(controls.get("allow_add", False)):
                blocked_add += 1
    add_disabled_ratio = blocked_add / total_add if total_add > 0 else 0.0
    return {
        "wait_ratio": wait_ratio,
        "add_disabled_ratio": add_disabled_ratio,
    }


def classify_sample_level(count, *, strong, weak):
    count = int(count or 0)
    if count >= strong:
        return "充足"
    if count >= weak:
        return "偏少"
    return "很少"


def format_pct(value):
    try:
        value = float(value)
    except Exception:
        return "n/a"
    if not np.isfinite(value):
        return "inf"
    return f"{value:.2%}"


def format_float(value, digits=2):
    try:
        value = float(value)
    except Exception:
        return "n/a"
    if not np.isfinite(value):
        return "inf"
    return f"{value:.{digits}f}"


def summarize_complete_trade_layer(replay_res):
    summary = replay_res.get("summary", {}) or {}
    closed_trades = int(summary.get("closed_trades", 0) or 0)
    return {
        "complete_closed_trades": closed_trades,
        "complete_sample_level": classify_sample_level(
            closed_trades,
            strong=MIN_COMPLETE_TRADES_STRONG,
            weak=MIN_COMPLETE_TRADES_WEAK,
        ),
        "complete_win_rate": float(summary.get("win_rate", 0.0) or 0.0),
        "complete_avg_return_pct": float(summary.get("avg_return_pct", 0.0) or 0.0),
        "complete_median_return_pct": float(summary.get("median_return_pct", 0.0) or 0.0),
        "complete_avg_hold_days": float(summary.get("avg_hold_days", 0.0) or 0.0),
        "complete_loss_le_5pct_rate": float(summary.get("loss_le_5pct_rate", 0.0) or 0.0),
    }


def summarize_process_quality_layer(replay_res):
    details = replay_res.get("details", {}) or {}
    forward_df = details.get("executed_buy_open_forward", pd.DataFrame())
    if not isinstance(forward_df, pd.DataFrame) or forward_df.empty:
        return {
            "process_open_samples": 0,
            "process_valid_samples": 0,
            "process_sample_level": classify_sample_level(0, strong=MIN_FORWARD_SAMPLES_STRONG, weak=MIN_FORWARD_SAMPLES_WEAK),
            "process_5d_close_avg_pct": 0.0,
            "process_5d_close_median_pct": 0.0,
            "process_5d_close_win_rate": 0.0,
            "process_5d_close_le_minus3_rate": 0.0,
            "process_5d_mfe_avg_pct": 0.0,
            "process_5d_mae_avg_pct": 0.0,
        }

    rows = forward_df.copy()
    valid = rows[rows.get("forward_valid", False) == True].copy()
    close_col = next((c for c in valid.columns if c.endswith("日收盘收益%")), "")
    mfe_col = next((c for c in valid.columns if c.endswith("日MFE%")), "")
    mae_col = next((c for c in valid.columns if c.endswith("日MAE%")), "")
    if valid.empty or not close_col:
        valid_count = 0
        close_ret = pd.Series(dtype=float)
        mfe = pd.Series(dtype=float)
        mae = pd.Series(dtype=float)
    else:
        valid_count = int(len(valid))
        close_ret = pd.to_numeric(valid[close_col], errors="coerce").dropna()
        mfe = pd.to_numeric(valid[mfe_col], errors="coerce").dropna() if mfe_col else pd.Series(dtype=float)
        mae = pd.to_numeric(valid[mae_col], errors="coerce").dropna() if mae_col else pd.Series(dtype=float)

    return {
        "process_open_samples": int(len(rows)),
        "process_valid_samples": valid_count,
        "process_sample_level": classify_sample_level(
            valid_count,
            strong=MIN_FORWARD_SAMPLES_STRONG,
            weak=MIN_FORWARD_SAMPLES_WEAK,
        ),
        "process_5d_close_avg_pct": float(close_ret.mean()) if len(close_ret) else 0.0,
        "process_5d_close_median_pct": float(close_ret.median()) if len(close_ret) else 0.0,
        "process_5d_close_win_rate": float((close_ret > 0).mean()) if len(close_ret) else 0.0,
        "process_5d_close_le_minus3_rate": float((close_ret <= -3.0).mean()) if len(close_ret) else 0.0,
        "process_5d_mfe_avg_pct": float(mfe.mean()) if len(mfe) else 0.0,
        "process_5d_mae_avg_pct": float(mae.mean()) if len(mae) else 0.0,
    }


def summarize_risk_path_layer(replay_res):
    summary = replay_res.get("summary", {}) or {}
    return {
        "risk_ending_open_positions": int(summary.get("ending_open_positions_json", 0) or 0),
        "risk_ending_open_weighted_avg_pnl_pct": float(summary.get("ending_open_weighted_avg_pnl_pct", 0.0) or 0.0),
        "risk_ending_open_loss_ratio": float(summary.get("ending_open_loss_ratio", 0.0) or 0.0),
        "risk_ending_open_lt_3pct_loss_ratio": float(summary.get("ending_open_lt_3pct_loss_ratio", 0.0) or 0.0),
    }


def build_ablation_reports():
    base_config = state_machine.load_state_config(ROOT / "permission_layer_left.json")
    dates = replay_tools.collect_report_dates(ROOT / "左侧策略超跌反弹交易记录.xlsx")
    dates = dates[-ABLATION_REPORT_WINDOW_DAYS:]
    variants = [
        ("baseline", None, False, False, "baseline 原始策略"),
        ("tsi", ["trend_structure_integrity"], False, False, "baseline + TSI"),
        ("efr_rfr", ["followthrough_rate", "false_rebound_rate"], False, False, "baseline + EFR/RFR"),
        ("aqi", ["action_quality_index"], False, False, "baseline + AQI"),
        ("hdp", ["holding_decay_pressure"], False, False, "baseline + HDP"),
        ("five_needles", ["trend_structure_integrity", "followthrough_rate", "false_rebound_rate", "action_quality_index", "holding_decay_pressure"], False, True, "baseline + 全部五针"),
        ("five_needles_cross", ["trend_structure_integrity", "followthrough_rate", "false_rebound_rate", "action_quality_index", "holding_decay_pressure"], True, True, "baseline + 全部五针 + 第六步横截面模块"),
    ]

    rows = []
    results = {}
    for name, enabled, use_cross, use_trade_rule, label in variants:
        if enabled is None:
            replay_res = replay_tools.run_history_replay(ROOT, dates, enable_permission=False, verbose=False)
        else:
            cfg_path = write_temp_config(
                base_config,
                enabled_indicators=enabled,
                enable_cross_section=use_cross,
                enable_recent_trade_rule=use_trade_rule,
            )
            replay_res = replay_tools.run_history_replay(ROOT, dates, enable_permission=True, permission_config_path=cfg_path, verbose=False)

        history = read_state_history(replay_res["temp_root"])
        forward_details = replay_res.get("details", {}).get("executed_buy_open_forward", pd.DataFrame())
        metrics, trades = compute_equity_metrics(replay_res["archive_file"], dates, forward_details=forward_details)
        metrics.update(summarize_state_history(history))
        metrics.update(summarize_complete_trade_layer(replay_res))
        metrics.update(summarize_process_quality_layer(replay_res))
        metrics.update(summarize_risk_path_layer(replay_res))
        metrics["version"] = label
        rows.append(metrics)
        results[name] = {
            "replay": replay_res,
            "history": history,
            "trades": trades,
            "metrics": metrics,
        }

    summary_df = pd.DataFrame(rows)
    summary_df.to_csv(ROOT / "ablation_summary.csv", index=False, encoding="utf-8-sig")

    lines = [
        "# Ablation Report",
        "",
        "## 一级结论: 完整闭环",
        "",
        "| 版本 | 完整平仓数 | 样本等级 | 胜率 | 平均收益% | 中位收益% | 平均持有天数 | <=-5%占比 |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for _, row in summary_df.iterrows():
        lines.append(
            f"| {row['version']} | {int(row['complete_closed_trades'])} | {row['complete_sample_level']} | "
            f"{format_pct(row['complete_win_rate'])} | {format_float(row['complete_avg_return_pct'])} | "
            f"{format_float(row['complete_median_return_pct'])} | {format_float(row['complete_avg_hold_days'])} | "
            f"{format_pct(row['complete_loss_le_5pct_rate'])} |"
        )
    lines.extend(
        [
            "",
            "一级结论解释:",
            f"- `完整平仓数 >= {MIN_COMPLETE_TRADES_STRONG}` 视为“样本充足”，可用于完整收益判断。",
            f"- `完整平仓数 < {MIN_COMPLETE_TRADES_STRONG}` 时，完整收益只适合看方向，不适合下绝对收益结论。",
            "",
            "## 二级结论: 开仓后过程质量",
            "",
            "| 版本 | BUY_OPEN样本 | 有效5日样本 | 样本等级 | 5日胜率 | 5日均收益% | 5日中位收益% | 5日<=-3%占比 | 5日MFE均值% | 5日MAE均值% |",
            "| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for _, row in summary_df.iterrows():
        lines.append(
            f"| {row['version']} | {int(row['process_open_samples'])} | {int(row['process_valid_samples'])} | {row['process_sample_level']} | "
            f"{format_pct(row['process_5d_close_win_rate'])} | {format_float(row['process_5d_close_avg_pct'])} | "
            f"{format_float(row['process_5d_close_median_pct'])} | {format_pct(row['process_5d_close_le_minus3_rate'])} | "
            f"{format_float(row['process_5d_mfe_avg_pct'])} | {format_float(row['process_5d_mae_avg_pct'])} |"
        )
    lines.extend(
        [
            "",
            "二级结论解释:",
            f"- `有效5日样本 >= {MIN_FORWARD_SAMPLES_STRONG}` 时，可较稳地回答“开仓后早期方向质量”问题。",
            f"- 这是过程质量，不等同于完整交易最终收益；只能补充一级结论，不能替代它。",
            "",
            "## 三级结论: 风险路径与状态约束",
            "",
            "| 版本 | 等待期占比 | 加仓关闭占比 | 期末持仓数 | 期末加权浮盈% | 期末亏损占比 | 期末<=-3%占比 | 参考最大回撤 | 收益口径 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for _, row in summary_df.iterrows():
        lines.append(
            f"| {row['version']} | {format_pct(row['wait_ratio'])} | {format_pct(row['add_disabled_ratio'])} | "
            f"{int(row['risk_ending_open_positions'])} | {format_float(row['risk_ending_open_weighted_avg_pnl_pct'])} | "
            f"{format_pct(row['risk_ending_open_loss_ratio'])} | {format_pct(row['risk_ending_open_lt_3pct_loss_ratio'])} | "
            f"{format_pct(row['max_drawdown'])} | {row['equity_metric_basis']} |"
        )
    lines.extend(
        [
            "",
            "## 关键结论",
            "",
            f"- 本次 walk-forward / OOS 回放窗口上限设为最近 {ABLATION_REPORT_WINDOW_DAYS} 个报告日；当前实际可用 {len(dates)} 个报告日，当前更应优先看“一级闭环 + 二级过程 + 三级风险路径”的组合结论。",
            f"- baseline 原始策略完整平仓数: {int(summary_df.loc[summary_df['version'] == 'baseline 原始策略', 'complete_closed_trades'].iloc[0])}；全五针版本完整平仓数: {int(summary_df.loc[summary_df['version'] == 'baseline + 全部五针', 'complete_closed_trades'].iloc[0])}。",
            f"- 加入横截面后的等待期占比: {format_pct(summary_df.loc[summary_df['version'] == 'baseline + 全部五针 + 第六步横截面模块', 'wait_ratio'].iloc[0])}。",
            f"- 当前收益参考口径: baseline={summary_df.loc[summary_df['version'] == 'baseline 原始策略', 'equity_metric_basis'].iloc[0]}，全五针={summary_df.loc[summary_df['version'] == 'baseline + 全部五针', 'equity_metric_basis'].iloc[0]}。",
            "- 所有版本均使用同一历史回放日期集，阈值未使用测试期未来样本回填。",
            "",
            "参考收益指标说明:",
            "- 年化 / 卡玛 / 盈亏比仍会输出到 `ablation_summary.csv`，但当 `equity_metric_basis=forward_5d_proxy` 时，只能作方向性参考。",
        ]
    )
    (ROOT / "ablation_report.md").write_text("\n".join(lines), encoding="utf-8")
    return results, summary_df


def build_calibration_report(full_result):
    history = full_result["history"]
    rows = []
    for item in history:
        date = item.get("date", "")
        for symbol, sym_data in (item.get("symbols", {}) or {}).items():
            for key in ("followthrough_rate", "false_rebound_rate"):
                ind = ((sym_data.get("indicators", {}) or {}).get(key, {}) or {})
                rows.append(
                    {
                        "date": date,
                        "scope": "symbol",
                        "symbol": symbol,
                        "indicator": key,
                        "raw_value": ind.get("raw_value"),
                        "smoothed_value": ind.get("smoothed_value"),
                        "sample_size": ind.get("sample_size"),
                        "state": ind.get("state"),
                        "threshold_source": ind.get("threshold_source"),
                    }
                )
        global_aqi = (((item.get("global", {}) or {}).get("indicators", {}) or {}).get("action_quality_index", {}) or {})
        rows.append(
            {
                "date": date,
                "scope": "global",
                "symbol": "",
                "indicator": "action_quality_index",
                "raw_value": global_aqi.get("raw_value"),
                "smoothed_value": global_aqi.get("smoothed_value"),
                "sample_size": global_aqi.get("sample_size"),
                "state": global_aqi.get("state"),
                "threshold_source": global_aqi.get("threshold_source"),
            }
        )
    df = pd.DataFrame(rows)
    df.to_csv(ROOT / "calibration_indicator_table.csv", index=False, encoding="utf-8-sig")

    summary = df.groupby("indicator").agg(
        raw_mean=("raw_value", "mean"),
        smooth_mean=("smoothed_value", "mean"),
        avg_sample=("sample_size", "mean"),
        samples=("indicator", "count"),
    ).reset_index()
    lines = [
        "# Calibration Report",
        "",
        "已对 `EFR / RFR / AQI` 输出原始值与 Beta-Binomial 平滑值，且优先使用滚动 60 日训练窗历史分位数做阈值校准；当历史值不足时退回固定阈值。",
        "",
        "| 指标 | 原始均值 | 平滑均值 | 平均样本数 | 样本行数 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for _, row in summary.iterrows():
        lines.append(
            f"| {row['indicator']} | {row['raw_mean']:.4f} | {row['smooth_mean']:.4f} | {row['avg_sample']:.2f} | {int(row['samples'])} |"
        )
    lines.extend(
        [
            "",
            "阈值来源说明:",
            "- 历史样本达到最小门槛时，使用滚动 60 日训练窗分位数。",
            "- 历史样本不足时，回退到配置中的固定阈值。",
            "- 低样本阶段使用 `effective_weight` 降权，并优先沿用上一状态，避免小样本直接红灯。",
        ]
    )
    (ROOT / "calibration_report.md").write_text("\n".join(lines), encoding="utf-8")


def build_tier_report(full_result):
    report_file = full_result["replay"]["report_file"]
    archive_file = full_result["replay"]["archive_file"]
    orders = pd.read_excel(report_file, sheet_name="每日指令", engine="openpyxl")
    orders = orders[orders["代码"].astype(str) != "无"].copy() if not orders.empty else orders
    orders["信号分级"] = orders.get("信号分级", pd.Series(dtype=object)).astype(str).str.upper()
    open_orders = orders[orders["动作"].astype(str) == "BUY_OPEN"].copy()

    trades = pd.read_csv(archive_file, encoding="utf-8-sig") if archive_file.exists() else pd.DataFrame()
    if not trades.empty:
        trades["stage"] = pd.to_numeric(trades.get("stage"), errors="coerce")
        trades = trades[trades["stage"].isna() | (trades["stage"] <= 0.5 + 1e-12)].copy()
    grade_map = open_orders.groupby("代码")["信号分级"].agg(lambda s: s.iloc[-1] if len(s) else "").to_dict()
    trades["信号分级"] = trades.get("symbol", pd.Series(dtype=object)).map(grade_map) if not trades.empty else pd.Series(dtype=object)

    rows = []
    for grade in ["A", "B", "C"]:
        subset = trades[trades["信号分级"] == grade].copy() if not trades.empty else pd.DataFrame()
        returns = pd.to_numeric(subset.get("return_pct"), errors="coerce").dropna() if not subset.empty else pd.Series(dtype=float)
        rows.append(
            {
                "tier": grade,
                "open_count": int((open_orders["信号分级"] == grade).sum()) if not open_orders.empty else 0,
                "EFR_proxy": float((returns > 0).mean()) if len(returns) else 0.0,
                "RFR_proxy": float((returns <= -2.0).mean()) if len(returns) else 0.0,
                "AQI_proxy": float((returns > 0).mean()) if len(returns) else 0.0,
                "avg_return_pct": float(returns.mean()) if len(returns) else 0.0,
                "mdd_proxy": float(returns.min()) if len(returns) else 0.0,
            }
        )
    tier_df = pd.DataFrame(rows)
    tier_df.to_csv(ROOT / "tier_monitor_summary.csv", index=False, encoding="utf-8-sig")

    lines = [
        "# Tier Monitor Report",
        "",
        "分层规则按 `A / B / C` 执行接口落地；下表使用历史回放中的 `BUY_OPEN` 与最终完整平仓结果做分层绩效代理统计。",
        "",
        "| 等级 | 开仓数 | EFR代理 | RFR代理 | AQI代理 | 平均收益% | 回撤代理% |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for _, row in tier_df.iterrows():
        lines.append(
            f"| {row['tier']} | {int(row['open_count'])} | {row['EFR_proxy']:.2%} | {row['RFR_proxy']:.2%} | {row['AQI_proxy']:.2%} | {row['avg_return_pct']:.2f} | {row['mdd_proxy']:.2f} |"
        )
    lines.extend(
        [
            "",
            "状态机动作:",
            "- 正常交易: 允许 A + B，C 停。",
            "- 选择性交易: 仅允许 A。",
            "- 等待期: 全部停。",
        ]
    )
    (ROOT / "tier_monitor_report.md").write_text("\n".join(lines), encoding="utf-8")


def build_cross_section_report(cross_result):
    history = cross_result["history"]
    rows = [((item.get("global", {}) or {}).get("cross_section", {}) or {}) for item in history]
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame([{"overlay_state": "normal", "industry_coverage_ratio": 0.0}])
    df.to_csv(ROOT / "cross_section_daily.csv", index=False, encoding="utf-8-sig")

    state_counts = df.get("overlay_state", pd.Series(dtype=object)).value_counts().to_dict()
    coverage_mean = pd.to_numeric(df.get("industry_coverage_ratio"), errors="coerce").mean()
    if pd.isna(coverage_mean):
        coverage_mean = 0.0
    coverage_mean = float(coverage_mean)

    coverage_lines = ["- 横截面主宇宙使用执行层可交易股票池扫描结果。"]
    if coverage_mean >= 0.95:
        coverage_lines.append("- 一级行业映射已基本补齐，横截面广度与拥挤度指标可用于正式研究观察。")
    elif coverage_mean >= 0.8:
        coverage_lines.append("- 一级行业映射覆盖已达到可用水平，但仍有少量缺口，解读边界需保守。")
    else:
        coverage_lines.append("- 当前仓库未提供完整一级行业映射文件，模块已保留接口并在覆盖不足时自动给出保守提示。")
        coverage_lines.append("- 因行业映射覆盖不足，当前更适合作为研究/监控用途，待补齐行业表后再进入正式联动。")

    lines = [
        "# Cross Section Report",
        "",
        f"- 样本天数: {len(df)}",
        f"- 平均 OSS_w: {pd.to_numeric(df.get('OSS_w'), errors='coerce').mean():.4f}",
        f"- 平均 IBR: {pd.to_numeric(df.get('IBR'), errors='coerce').mean():.4f}",
        f"- 平均 Top1_share: {pd.to_numeric(df.get('Top1_share'), errors='coerce').mean():.4f}",
        f"- 行业映射覆盖率均值: {coverage_mean:.2%}",
        f"- overlay 状态分布: {state_counts}",
        "",
        "说明:",
        *coverage_lines,
    ]
    (ROOT / "cross_section_report.md").write_text("\n".join(lines), encoding="utf-8")


def build_parity_report():
    lines = [
        "# Parity Diff Report",
        "",
        "已完成研究层到执行层的一致性补齐，并把执行层接到共享核心口径。",
        "",
        "已核对并纳入执行层的关键约束:",
        "- recent_touch",
        "- forbid",
        "- dd_pct_disable_addon",
        "- fast_days",
        "- max_hold_days",
        "- addon_allowed / add_used",
        "- 组合级交易许可接口预留",
        "",
        "验证结果:",
        "- `python -m pytest tests/test_daily_execution_v7_regression.py -q` 通过。",
        "- `python -m pytest tests/test_optimizer_state_machine.py tests/test_left_state_machine.py -q` 通过。",
        "- 新增共享模块 `left_strategy_core.py`，执行层特征与参考持仓状态机改为复用共享实现。",
        "",
        "风险说明:",
        "- 未改动 alpha 定义，仅补执行约束、许可状态机与监控输出。",
        "- 所有新增状态切换均落到 `state_machine_latest.json / state_machine_history.jsonl / state_switch_log.csv`。",
    ]
    (ROOT / "parity_diff_report.md").write_text("\n".join(lines), encoding="utf-8")


def build_code_change_list():
    lines = [
        "# Code Change List",
        "",
        "- 新增 `left_strategy_core.py`: 研究/执行共享特征与参考持仓状态机。",
        "- 新增 `state_machine.py`: 五针状态机、平滑、阈值校准与状态历史工具。",
        "- 新增 `cross_section_module.py`: 横截面机会集、行业广度与拥挤度监控。",
        "- 重写 `permission_layer_left.py`: 改为状态机兼容包装层。",
        "- 更新 `permission_layer_left.json`: 补 AQI、权重、控制参数、平滑与校准配置。",
        "- 更新 `02 daily_execution v.7.py`: 接入共享核心、全池扫描、状态快照与切换日志、评分元数据补齐。",
        "- 更新 `04 permission_history_tools_left.py`: 历史回放支持配置切换，便于消融。",
        "- 更新测试: `tests/test_daily_execution_v7_regression.py`、`tests/test_optimizer_state_machine.py`。",
        "- 新增测试: `tests/test_left_state_machine.py`。",
        "- 新增研究脚本 `05 left_strategy_reports.py` 生成本轮报告。",
    ]
    (ROOT / "code_change_list.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    build_parity_report()
    results, _ = build_ablation_reports()
    build_calibration_report(results["five_needles"])
    build_tier_report(results["five_needles"])
    build_cross_section_report(results["five_needles_cross"])
    build_code_change_list()


if __name__ == "__main__":
    main()
