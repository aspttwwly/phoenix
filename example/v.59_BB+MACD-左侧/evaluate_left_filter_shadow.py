from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


HORIZONS = [1, 3, 5, 10, 20]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate left-strategy permission filter shadow outcomes.")
    parser.add_argument("--report-file", default="左侧策略超跌反弹交易记录.xlsx")
    parser.add_argument("--tdx-dir", default="../TDX")
    parser.add_argument("--strategy-data-dir", default="Strategy_Data")
    parser.add_argument("--output-dir", default="filter_shadow_analysis")
    parser.add_argument("--cost-bps", type=float, default=20.0, help="Round-trip cost to subtract from horizon return, in bps.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report_file = Path(args.report_file)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    orders = load_signal_orders(report_file)
    detail = build_shadow_detail(
        orders,
        tdx_dir=Path(args.tdx_dir),
        strategy_data_dir=Path(args.strategy_data_dir),
        cost_bps=args.cost_bps,
    )
    summary = summarize(detail)
    grade_summary = summarize(detail, ["cohort", "信号分级"])
    pointer_summary = summarize(detail, ["cohort", "指针信号"])
    portfolio_summary = summarize(detail, ["cohort", "组合许可"])
    reason_summary = summarize_reason_flags(detail)

    detail_path = output_dir / "filter_shadow_detail.csv"
    summary_path = output_dir / "filter_shadow_summary.xlsx"
    report_path = output_dir / "filter_shadow_report.md"
    detail.to_csv(detail_path, index=False, encoding="utf-8-sig")
    with pd.ExcelWriter(summary_path) as writer:
        summary.to_excel(writer, sheet_name="cohort_summary", index=False)
        grade_summary.to_excel(writer, sheet_name="by_grade", index=False)
        pointer_summary.to_excel(writer, sheet_name="by_pointer", index=False)
        portfolio_summary.to_excel(writer, sheet_name="by_portfolio", index=False)
        reason_summary.to_excel(writer, sheet_name="blocked_reason_flags", index=False)
        detail.to_excel(writer, sheet_name="detail", index=False)
    report_path.write_text(render_report(detail, summary, reason_summary, args.cost_bps), encoding="utf-8")

    print(f"detail: {detail_path}")
    print(f"summary: {summary_path}")
    print(f"report: {report_path}")


def load_signal_orders(report_file: Path) -> pd.DataFrame:
    frame = pd.read_excel(report_file, sheet_name="每日指令", dtype=str)
    for col in ["报告日期", "代码", "动作", "策略信号", "信号分级", "指针信号", "指针分数", "组合许可", "指针备注", "最终执行"]:
        if col not in frame.columns:
            frame[col] = ""
    frame["报告日期"] = pd.to_datetime(frame["报告日期"], errors="coerce").dt.normalize()
    frame = frame[frame["报告日期"].notna()].copy()
    frame["symbol"] = frame["代码"].map(format_symbol)
    final_execution = frame["最终执行"].fillna("").astype(str)
    action = frame["动作"].fillna("").astype(str)
    strategy_signal = frame["策略信号"].fillna("").astype(str)
    blocked = frame.loc[final_execution.eq("拦截 BUY_OPEN")].copy()
    blocked["cohort"] = "blocked_buy_open"
    executed = frame.loc[final_execution.eq("执行 BUY_OPEN") & action.eq("BUY_OPEN")].copy()
    executed_strategy_signal = executed["策略信号"].fillna("").astype(str)
    executed["cohort"] = np.where(
        executed_strategy_signal.str.contains("延迟放行", na=False),
        "executed_delayed_buy_open",
        "executed_buy_open",
    )
    combined = pd.concat([blocked, executed], ignore_index=True)
    combined = combined.loc[combined["symbol"].astype(str).ne("")].copy()
    combined["reason_flags"] = combined["指针备注"].map(classify_reason_flags)
    return combined.sort_values(["报告日期", "symbol", "cohort"]).reset_index(drop=True)


def build_shadow_detail(orders: pd.DataFrame, tdx_dir: Path, strategy_data_dir: Path, cost_bps: float) -> pd.DataFrame:
    rows = []
    cache: dict[str, pd.DataFrame] = {}
    for _, order in orders.iterrows():
        symbol = str(order["symbol"])
        if symbol not in cache:
            cache[symbol] = load_price_data(symbol, tdx_dir, strategy_data_dir)
        prices = cache[symbol]
        base = order.to_dict()
        base["entry_date"] = ""
        base["entry_open"] = np.nan
        base["price_data_status"] = "ok"
        if prices.empty:
            base["price_data_status"] = "missing_price_file"
            rows.append(base)
            continue
        eligible = prices.loc[prices["date"].ge(order["报告日期"])].copy()
        if eligible.empty:
            base["price_data_status"] = "no_price_after_order_date"
            rows.append(base)
            continue
        entry_idx = int(eligible.index[0])
        entry = prices.loc[entry_idx]
        entry_open = float(entry["open"])
        base["entry_date"] = entry["date"].strftime("%Y-%m-%d")
        base["entry_open"] = entry_open
        for horizon in HORIZONS:
            end_idx = entry_idx + horizon - 1
            available = end_idx < len(prices)
            base[f"available_h{horizon}"] = bool(available)
            if not available or entry_open <= 0:
                base[f"ret_h{horizon}_pct"] = np.nan
                base[f"net_ret_h{horizon}_pct"] = np.nan
                base[f"mfe_h{horizon}_pct"] = np.nan
                base[f"mae_h{horizon}_pct"] = np.nan
                continue
            window = prices.iloc[entry_idx : end_idx + 1]
            close_ret = (float(prices.iloc[end_idx]["close"]) / entry_open - 1.0) * 100.0
            max_ret = (float(window["high"].max()) / entry_open - 1.0) * 100.0
            min_ret = (float(window["low"].min()) / entry_open - 1.0) * 100.0
            base[f"ret_h{horizon}_pct"] = round(close_ret, 4)
            base[f"net_ret_h{horizon}_pct"] = round(close_ret - cost_bps / 100.0, 4)
            base[f"mfe_h{horizon}_pct"] = round(max_ret, 4)
            base[f"mae_h{horizon}_pct"] = round(min_ret, 4)
        rows.append(base)
    detail = pd.DataFrame(rows)
    keep_cols = [
        "cohort",
        "报告日期",
        "symbol",
        "代码",
        "策略信号",
        "信号分级",
        "指针信号",
        "指针分数",
        "组合许可",
        "指针备注",
        "最终执行",
        "reason_flags",
        "entry_date",
        "entry_open",
        "price_data_status",
    ]
    horizon_cols = []
    for horizon in HORIZONS:
        horizon_cols.extend(
            [
                f"available_h{horizon}",
                f"ret_h{horizon}_pct",
                f"net_ret_h{horizon}_pct",
                f"mfe_h{horizon}_pct",
                f"mae_h{horizon}_pct",
            ]
        )
    for col in keep_cols + horizon_cols:
        if col not in detail.columns:
            detail[col] = np.nan
    return detail[keep_cols + horizon_cols].copy()


def summarize(detail: pd.DataFrame, group_cols: list[str] | None = None) -> pd.DataFrame:
    group_cols = group_cols or ["cohort"]
    rows = []
    if detail.empty:
        return pd.DataFrame()
    for keys, group in detail.groupby(group_cols, dropna=False):
        if not isinstance(keys, tuple):
            keys = (keys,)
        row = {col: value for col, value in zip(group_cols, keys)}
        row["signals"] = int(len(group))
        row["with_price"] = int(group["price_data_status"].eq("ok").sum())
        for horizon in HORIZONS:
            ret = pd.to_numeric(group[f"ret_h{horizon}_pct"], errors="coerce").dropna()
            net_ret = pd.to_numeric(group[f"net_ret_h{horizon}_pct"], errors="coerce").dropna()
            mfe = pd.to_numeric(group[f"mfe_h{horizon}_pct"], errors="coerce").dropna()
            mae = pd.to_numeric(group[f"mae_h{horizon}_pct"], errors="coerce").dropna()
            row[f"n_h{horizon}"] = int(len(ret))
            row[f"win_h{horizon}_pct"] = round(float((ret > 0).mean() * 100), 2) if len(ret) else np.nan
            row[f"avg_h{horizon}_pct"] = round(float(ret.mean()), 4) if len(ret) else np.nan
            row[f"median_h{horizon}_pct"] = round(float(ret.median()), 4) if len(ret) else np.nan
            row[f"net_avg_h{horizon}_pct"] = round(float(net_ret.mean()), 4) if len(net_ret) else np.nan
            row[f"avg_mfe_h{horizon}_pct"] = round(float(mfe.mean()), 4) if len(mfe) else np.nan
            row[f"avg_mae_h{horizon}_pct"] = round(float(mae.mean()), 4) if len(mae) else np.nan
        rows.append(row)
    return pd.DataFrame(rows).sort_values(group_cols).reset_index(drop=True)


def summarize_reason_flags(detail: pd.DataFrame) -> pd.DataFrame:
    blocked = detail.loc[detail["cohort"].eq("blocked_buy_open")].copy()
    rows = []
    for flag in sorted({flag for flags in blocked["reason_flags"].fillna("") for flag in str(flags).split("|") if flag}):
        group = blocked.loc[blocked["reason_flags"].fillna("").astype(str).str.contains(flag, regex=False)].copy()
        if group.empty:
            continue
        summary = summarize(group)
        if summary.empty:
            continue
        row = summary.iloc[0].to_dict()
        row["reason_flag"] = flag
        rows.append(row)
    if not rows:
        return pd.DataFrame()
    cols = ["reason_flag"] + [col for col in pd.DataFrame(rows).columns if col not in {"reason_flag", "cohort"}]
    return pd.DataFrame(rows)[cols].sort_values("reason_flag").reset_index(drop=True)


def render_report(detail: pd.DataFrame, summary: pd.DataFrame, reason_summary: pd.DataFrame, cost_bps: float) -> str:
    lines = [
        "# Left Filter Shadow Evaluation",
        "",
        f"- Source signals: {len(detail)}",
        f"- Cost assumption: {cost_bps:.1f} bps subtracted from horizon returns",
        "- Return definition: buy at order-date open, exit at close of the Nth trading session including entry day.",
        "",
        "## Cohort Summary",
        "",
        markdown_table(summary),
        "",
        "## Blocked Reason Flags",
        "",
        markdown_table(reason_summary),
        "",
        "## Notes",
        "",
        "- This is an event-quality shadow test, not a full portfolio simulation with capital constraints and exits.",
        "- Recent signals without enough forward bars are counted in signal totals but excluded from that horizon's return metrics.",
        "- Small samples should be treated as directional evidence only.",
        "",
    ]
    return "\n".join(lines)


def markdown_table(frame: pd.DataFrame, max_cols: int = 18) -> str:
    if frame is None or frame.empty:
        return "(empty)"
    view = frame.copy()
    if len(view.columns) > max_cols:
        base_cols = [col for col in ["cohort", "reason_flag", "signals", "with_price"] if col in view.columns]
        metric_cols = [col for col in view.columns if col.startswith(("n_h5", "win_h5", "avg_h5", "net_avg_h5", "avg_mfe_h5", "avg_mae_h5", "n_h10", "win_h10", "avg_h10", "net_avg_h10"))]
        view = view[(base_cols + metric_cols)[:max_cols]]
    cols = list(view.columns)
    rendered = view.fillna("").astype(str)
    header = "| " + " | ".join(cols) + " |"
    separator = "| " + " | ".join(["---"] * len(cols)) + " |"
    body = ["| " + " | ".join(str(row[col]) for col in cols) + " |" for _, row in rendered.iterrows()]
    return "\n".join([header, separator, *body])


def load_price_data(symbol: str, tdx_dir: Path, strategy_data_dir: Path) -> pd.DataFrame:
    candidates = [
        tdx_dir / f"{symbol}.xlsx",
        strategy_data_dir / f"{symbol}_策略数据.xlsx",
        Path("寻优专用") / f"{symbol}.xlsx",
        Path("寻优专用") / "科" / f"{symbol}.xlsx",
    ]
    for path in candidates:
        if not path.exists():
            continue
        try:
            frame = pd.read_excel(path)
        except Exception:
            continue
        normalized = normalize_price_frame(frame)
        if not normalized.empty:
            return normalized
    return pd.DataFrame(columns=["date", "open", "high", "low", "close"])


def normalize_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
    col_map = {
        "Date": "date",
        "日期": "date",
        "时间": "date",
        "Open": "open",
        "开盘": "open",
        "开盘价": "open",
        "High": "high",
        "最高": "high",
        "最高价": "high",
        "Low": "low",
        "最低": "low",
        "最低价": "low",
        "Close": "close",
        "收盘": "close",
        "收盘价": "close",
    }
    work = frame.rename(columns=lambda col: col_map.get(str(col), str(col).lower()))
    required = ["date", "open", "high", "low", "close"]
    if not set(required).issubset(work.columns):
        return pd.DataFrame(columns=required)
    work = work[required].copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    for col in ["open", "high", "low", "close"]:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.dropna(subset=required).sort_values("date").reset_index(drop=True)
    return work


def classify_reason_flags(text: object) -> str:
    value = str(text or "")
    flags = []
    checks = [
        ("efr_rfr_red", "EFR与RFR同时转红"),
        ("tsi_red_streak", "TSI连续"),
        ("efr_red", "延续率转红"),
        ("cross_section", "横截面"),
        ("industry_crowding", "行业广度"),
        ("industry_low_coverage", "行业映射覆盖不足"),
        ("aqi_red", "AQI转红"),
        ("holding_loss_pressure", "持仓浮亏"),
        ("no_obvious_abnormality", "无明显异常"),
    ]
    for flag, needle in checks:
        if needle in value:
            flags.append(flag)
    return "|".join(flags) if flags else "unclassified"


def format_symbol(value: object) -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"nan", "none", "无"}:
        return ""
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 6:
        return ""
    code = digits[-6:]
    if text.lower().startswith(("sh", "sz")):
        prefix = text[:2].lower()
    else:
        prefix = "sh" if code.startswith("6") else "sz"
    return f"{prefix}{code}"


if __name__ == "__main__":
    main()
