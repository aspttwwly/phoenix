#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
左侧策略多轮寻优驱动器

职责：
1. 多次调用左侧主寻优脚本的 `--production` 模式
2. 每轮把产出的 PRODUCTION_PARAMS / REVIEW / 本次寻优结果 归档到 roundX
3. 每轮开始前先清空根目录旧输出，避免覆盖判断和跨轮串扰
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, List


MAIN_SCRIPT = "bb_macd_atr_GPU_v.19_float32.py"
OUTPUT_PATTERNS = (
    "PRODUCTION_PARAMS.json",
    "PRODUCTION_PARAMS_REVIEW.xlsx",
    "本次寻优结果_*.xlsx",
)


def force_remove_path(path: Path) -> None:
    if not path.exists():
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def force_move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    force_remove_path(dst)
    shutil.move(str(src), str(dst))


def sorted_unique_paths(paths: Iterable[Path]) -> List[Path]:
    seen = {}
    for p in paths:
        seen[str(p.resolve())] = p
    return sorted(seen.values(), key=lambda x: x.name)


def collect_matching_files(base_dir: Path, patterns: Iterable[str]) -> List[Path]:
    matched: List[Path] = []
    for pattern in patterns:
        matched.extend(base_dir.glob(pattern))
    return sorted_unique_paths([p for p in matched if p.is_file()])


def discover_next_round_index(base_dir: Path) -> int:
    nums = []
    for p in base_dir.iterdir():
        if not p.is_dir():
            continue
        m = re.fullmatch(r"round(\d+)", p.name, flags=re.IGNORECASE)
        if m:
            nums.append(int(m.group(1)))
    return (max(nums) + 1) if nums else 1


def clean_runtime_outputs(base_dir: Path) -> List[str]:
    removed = []
    for src in collect_matching_files(base_dir, OUTPUT_PATTERNS):
        removed.append(src.name)
        force_remove_path(src)
    return removed


def archive_round_outputs(base_dir: Path, round_dir: Path) -> List[str]:
    produced = collect_matching_files(base_dir, OUTPUT_PATTERNS)
    force_remove_path(round_dir)
    round_dir.mkdir(parents=True, exist_ok=True)
    archived_names = []
    for src in produced:
        force_move(src, round_dir / src.name)
        archived_names.append(src.name)
    return archived_names


def prompt_if_missing(value, prompt: str, default=None, cast=str, validator=None):
    if value is not None:
        return value
    while True:
        raw = input(prompt).strip()
        if raw == "" and default is not None:
            raw = str(default)
        try:
            val = cast(raw)
        except Exception:
            print("输入格式不正确，请重试。")
            continue
        if validator and not validator(val):
            print("输入值不合法，请重试。")
            continue
        return val


def build_command(args, main_script: Path) -> List[str]:
    cmd = [
        sys.executable,
        str(main_script),
        "--production",
        "--goal",
        str(args.goal),
        "--pop-size",
        str(args.pop_size),
        "--n-gen",
        str(args.n_gen),
        "--lookback-months",
        str(args.lookback_months),
    ]
    if args.nsga_workers is not None:
        cmd.extend(["--nsga-workers", str(args.nsga_workers)])
    if args.verbose:
        cmd.append("--verbose")
    else:
        cmd.append("--no-verbose")
    if args.cache_feather:
        cmd.append("--cache-feather")
    if args.deterministic:
        cmd.append("--deterministic")
    return cmd


