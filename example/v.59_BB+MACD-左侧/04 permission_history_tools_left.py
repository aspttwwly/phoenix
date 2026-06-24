#!/usr/bin/env python
# -*- coding: utf-8 -*-

import argparse
import contextlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd


def load_execution_module(base_dir: Path):
    mod_path = base_dir / "02 daily_execution v.7.py"
    sys.path.insert(0, str(base_dir))
    spec = importlib.util.spec_from_file_location("left_exec", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def copy_optional_runtime_files(base_dir: Path, temp_root: Path):
    candidates = [
        "industry_map.csv",
        "industry_map.json",
        "stock_industry_map.csv",
        "stock_industry_map.json",
    ]
    for name in candidates:
        for src in (base_dir / name, base_dir.parent / name):
            if src.exists():
                shutil.copy2(src, temp_root / name)
                break


def collect_report_dates(report_path: Path, start_date=None, end_date=None):
    xl = pd.ExcelFile(report_path, engine="openpyxl")
    dates = []
    for sheet in ("持仓记录", "每日指令"):
        if sheet not in xl.sheet_names:
            continue
        df = xl.parse(sheet)
        if "报告日期" not in df.columns:
            continue
        d = pd.to_datetime(df["报告日期"], errors="coerce").dropna().dt.normalize()
        dates.extend(d.tolist())
    if not dates:
        return []
    out = sorted(set(dates))
    if start_date is not None:
        out = [d for d in out if d >= pd.to_datetime(start_date).normalize()]
    if end_date is not None:
        out = [d for d in out if d <= pd.to_datetime(end_date).normalize()]
    return out


def _parse_pct_text(value):
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none"):
        return pd.NA
    text = text.replace("%", "")
    try:
        return float(text)
    except Exception:
        return pd.NA


def summarize_ending_positions(report_path: Path):
    details = pd.DataFrame()
    try:
        pos_df = pd.read_excel(report_path, sheet_name="持仓记录", engine="openpyxl")
    except Exception:
        return {}, details

    if pos_df.empty or "报告日期" not in pos_df.columns:
        return {}, details

    pos_df["报告日期"] = pd.to_datetime(pos_df["报告日期"], errors="coerce").dt.normalize()
    pos_df = pos_df.dropna(subset=["报告日期"]).copy()
    if pos_df.empty:
        return {}, details

    last_date = pos_df["报告日期"].max()
    details = pos_df[pos_df["报告日期"] == last_date].copy()
    if "代码" in details.columns:
        details = details[details["代码"].astype(str) != "无"].copy()
    if details.empty:
        return {
            "ending_open_positions": 0,
            "ending_open_avg_pnl_pct": 0.0,
            "ending_open_median_pnl_pct": 0.0,
            "ending_open_loss_ratio": 0.0,
            "ending_open_lt_3pct_loss_ratio": 0.0,
        }, details

    details["ending_pnl_pct"] = details.get("浮盈估", pd.Series(dtype=object)).map(_parse_pct_text)
    details["持仓权重"] = (
        pd.to_numeric(
            details.get("持仓", pd.Series(dtype=object)).astype(str).str.replace("%", "", regex=False),
            errors="coerce",
        ).fillna(0.0)
        / 100.0
    )
    pnl = pd.to_numeric(details["ending_pnl_pct"], errors="coerce").dropna()
    if pnl.empty:
        return {
            "ending_open_positions": int(len(details)),
            "ending_open_avg_pnl_pct": 0.0,
            "ending_open_median_pnl_pct": 0.0,
            "ending_open_loss_ratio": 0.0,
            "ending_open_lt_3pct_loss_ratio": 0.0,
        }, details

    weights = pd.to_numeric(details["持仓权重"], errors="coerce").fillna(0.0)
    weight_sum = float(weights.sum())
    weighted_avg = float((pd.to_numeric(details["ending_pnl_pct"], errors="coerce").fillna(0.0) * weights).sum() / weight_sum) if weight_sum > 0 else float(pnl.mean())

    summary = {
        "ending_open_positions": int(len(details)),
        "ending_open_avg_pnl_pct": float(pnl.mean()),
        "ending_open_weighted_avg_pnl_pct": weighted_avg,
        "ending_open_median_pnl_pct": float(pnl.median()),
        "ending_open_loss_ratio": float((pnl < 0).mean()),
        "ending_open_lt_3pct_loss_ratio": float((pnl <= -3.0).mean()),
    }
    return summary, details


def _load_symbol_df(exec_mod, tdx_dir: Path, symbol: str, cache: dict):
    symbol = str(symbol).strip()
    if not symbol:
        return None
    if symbol in cache:
        return cache[symbol]
    path = tdx_dir / f"{symbol}.xlsx"
    if not path.exists():
        cache[symbol] = None
        return None
    try:
        df = exec_mod.load_data(path)
    except Exception:
        cache[symbol] = None
        return None
    if df is not None and not df.empty:
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
        df = df.dropna(subset=["date"]).reset_index(drop=True)
    cache[symbol] = df
    return df


def _calc_forward_row(exec_mod, tdx_dir: Path, symbol: str, signal_date, horizon_days: int, cache: dict):
    df = _load_symbol_df(exec_mod, tdx_dir, symbol, cache)
    signal_ts = pd.to_datetime(signal_date, errors="coerce")
    if df is None or df.empty or pd.isna(signal_ts):
        return None
    signal_ts = signal_ts.normalize()
    later = df.index[df["date"] > signal_ts].tolist()
    if not later:
        return None
    exec_idx = int(later[0])
    end_idx = exec_idx + int(horizon_days) - 1
    if end_idx >= len(df):
        return None
    entry_open = float(df.iloc[exec_idx]["open"])
    if entry_open <= 0:
        return None
    window = df.iloc[exec_idx:end_idx + 1]
    close_ret = (float(window.iloc[-1]["close"]) - entry_open) / entry_open * 100.0
    mfe_ret = (float(window["high"].max()) - entry_open) / entry_open * 100.0
    mae_ret = (float(window["low"].min()) - entry_open) / entry_open * 100.0
    return {
        "执行日": window.iloc[0]["date"].strftime("%Y-%m-%d"),
        "执行价": round(entry_open, 4),
        f"{horizon_days}日收盘收益%": round(close_ret, 4),
        f"{horizon_days}日MFE%": round(mfe_ret, 4),
        f"{horizon_days}日MAE%": round(mae_ret, 4),
    }


def summarize_forward_signals(orders: pd.DataFrame, exec_mod, tdx_dir: Path, final_execution: str, horizon_days: int):
    if orders.empty:
        return {}, pd.DataFrame()

    subset = orders[orders["最终执行"].astype(str) == str(final_execution)].copy()
    if subset.empty:
        return {
            f"{final_execution}_samples".replace(" ", "_"): 0,
        }, subset

    cache = {}
    rows = []
    for _, row in subset.iterrows():
        fw = _calc_forward_row(
            exec_mod=exec_mod,
            tdx_dir=tdx_dir,
            symbol=row.get("代码", ""),
            signal_date=row.get("报告日期"),
            horizon_days=horizon_days,
            cache=cache,
        )
        out = {
            "报告日期": pd.to_datetime(row.get("报告日期"), errors="coerce"),
            "代码": row.get("代码", ""),
            "动作": row.get("动作", ""),
            "策略信号": row.get("策略信号", ""),
            "指针信号": row.get("指针信号", ""),
            "最终执行": row.get("最终执行", ""),
        }
        if fw:
            out.update(fw)
            out["forward_valid"] = True
        else:
            out["forward_valid"] = False
        rows.append(out)
    details = pd.DataFrame(rows)

    safe_name = final_execution.replace(" ", "_")
    valid = details[details["forward_valid"]].copy()
    summary = {
        f"{safe_name}_samples": int(len(details)),
        f"{safe_name}_forward_valid_samples": int(len(valid)),
    }
    if valid.empty:
        return summary, details

    close_col = f"{horizon_days}日收盘收益%"
    mfe_col = f"{horizon_days}日MFE%"
    mae_col = f"{horizon_days}日MAE%"
    close_ret = pd.to_numeric(valid[close_col], errors="coerce")
    mfe = pd.to_numeric(valid[mfe_col], errors="coerce")
    mae = pd.to_numeric(valid[mae_col], errors="coerce")

    summary.update({
        f"{safe_name}_{horizon_days}d_close_avg_pct": float(close_ret.mean()),
        f"{safe_name}_{horizon_days}d_close_median_pct": float(close_ret.median()),
        f"{safe_name}_{horizon_days}d_close_win_rate": float((close_ret > 0).mean()),
        f"{safe_name}_{horizon_days}d_close_le_minus3_rate": float((close_ret <= -3.0).mean()),
        f"{safe_name}_{horizon_days}d_mfe_avg_pct": float(mfe.mean()),
        f"{safe_name}_{horizon_days}d_mae_avg_pct": float(mae.mean()),
    })
    return summary, details


def summarize_run(report_path: Path, archive_path: Path, positions_path: Path, exec_mod=None, tdx_dir: Path | None = None, horizon_days: int = 5):
    summary = {}
    details = {}

    orders = pd.read_excel(report_path, sheet_name="每日指令", engine="openpyxl")
    orders = orders[orders["代码"].astype(str) != "无"].copy() if not orders.empty else orders
    if not orders.empty and "报告日期" in orders.columns:
        orders["报告日期"] = pd.to_datetime(orders["报告日期"], errors="coerce").dt.normalize()
    final_exec = orders["最终执行"].astype(str) if "最终执行" in orders.columns else pd.Series(dtype=str)

    summary["order_rows"] = int(len(orders))
    summary["executed_buy_open"] = int((final_exec == "执行 BUY_OPEN").sum())
    summary["blocked_buy_open"] = int((final_exec == "拦截 BUY_OPEN").sum())
    summary["executed_buy_add"] = int((final_exec == "执行 BUY_ADD").sum())
    summary["blocked_buy_add"] = int((final_exec == "拦截 BUY_ADD").sum())
    summary["executed_sell"] = int(final_exec.str.contains("执行 SELL_CLOSE", regex=False).sum())

    trades = pd.DataFrame()
    if archive_path.exists():
        trades = pd.read_csv(archive_path, encoding="utf-8-sig")
    if not trades.empty:
        trades["stage"] = pd.to_numeric(trades.get("stage"), errors="coerce")
        trades["return_pct"] = pd.to_numeric(trades.get("return_pct"), errors="coerce")
        trades["days_held"] = pd.to_numeric(trades.get("days_held"), errors="coerce")
        final_trades = trades[trades["stage"].isna() | (trades["stage"] <= 0.5 + 1e-12)].copy()
    else:
        final_trades = pd.DataFrame()

    summary["closed_trades"] = int(len(final_trades))
    summary["win_rate"] = float((final_trades["return_pct"] > 0).mean()) if len(final_trades) else 0.0
    summary["avg_return_pct"] = float(final_trades["return_pct"].mean()) if len(final_trades) else 0.0
    summary["median_return_pct"] = float(final_trades["return_pct"].median()) if len(final_trades) else 0.0
    summary["avg_hold_days"] = float(final_trades["days_held"].mean()) if len(final_trades) else 0.0
    summary["loss_le_5pct_rate"] = float((final_trades["return_pct"] <= -5.0).mean()) if len(final_trades) else 0.0

    ending_summary, ending_details = summarize_ending_positions(report_path)
    summary.update(ending_summary)
    details["ending_positions"] = ending_details

    open_positions = {}
    if positions_path.exists():
        with open(positions_path, "r", encoding="utf-8") as f:
            open_positions = json.load(f)
    summary["ending_open_positions_json"] = int(
        sum(1 for v in open_positions.values() if float(v.get("stage", 0.0) or 0.0) > 0.0)
    )

    if exec_mod is not None and tdx_dir is not None:
        exec_open_summary, exec_open_details = summarize_forward_signals(
            orders=orders,
            exec_mod=exec_mod,
            tdx_dir=tdx_dir,
            final_execution="执行 BUY_OPEN",
            horizon_days=horizon_days,
        )
        blocked_open_summary, blocked_open_details = summarize_forward_signals(
            orders=orders,
            exec_mod=exec_mod,
            tdx_dir=tdx_dir,
            final_execution="拦截 BUY_OPEN",
            horizon_days=horizon_days,
        )
        summary.update(exec_open_summary)
        summary.update(blocked_open_summary)
        details["executed_buy_open_forward"] = exec_open_details
        details["blocked_buy_open_forward"] = blocked_open_details

    return summary, details


def run_history_replay(
    base_dir: Path,
    report_dates,
    enable_permission: bool,
    param_pool_mode: str = "monthly_cycle",
    permission_config_path: Path | None = None,
    verbose: bool = True,
):
    mod = load_execution_module(base_dir)
    tdx_dir = base_dir.parent / "TDX"
    params_file = base_dir / "PRODUCTION_PARAMS_ACCU.json"
    if not params_file.exists():
        params_file = base_dir.parent / "PRODUCTION_PARAMS_ACCU.json"

    temp_root = Path(tempfile.mkdtemp(prefix="left_perm_replay_"))
    positions_file = temp_root / "positions.json"
    report_file = temp_root / "左侧策略超跌反弹交易记录.xlsx"
    strategy_dir = temp_root / "Strategy_Data"
    positions_file.write_text("{}", encoding="utf-8")
    copy_optional_runtime_files(base_dir, temp_root)

    for idx, report_date in enumerate(report_dates, start=1):
        if verbose:
            mgr = mod.TradeManager(
                tdx_dir=tdx_dir,
                params_file=params_file,
                positions_file=positions_file,
                report_file=report_file,
                strategy_dir=strategy_dir,
                run_date=report_date.strftime("%Y-%m-%d"),
                param_pool_mode=param_pool_mode,
                enable_permission=enable_permission,
                permission_config_path=permission_config_path,
            )
            symbols = sorted(mgr.params_map.keys())
            mgr.orders = []
            mgr._order_keys = set()
            mgr.dashboard_rows = []
            mgr.report_rows_pos = []
            mgr.permission_results = {}
            mgr._prepare_daily_market_context(symbols)
            mgr.portfolio_permission = mgr._evaluate_portfolio_permission()
            for sym in symbols:
                mgr.process_symbol(sym)
            mgr.save_results()
        else:
            with open(os.devnull, "w", encoding="utf-8") as devnull, contextlib.redirect_stdout(devnull):
                mgr = mod.TradeManager(
                    tdx_dir=tdx_dir,
                    params_file=params_file,
                    positions_file=positions_file,
                    report_file=report_file,
                    strategy_dir=strategy_dir,
                    run_date=report_date.strftime("%Y-%m-%d"),
                    param_pool_mode=param_pool_mode,
                    enable_permission=enable_permission,
                    permission_config_path=permission_config_path,
                )
                symbols = sorted(mgr.params_map.keys())
                mgr.orders = []
                mgr._order_keys = set()
                mgr.dashboard_rows = []
                mgr.report_rows_pos = []
                mgr.permission_results = {}
                mgr._prepare_daily_market_context(symbols)
                mgr.portfolio_permission = mgr._evaluate_portfolio_permission()
                for sym in symbols:
                    mgr.process_symbol(sym)
                mgr.save_results()
        if verbose:
            tag = "ON" if enable_permission else "OFF"
            print(f"[{idx:03d}/{len(report_dates):03d}] {report_date.date()} permission={tag} done", flush=True)

    archive_file = temp_root / "trades_history_archive.csv"
    summary, details = summarize_run(
        report_path=report_file,
        archive_path=archive_file,
        positions_path=positions_file,
        exec_mod=mod,
        tdx_dir=tdx_dir,
        horizon_days=5,
    )
    return {
        "temp_root": temp_root,
        "report_file": report_file,
        "positions_file": positions_file,
        "archive_file": archive_file,
        "summary": summary,
        "details": details,
    }


def do_backfill(base_dir: Path, start_date=None, end_date=None):
    report_path = base_dir / "左侧策略超跌反弹交易记录.xlsx"
    dates = collect_report_dates(report_path, start_date=start_date, end_date=end_date)
    if not dates:
        raise RuntimeError("未从现有报表中发现可回填日期")

    result = run_history_replay(base_dir, dates, enable_permission=True, verbose=True)

    backup_dir = base_dir / "运行前备份"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"左侧策略超跌反弹交易记录_backfill_backup_{ts}.xlsx"
    shutil.copy2(report_path, backup_path)
    try:
        shutil.copy2(result["report_file"], report_path)
        final_out = report_path
        print(f"[Backfill] 已覆盖写回: {report_path}")
    except PermissionError:
        alt_path = base_dir / f"左侧策略超跌反弹交易记录_backfill_pending_replace_{ts}.xlsx"
        shutil.copy2(result["report_file"], alt_path)
        final_out = alt_path
        print(f"[Backfill] 原文件被占用，已另存为: {alt_path}")

    print(f"[Backfill] 已回填 {len(dates)} 个报告日")
    print(f"[Backfill] 原文件备份: {backup_path}")
    print(f"[Backfill] 最终输出: {final_out}")


def do_compare(base_dir: Path, start_date=None, end_date=None):
    report_path = base_dir / "左侧策略超跌反弹交易记录.xlsx"
    dates = collect_report_dates(report_path, start_date=start_date, end_date=end_date)
    if not dates:
        raise RuntimeError("未从现有报表中发现可比较日期")

    print(f"[Compare] 回放 {len(dates)} 个报告日，正在生成启用前后对比...")
    off_res = run_history_replay(base_dir, dates, enable_permission=False, verbose=False)
    on_res = run_history_replay(base_dir, dates, enable_permission=True, verbose=False)

    metrics = sorted(set(off_res["summary"].keys()) | set(on_res["summary"].keys()))
    rows = []
    for m in metrics:
        off_v = off_res["summary"].get(m, 0)
        on_v = on_res["summary"].get(m, 0)
        try:
            diff_v = float(on_v) - float(off_v)
        except Exception:
            diff_v = ""
        rows.append(
            {
                "metric": m,
                "permission_off": off_v,
                "permission_on": on_v,
                "delta_on_minus_off": diff_v,
            }
        )
    comp_df = pd.DataFrame(rows)

    ts = time.strftime("%Y%m%d_%H%M%S")
    out_csv = base_dir / f"permission_compare_left_summary_{ts}.csv"
    out_xlsx = base_dir / f"permission_compare_left_summary_{ts}.xlsx"
    comp_df.to_csv(out_csv, index=False, encoding="utf-8-sig")
    with pd.ExcelWriter(out_xlsx, engine="openpyxl") as writer:
        comp_df.to_excel(writer, sheet_name="summary", index=False)
        on_res.get("details", {}).get("blocked_buy_open_forward", pd.DataFrame()).to_excel(writer, sheet_name="on_blocked_buy_open_5d", index=False)
        on_res.get("details", {}).get("executed_buy_open_forward", pd.DataFrame()).to_excel(writer, sheet_name="on_executed_buy_open_5d", index=False)
        on_res.get("details", {}).get("ending_positions", pd.DataFrame()).to_excel(writer, sheet_name="on_ending_positions", index=False)
        off_res.get("details", {}).get("executed_buy_open_forward", pd.DataFrame()).to_excel(writer, sheet_name="off_executed_buy_open_5d", index=False)
        off_res.get("details", {}).get("ending_positions", pd.DataFrame()).to_excel(writer, sheet_name="off_ending_positions", index=False)

    print("\n=== 指标启用前后对比 ===")
    print(comp_df.to_string(index=False))
    print(f"\n[Compare] CSV: {out_csv.name}")
    print(f"[Compare] Excel: {out_xlsx.name}")


def main():
    parser = argparse.ArgumentParser(description="Backfill / compare permission layer history for left strategy.")
    parser.add_argument("mode", choices=["backfill", "compare"], help="运行模式")
    parser.add_argument("--start-date", type=str, default=None, help="起始报告日期 YYYY-MM-DD")
    parser.add_argument("--end-date", type=str, default=None, help="结束报告日期 YYYY-MM-DD")
    args = parser.parse_args()

    base_dir = Path(__file__).parent
    if args.mode == "backfill":
        do_backfill(base_dir, start_date=args.start_date, end_date=args.end_date)
    else:
        do_compare(base_dir, start_date=args.start_date, end_date=args.end_date)


if __name__ == "__main__":
    main()
