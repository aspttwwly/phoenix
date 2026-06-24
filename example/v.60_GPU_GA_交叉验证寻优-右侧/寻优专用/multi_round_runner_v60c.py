# -*- coding: utf-8 -*-
"""
multi_round_runner.py

自动多轮运行：
- 一次输入：回测起止月份数 / 优化目标 / 是否保留完整运行过程
- 按轮次 round1, round2, ... 归档输出文件
- 利用主脚本的 PIPE_* 环境变量，避免重复交互
"""

import os
import sys
import time
import shutil
from pathlib import Path
import subprocess
import pandas as pd

# === 配置区 ===

# 你的寻优主脚本文件名（确保和文件名完全一致）
MAIN_SCRIPT = "v.62_MA_VWAP_ATR_NSGA2_GP.py"

BASE_ROUND = 1

DATE_COL_CANDIDATES = {"date", "日期", "时间", "交易日期", "Date"}

def force_remove_path(path: Path):
    """强制删除文件/目录（存在才删）。"""
    if not path.exists():
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)

def force_move(src: Path, dst: Path):
    """移动时若目标已存在则先删除，确保覆盖。"""
    force_remove_path(dst)
    shutil.move(str(src), str(dst))

def move_pattern_files(src_dir: Path, dst_dir: Path, patterns):
    """按通配符把文件从 src_dir 移到 dst_dir。"""
    for pattern in patterns:
        for p in src_dir.glob(pattern):
            if p.is_file():
                print(f"  移动 {p.name} -> {dst_dir.name}/")
                force_move(p, dst_dir / p.name)

def infer_data_date_bounds(src_dir: Path):
    """扫描数据文件，推断全体样本的最早/最晚交易日。"""
    xlsx_files = [
        p for p in src_dir.glob("*.xlsx")
        if not any(k in p.name for k in ['_最佳交易记录', '_策略数据', '_best_trades', '年度收益', '建仓资金汇总'])
    ]

    min_date = None
    max_date = None

    for p in xlsx_files:
        try:
            df = pd.read_excel(p, engine="openpyxl")
        except Exception:
            continue

        date_col = None
        for c in df.columns:
            cs = str(c).strip()
            if cs in DATE_COL_CANDIDATES or cs.lower() in {x.lower() for x in DATE_COL_CANDIDATES}:
                date_col = c
                break
        if date_col is None:
            continue

        ds = pd.to_datetime(df[date_col], errors="coerce").dropna()
        if ds.empty:
            continue

        cur_min = ds.min().date()
        cur_max = ds.max().date()
        min_date = cur_min if min_date is None else min(min_date, cur_min)
        max_date = cur_max if max_date is None else max(max_date, cur_max)

    return min_date, max_date

def month_offset_to_date(anchor_date, offset_months: int):
    """以 anchor_date 为基准，向前倒推 offset_months 个月。"""
    return (pd.Timestamp(anchor_date) - pd.DateOffset(months=offset_months)).date()

def read_month_offset(prompt: str, default):
    """读取非负整数月份偏移；空值返回 default。"""
    while True:
        raw = input(prompt).strip()
        if raw == "":
            return default
        if raw.isdigit():
            return int(raw)
        print("请输入大于等于 0 的整数月份数。")

def resolve_backtest_dates_by_months(src_dir: Path):
    """按月份偏移生成主脚本需要的 YYYY-MM-DD 起止日期。"""
    data_start, data_end = infer_data_date_bounds(src_dir)
    if data_start is None or data_end is None:
        raise RuntimeError("未能从数据文件推断回测日期范围，无法按月份数自动生成回测区间。")

    print(f"可用数据日期范围: {data_start.strftime('%Y-%m-%d')} ~ {data_end.strftime('%Y-%m-%d')}")
    print("月份数规则: 以数据最晚日期为基准向前倒推；结束月份数默认 0，表示数据最晚日期。")

    while True:
        start_offset = read_month_offset("回测起始距数据最晚日期的月份数（空=按数据最早）: ", None)
        end_offset = read_month_offset("回测结束距数据最晚日期的月份数（空=0，即数据最晚）: ", 0)

        if start_offset is not None and start_offset < end_offset:
            print("起始月份数必须大于等于结束月份数，请重新输入。")
            continue

        end_candidate = month_offset_to_date(data_end, end_offset)
        if end_candidate < data_start:
            print("结束月份数超出可用数据范围，请重新输入。")
            continue

        if start_offset is None:
            start_candidate = data_start
        else:
            start_candidate = month_offset_to_date(data_end, start_offset)
            if start_candidate < data_start:
                print(f"起始月份数超出可用数据范围，自动使用数据最早日期: {data_start.strftime('%Y-%m-%d')}")
                start_candidate = data_start

        if start_candidate > end_candidate:
            print("换算后的起始日期晚于结束日期，请重新输入。")
            continue

        start_date = start_candidate.strftime("%Y-%m-%d")
        end_date = end_candidate.strftime("%Y-%m-%d")
        print(f"本次回测区间: {start_date} ~ {end_date}")
        return start_date, end_date