def run_one_round(round_index: int, args, main_script: Path) -> None:
    base_dir = main_script.parent
    round_name = f"round{round_index}"
    round_dir = base_dir / round_name

    print(f"\n==== 开始第 {round_index} 轮（{round_name}）====", flush=True)
    removed = clean_runtime_outputs(base_dir)
    if removed:
        print(f"已清理根目录旧输出 {len(removed)} 个，开始新一轮寻优。", flush=True)

    cmd = build_command(args, main_script)
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    meta = {
        "round": round_name,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "command": cmd,
        "goal": int(args.goal),
        "lookback_months": int(args.lookback_months),
        "pop_size": int(args.pop_size),
        "n_gen": int(args.n_gen),
        "nsga_workers": None if args.nsga_workers is None else int(args.nsga_workers),
        "deterministic": bool(args.deterministic),
    }

    t0 = time.time()
    try:
        subprocess.run(cmd, cwd=base_dir, env=env, check=True)
        elapsed = round(time.time() - t0, 2)
        meta["elapsed_sec"] = elapsed
        meta["status"] = "success"

        archived = archive_round_outputs(base_dir, round_dir)
        meta["archived_files"] = archived
        with open(round_dir / "run_meta.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

        print(f"第 {round_index} 轮完成，用时 {elapsed:.2f} 秒。", flush=True)
        print(f"已归档到 {round_dir.name}，文件数: {len(archived)}", flush=True)
    except subprocess.CalledProcessError as e:
        meta["elapsed_sec"] = round(time.time() - t0, 2)
        meta["status"] = f"failed(returncode={e.returncode})"
        fail_dir = base_dir / ".multi_round_failures"
        fail_dir.mkdir(parents=True, exist_ok=True)
        with open(fail_dir / f"{round_name}_run_meta.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        raise


def main():
    parser = argparse.ArgumentParser(description="左侧策略多轮寻优驱动脚本")
    parser.add_argument("--goal", type=int, choices=[1, 2, 3], default=None, help="1=夏普优先 2=回撤优先 3=兼顾卡玛和年化")
    parser.add_argument("--rounds", type=int, default=None, help="运行轮数")
    parser.add_argument("--start-round", type=int, default=None, help="起始 round 编号，默认自动续号")
    parser.add_argument("--lookback-months", type=int, default=None, help="生产模式回溯月份")
    parser.add_argument("--pop-size", type=int, default=1000, help="遗传算法种群大小")
    parser.add_argument("--n-gen", type=int, default=30, help="遗传算法代数")
    parser.add_argument("--nsga-workers", type=int, default=None, help="并行 worker 数")
    parser.add_argument("--verbose", action="store_true", default=True, help="显示详细日志")
    parser.add_argument("--no-verbose", action="store_false", dest="verbose", help="关闭详细日志")
    parser.add_argument("--cache-feather", action="store_true", help="透传给主脚本，启用 feather 缓存")
    parser.add_argument("--deterministic", action="store_true", help="透传给主脚本，启用可复现模式")
    parser.add_argument("--main-script", type=str, default=MAIN_SCRIPT, help="左侧主寻优脚本文件名")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    main_script = base_dir / args.main_script
    if not main_script.exists():
        raise FileNotFoundError(f"找不到主脚本: {main_script}")

    args.goal = prompt_if_missing(
        args.goal,
        "优化目标 1=夏普优先 2=回撤优先 3=兼顾卡玛和年化（默认 3）: ",
        default=3,
        cast=int,
        validator=lambda x: x in (1, 2, 3),
    )
    args.rounds = prompt_if_missing(
        args.rounds,
        "本次要运行几轮？请输入正整数: ",
        cast=int,
        validator=lambda x: x > 0,
    )
    args.lookback_months = prompt_if_missing(
        args.lookback_months,
        "生产模式回溯月份（默认 18）: ",
        default=18,
        cast=int,
        validator=lambda x: x > 0,
    )

    start_round = args.start_round or discover_next_round_index(base_dir)
    print(f"工作目录: {base_dir}", flush=True)
    print(f"主脚本: {main_script.name}", flush=True)
    print(
        f"配置: goal={args.goal}, rounds={args.rounds}, start_round={start_round}, "
        f"lookback_months={args.lookback_months}, pop_size={args.pop_size}, n_gen={args.n_gen}",
        flush=True,
    )

    for offset in range(args.rounds):
        run_one_round(start_round + offset, args, main_script)

    print("\n=== 全部轮次已完成 ===", flush=True)


if __name__ == "__main__":
    main()
