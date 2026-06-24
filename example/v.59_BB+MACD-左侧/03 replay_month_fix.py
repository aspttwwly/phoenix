# -*- coding: utf-8 -*-
import argparse
import importlib.util
import json
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd


def to_date_str(v):
    try:
        t = pd.to_datetime(v, errors="coerce")
        if pd.isna(t):
            return ""
        return t.strftime("%Y-%m-%d")
    except Exception:
        return ""


def load_daily_module(base_dir: Path):
    script = base_dir / "02 daily_execution v.7.py"
    spec = importlib.util.spec_from_file_location("daily_exec_v7", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_backup(path: Path, tag: str):
    if not path.exists():
        return None
    bak = path.with_name(f"{path.stem}.{tag}{path.suffix}")
    shutil.copy2(path, bak)
    return bak


def load_open_position_dates(path: Path):
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, dict):
        return []

    dates = []
    for info in raw.values():
        if not isinstance(info, dict):
            continue
        stage = float(info.get("stage", 0.0) or 0.0)
        pending_action = str(info.get("pending_action", "")).strip()
        if stage <= 0 and not pending_action:
            continue
        d = to_date_str(info.get("entry_date"))
        if d:
            dates.append(pd.to_datetime(d).date())
    return dates


def main():
    parser = argparse.ArgumentParser(description="Replay and rebuild records for a date range.")
    parser.add_argument("--start-date", required=True, help="回放起点 YYYY-MM-DD (可早于替换起点，用于持仓预热)")
    parser.add_argument("--end-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--replace-start-date", default=None, help="实际覆盖写回起点 YYYY-MM-DD，默认与 start-date 相同")
    parser.add_argument("--tdx-dir", default=None, help="默认 BASE_DIR.parent/TDX")
    args = parser.parse_args()

    base = Path(__file__).parent
    tdx_dir = Path(args.tdx_dir).resolve() if args.tdx_dir else (base.parent / "TDX")
    params_file = base / "PRODUCTION_PARAMS_ACCU.json"
    positions_file = base / "positions.json"
    report_file = base / "左侧策略超跌反弹交易记录.xlsx"
    archive_file = base / "trades_history_archive.csv"
    strategy_dir = base / "Strategy_Data"

    start_date = pd.to_datetime(args.start_date).date()
    end_date = pd.to_datetime(args.end_date).date()
    replace_start_date = pd.to_datetime(args.replace_start_date).date() if args.replace_start_date else start_date
    if end_date < start_date:
        raise SystemExit("end-date 不能早于 start-date")
    if replace_start_date < start_date:
        raise SystemExit("replace-start-date 不能早于 start-date")
    if replace_start_date > end_date:
        raise SystemExit("replace-start-date 不能晚于 end-date")

    if not tdx_dir.exists():
        raise SystemExit(f"TDX目录不存在: {tdx_dir}")
    if not params_file.exists():
        raise SystemExit(f"参数文件不存在: {params_file}")

    open_dates = load_open_position_dates(positions_file)
    if open_dates:
        warmup_start = min(open_dates)
        if warmup_start < start_date:
            print(f"[Replay] 检测到跨窗持仓，回放起点从 {start_date} 扩展到 {warmup_start}")
            start_date = warmup_start

    mod = load_daily_module(base)

    tag = datetime.now().strftime("bak_%Y%m%d_%H%M%S")
    bak_pos = make_backup(positions_file, tag)
    bak_rep = make_backup(report_file, tag)
    bak_arc = make_backup(archive_file, tag)
    print(f"[Backup] positions={bak_pos}")
    print(f"[Backup] report={bak_rep}")
    print(f"[Backup] archive={bak_arc}")

    work = base / ".replay_tmp"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    tmp_pos = work / "positions.json"
    tmp_pos.write_text("{}", encoding="utf-8")
    tmp_report = work / "report.xlsx"
    tmp_strategy = work / "Strategy_Data"
    tmp_strategy.mkdir(parents=True, exist_ok=True)

    mgr = mod.TradeManager(tdx_dir, params_file, tmp_pos, tmp_report, tmp_strategy, run_date=str(start_date))
    mgr.current_positions_state = {}

    # 预载行情
    raw_params = json.loads(params_file.read_text(encoding="utf-8"))
    all_symbols = sorted({str(x.get("symbol", "")).strip() for x in raw_params if isinstance(x, dict) and x.get("symbol")})
    data_map = {}
    for s in all_symbols:
        p = tdx_dir / f"{s}.xlsx"
        if not p.exists():
            continue
        df = mod.load_data(p)
        if len(df) >= 50:
            data_map[s] = df

    if not data_map:
        raise SystemExit("TDX目录没有可用行情文件(>=50行)")

    # 交易日序列（仅用已有行情日）
    dset = set()
    for df in data_map.values():
        ds = pd.to_datetime(df["date"]).dt.date
        for d in ds:
            if start_date <= d <= end_date:
                dset.add(d)
    trade_days = sorted(dset)
    if not trade_days:
        raise SystemExit("给定区间内没有可回放交易日")
    print(f"[Replay] symbols={len(data_map)} trade_days={len(trade_days)} ({trade_days[0]} ~ {trade_days[-1]})")
    print(f"[Replay] replace range: {replace_start_date} ~ {end_date}")

    pos_rows_all = []
    ord_rows_all = []

    for d in trade_days:
        mgr.set_run_date(str(d))
        mgr.params_map = mgr._load_params()
        mgr.orders = []
        mgr._order_keys = set()
        mgr.dashboard_rows = []
        mgr.report_rows_pos = []

        for s in sorted(mgr.params_map.keys()):
            df_full = data_map.get(s)
            if df_full is None:
                continue
            sub = df_full[df_full["date"].dt.date <= d]
            if len(sub) < 50:
                continue
            params = mgr.params_map.get(s, {}).get("next_month_params", {})
            if not params:
                continue
            mgr.run_backtest_open_mode(s, sub.copy(), params)

        today_str = d.strftime("%Y-%m-%d")

        if mgr.report_rows_pos:
            df_pos = pd.DataFrame(mgr.report_rows_pos)
            pos_rows_all.append(df_pos)
        else:
            pos_rows_all.append(pd.DataFrame([{"报告日期": today_str, "代码": "无", "状态": "无持仓"}]))

        if mgr.orders:
            df_ord = pd.DataFrame(mgr.orders)
            ord_rows_all.append(df_ord)
        else:
            ord_rows_all.append(pd.DataFrame([{"报告日期": today_str, "代码": "无", "动作": "无操作"}]))

        tmp_pos.write_text(json.dumps(mgr.current_positions_state, ensure_ascii=False, indent=2), encoding="utf-8")

    replay_pos_df = pd.concat(pos_rows_all, ignore_index=True) if pos_rows_all else pd.DataFrame()
    replay_ord_df = pd.concat(ord_rows_all, ignore_index=True) if ord_rows_all else pd.DataFrame()
    replay_arc_df = pd.read_csv(work / "trades_history_archive.csv", encoding="utf-8-sig") if (work / "trades_history_archive.csv").exists() else pd.DataFrame()

    if not replay_pos_df.empty and "报告日期" in replay_pos_df.columns:
        dd = pd.to_datetime(replay_pos_df["报告日期"], errors="coerce").dt.date
        replay_pos_df = replay_pos_df[(dd >= replace_start_date) & (dd <= end_date)].copy()
    if not replay_ord_df.empty and "报告日期" in replay_ord_df.columns:
        dd = pd.to_datetime(replay_ord_df["报告日期"], errors="coerce").dt.date
        replay_ord_df = replay_ord_df[(dd >= replace_start_date) & (dd <= end_date)].copy()

    # 覆盖更新报告：仅替换区间内日期
    old_pos_df = pd.DataFrame()
    old_ord_df = pd.DataFrame()
    if report_file.exists():
        xls = pd.ExcelFile(report_file, engine="openpyxl")
        if "持仓记录" in xls.sheet_names:
            old_pos_df = pd.read_excel(xls, "持仓记录")
        if "每日指令" in xls.sheet_names:
            old_ord_df = pd.read_excel(xls, "每日指令")

    def keep_outside(df, date_col):
        if df is None or df.empty or date_col not in df.columns:
            return df if df is not None else pd.DataFrame()
        d = pd.to_datetime(df[date_col], errors="coerce").dt.date
        return df[(d < replace_start_date) | (d > end_date)].copy()

    pos_out = keep_outside(old_pos_df, "报告日期")
    ord_out = keep_outside(old_ord_df, "报告日期")
    pos_new = pd.concat([pos_out, replay_pos_df], ignore_index=True)
    ord_new = pd.concat([ord_out, replay_ord_df], ignore_index=True)

    if "报告日期" in pos_new.columns:
        pos_new["_d"] = pd.to_datetime(pos_new["报告日期"], errors="coerce")
        pos_new = pos_new.sort_values(["_d", "代码"], ascending=[False, True]).drop(columns=["_d"])
    if "报告日期" in ord_new.columns:
        ord_new["_d"] = pd.to_datetime(ord_new["报告日期"], errors="coerce")
        ord_new = ord_new.sort_values(["_d", "代码"], ascending=[False, True]).drop(columns=["_d"])

    with pd.ExcelWriter(report_file, engine="openpyxl") as writer:
        pos_new.to_excel(writer, sheet_name="持仓记录", index=False)
        ord_new.to_excel(writer, sheet_name="每日指令", index=False)

    # 覆盖更新归档：仅替换区间内 exit_date
    old_arc_df = pd.DataFrame()
    if archive_file.exists():
        old_arc_df = pd.read_csv(archive_file, encoding="utf-8-sig")
    if not old_arc_df.empty and "exit_date" in old_arc_df.columns:
        ex = pd.to_datetime(old_arc_df["exit_date"], errors="coerce").dt.date
        old_arc_df = old_arc_df[(ex < replace_start_date) | (ex > end_date)].copy()
    if not replay_arc_df.empty and "exit_date" in replay_arc_df.columns:
        replay_arc_df = replay_arc_df[
            (pd.to_datetime(replay_arc_df["exit_date"], errors="coerce").dt.date >= replace_start_date)
            & (pd.to_datetime(replay_arc_df["exit_date"], errors="coerce").dt.date <= end_date)
        ].copy()
    arc_new = pd.concat([old_arc_df, replay_arc_df], ignore_index=True)
    if not arc_new.empty:
        key_cols = [c for c in ["symbol", "entry_date", "exit_date", "reason"] if c in arc_new.columns]
        if key_cols:
            arc_new = arc_new.drop_duplicates(subset=key_cols, keep="last")
        if "exit_date" in arc_new.columns:
            arc_new["_d"] = pd.to_datetime(arc_new["exit_date"], errors="coerce")
            arc_new = arc_new.sort_values(["_d", "symbol"], ascending=[True, True]).drop(columns=["_d"])
    arc_new.to_csv(archive_file, index=False, encoding="utf-8-sig")

    # positions 同步为回放末日状态：对有行情覆盖的symbol替换，其他symbol保留原值
    final_replay_pos = json.loads(tmp_pos.read_text(encoding="utf-8")) if tmp_pos.exists() else {}
    cur_pos = json.loads(positions_file.read_text(encoding="utf-8")) if positions_file.exists() else {}
    replay_symbols = set(data_map.keys())
    merged_pos = {k: v for k, v in cur_pos.items() if k not in replay_symbols}
    for k, v in final_replay_pos.items():
        merged_pos[k] = v
    positions_file.write_text(json.dumps(merged_pos, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[Done] report updated: {report_file}")
    print(f"[Done] archive updated: {archive_file}")
    print(f"[Done] positions updated: {positions_file} ({len(merged_pos)} symbols)")
    print(f"[Done] replay archive rows in range: {len(replay_arc_df)}")


if __name__ == "__main__":
    main()