def run_one_round(round_index: int,
                  start_date: str,
                  end_date: str,
                  opt_mode: int,
                  keep_full: bool):
    """
    执行主寻优脚本一轮，并把结果文件归档到 roundX 目录。
    """
    cwd = Path(__file__).resolve().parent
    main_script = cwd / MAIN_SCRIPT

    round_name = f"round{round_index}"
    print(f"\n==== 开始第 {round_index} 轮（{round_name}）====")

    # --- 1. 准备环境变量，驱动主脚本进入 AUTO 模式 ---
    env = os.environ.copy()
    env["PIPE_AUTO"] = "1"                 # 关键：开启 AUTO 模式，主脚本不再交互问问题
    env["OPT_MODE"] = str(opt_mode)        # 主脚本实际读取 OPT_MODE
    env["PIPE_OPT_MODE"] = str(opt_mode)   # 保留兼容字段
    env["PIPE_KEEP_FULL"] = "1" if keep_full else "0"

    if start_date:
        env["PIPE_START"] = start_date
    if end_date:
        env["PIPE_END"] = end_date

    # 可选：让日志实时刷出，避免缓冲
    env.setdefault("PYTHONUNBUFFERED", "1")

    # --- 2. 跑主脚本 ---
    t0 = time.time()
    try:
        subprocess.run(
            [sys.executable, main_script.as_posix()],
            cwd=cwd,
            env=env,
            check=True
        )
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] 第 {round_index} 轮执行失败，返回码 {e.returncode}")
        raise

    t1 = time.time()
    print(f"第 {round_index} 轮运行完成，用时 {t1 - t0:.1f} 秒，开始整理文件...")

    # --- 3. 当前目录下的结果文件 -> roundX/ ---
    round_dir = cwd / round_name
    force_remove_path(round_dir)  # 要求“全部覆盖”，先清空同名轮次目录
    round_dir.mkdir(exist_ok=True)

    # 这里按文件名特征归档（兼容 .csv / .xlsx）
    patterns = [
        "*_策略数据.*",        # 每个标的的策略数据
        "*_最佳交易记录.*",    # 每个标的的最佳交易记录
        "forecast_tracking.*",    # 追踪预测表现
        "年度收益.*",            # 年度收益汇总
    ]
    move_pattern_files(cwd, round_dir, patterns)

    # --- 4. 处理 run_artifacts/ 和 history_logs/ ---
    arti_root = cwd / "run_artifacts"
    hist_root = cwd / "history_logs"

    # 主脚本已经在内部完成“删除不必要的中间过程”后退出，
    if arti_root.exists():
        arti_round = arti_root / round_name
        force_remove_path(arti_round)
        arti_round.mkdir(exist_ok=True)
        for item in list(arti_root.iterdir()):
            if item.name.startswith("round"):
                continue
            force_move(item, arti_round / item.name)

    if hist_root.exists():
        hist_round = hist_root / round_name
        force_remove_path(hist_round)
        hist_round.mkdir(exist_ok=True)
        for item in list(hist_root.iterdir()):
            if item.name.startswith("round"):
                continue
            force_move(item, hist_round / item.name)

    print(f"第 {round_index} 轮文件整理完成。\n")


def main():
    cwd = Path(__file__).resolve().parent
    print(f"工作目录: {cwd}")

    # 一次性输入回测区间（用月份数替代手工日期）
    start_date, end_date = resolve_backtest_dates_by_months(cwd)

    # 一次性选择优化目标
    while True:
        opt_str = input("优化目标 1=最大收益, 2=最小最大回撤（默认 1）: ").strip()
        if opt_str in ("", "1", "2"):
            opt_mode = int(opt_str or "1")
            break
        print("请输入 1 或 2。")

    # 一次性选择是否保留完整运行过程（对应主脚本那句 Y/N）
    keep_str = input("是否保留完整运行过程? (Y/N，默认 N 相当于每轮都选 N): ").strip().lower()
    keep_full = (keep_str == "y")

    # 本批次要跑几轮
    while True:
        rounds_str = input("本次要运行几轮？请输入数字: ").strip()
        if rounds_str.isdigit() and int(rounds_str) > 0:
            total_rounds = int(rounds_str)
            break
        print("请输入一个大于 0 的整数。")

    # 逐轮执行
    for k in range(total_rounds):
        round_index = BASE_ROUND + k
        run_one_round(round_index, start_date, end_date, opt_mode, keep_full)

    print("=== 全部轮次已完成 ===")


if __name__ == "__main__":
    main()
