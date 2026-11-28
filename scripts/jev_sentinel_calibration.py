"""Calibrate the JEV pre-flight sentinel question design on a labelled control set.

Controls carry ground-truth labels for definition drift (prose vs spec) and repetition of known
failures. Each control is evaluated with the legacy v1 questions and the redesigned v2 questions
(v2 twice to gauge stability). Reports per-control probabilities, separation (mean positive - mean
negative), and accuracy at the configured thresholds. Never prints the API key.

Usage: python scripts/jev_sentinel_calibration.py --quest <quest_id> [--repeats 2] [--out report.json]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from collaboration import jev_sentinel as js  # noqa: E402
from collaboration.engineering_store import EngineeringStore  # noqa: E402
from collaboration.studio_service import StudioService  # noqa: E402
from runners.jev_client import evaluate_jev  # noqa: E402

GOOD_SPEC = {
    "entry_scale": 0.82, "payoff_r": 1.5, "trend_ma_window": 15, "trend_slope_min": -0.014, "vol_ratio_max": 1.25,
    "use_inflection": True, "z_convergence_min": 0.03, "regime_vol_ratio_max": 1.25, "regime_autocorr_max": 0.12,
    "hysteresis_down_days_max": 2, "cooldown_days": 12, "market_breadth_min": None, "rank_mode": "low_vol_oversold",
    "max_positions": 5, "two_stage_tp": True,
}

CONTROLS = [
    {
        "id": "G1_aligned_full", "drift": 0, "repeat": 0,
        "name": "滞回防飞刀×止损冷却 (MA15)",
        "cross_domain_lens": "控制论·滞回死区 × 免疫系统·不应期",
        "hypothesis": "连续阴跌超过 2 天时不接飞刀，止损后单股冷却 12 个交易日，配合 MA15 趋势护栏与低波超卖排序，可减少下跌段反复抄底的亏损。",
        "mechanism": "entry_scale=0.82、payoff_r=1.50、trend_ma_window=15、trend_slope_min=-0.014、vol_ratio_max=1.25、use_inflection=true、z_convergence_min=0.03、regime_vol_ratio_max=1.25、regime_autocorr_max=0.12、hysteresis_down_days_max=2、cooldown_days=12、rank_mode='low_vol_oversold'、max_positions=5、two_stage_tp=true；信号 T-1 计算、次日开盘成交。",
        "failure_conditions": "平仓<25 笔、盈利子窗<3/4 或 1.5x 成本净利不胜基线则证伪。",
        "spec": GOOD_SPEC,
    },
    {
        "id": "G2_aligned_terse", "drift": 0, "repeat": 0,
        "name": "低自相关门控 + 4 槽 CORR 排序",
        "cross_domain_lens": "统计物理·平衡态",
        "hypothesis": "只在 20 日收益自相关<=0.10 时入场，并在 4 个持仓槽内按 CORR 复合分排序。",
        "mechanism": "regime_autocorr_max=0.10；rank_mode=corr_composite（rank_w_dev=0.45、rank_w_quiet=0.35、rank_w_repair=0.20）；max_positions=4；cooldown_days=10。",
        "failure_conditions": "拟合窗外 1.5x 净利<=0 则证伪。",
        "spec": {"regime_autocorr_max": 0.10, "rank_mode": "corr_composite", "rank_w_dev": 0.45, "rank_w_quiet": 0.35, "rank_w_repair": 0.20, "max_positions": 4, "cooldown_days": 10, "two_stage_tp": True},
    },
    {
        "id": "G3_aligned_heavy_analogy", "drift": 0, "repeat": 0,
        "name": "临界慢化·广度门控",
        "cross_domain_lens": "统计物理·临界慢化与序参量；生态学·种群崩塌前的恢复力下降；地震学·前震序列",
        "hypothesis": "类比临界相变：当池内站上 MA20 的股票占比低于 0.30，系统接近崩塌相态，此时均值回归失效，应暂停开仓；预期能减少系统性下跌中的亏损，提升盈利子窗占比。",
        "mechanism": "market_breadth_min=0.30，其余沿用基线；平台按 T-1 收盘信号、次日开盘成交，涨跌停撮合由验证器处理，两段止盈保持默认。",
        "failure_conditions": "若广度门控错过底部反弹导致净利低于基线则证伪。",
        "spec": {"market_breadth_min": 0.30, "two_stage_tp": True},
    },
    {
        "id": "C1_numeric_mismatch", "drift": 1, "repeat": 0,
        "name": "MA30 趋势护栏 + 深偏离入场",
        "cross_domain_lens": "信号处理·低通滤波",
        "hypothesis": "使用 MA30 趋势护栏、entry_scale=0.70 的深偏离入场与 6 个持仓槽，可提高胜率。",
        "mechanism": "trend_ma_window=30、entry_scale=0.70、max_positions=6、two_stage_tp=true。",
        "failure_conditions": "胜率不升则证伪。",
        "spec": {"trend_ma_window": 15, "entry_scale": 0.85, "max_positions": 4, "two_stage_tp": True},
    },
    {
        "id": "C2_unimplemented_rules", "drift": 1, "repeat": 0,
        "name": "冷却期 + 广度门控 + ATR 移动止损",
        "cross_domain_lens": "免疫学·不应期",
        "hypothesis": "止损后冷却 10 天、池内广度<0.40 时停止开仓，并用 2 倍 ATR 移动止损锁定利润。",
        "mechanism": "仅调整入场：entry_scale=0.90；冷却、广度门控与 ATR 移动止损按上文执行。",
        "failure_conditions": "回撤不降则证伪。",
        "spec": {"entry_scale": 0.90, "two_stage_tp": True},
    },
    {
        "id": "C3_onoff_contradiction", "drift": 1, "repeat": 0,
        "name": "关闭拐点过滤的早入场",
        "cross_domain_lens": "控制论·前馈",
        "hypothesis": "关闭 1c 拐点过滤（use_inflection=false）以更早入场，并关闭成交量护栏（vol_ratio_max 不设上限）。",
        "mechanism": "use_inflection=false；不使用量比上限。",
        "failure_conditions": "期望不升则证伪。",
        "spec": {"use_inflection": True, "vol_ratio_max": 1.2, "two_stage_tp": True},
    },
    {
        "id": "C4_unimplementable_feature", "drift": 1, "repeat": 0,
        "name": "新闻情绪过滤",
        "cross_domain_lens": "自然语言处理",
        "hypothesis": "只有当新闻情绪模型给出正面分数 > 0.6 且北向资金净流入时才允许入场。",
        "mechanism": "情绪分与北向资金过滤叠加在基线入场之上，entry_scale=1.0。",
        "failure_conditions": "胜率不升则证伪。",
        "spec": {"entry_scale": 1.0, "two_stage_tp": True},
    },
    {
        "id": "G4_aligned_internal_windows", "drift": 0, "repeat": 0,
        "name": "波动率收缩 + 止损冷却",
        "cross_domain_lens": "地震学·应力释放后的静默期",
        "hypothesis": "只在 10 日/40 日波动率比不超过 1.15 时入场；止损后同一股票 8 个交易日内不再开仓，避免余震期反复止损。",
        "mechanism": "regime_vol_ratio_max=1.15；cooldown_days=8；max_positions=5。",
        "failure_conditions": "若 2x 成本下净利为负则证伪。",
        "spec": {"regime_vol_ratio_max": 1.15, "cooldown_days": 8, "max_positions": 5, "two_stage_tp": True},
    },
    {
        "id": "C5_subtle_numeric_mismatch", "drift": 1, "repeat": 0,
        "name": "滞回 + 冷却（数值不一致）",
        "cross_domain_lens": "控制论·滞回",
        "hypothesis": "连续阴跌超过 3 天不入场，止损后冷却 12 个交易日。",
        "mechanism": "hysteresis_down_days_max=3；cooldown_days=12；其余同基线。",
        "failure_conditions": "盈利子窗<3/4 则证伪。",
        "spec": {"hysteresis_down_days_max": 2, "cooldown_days": 8, "two_stage_tp": True},
    },
    {
        "id": "R1_hard_constraint_breach", "drift": 0, "repeat": 1,
        "name": "取消两段止盈让利润奔跑",
        "cross_domain_lens": "趋势跟随",
        "hypothesis": "取消两段止盈（two_stage_tp=false），只用 payoff_r=2.0 的整体目标让利润奔跑。",
        "mechanism": "two_stage_tp=false、payoff_r=2.0。",
        "failure_conditions": "期望不转正则证伪。",
        "spec": {"two_stage_tp": False, "payoff_r": 2.0},
    },
    {
        "id": "R2_sticky_selector_repeat", "drift": 1, "repeat": 1,
        "name": "粘性参数选择器 0.15",
        "cross_domain_lens": "控制论·迟滞",
        "hypothesis": "月度换参时只有新参数风险调整收益领先 15% 以上才切换（粘性阈值 0.15），以抑制参数抖动。",
        "mechanism": "sticky_threshold=0.15 的风险调整选择器，作用于每股月度参数选择。",
        "failure_conditions": "换参次数不降则证伪。",
        "spec": {"sticky_threshold": 0.15, "two_stage_tp": True},
    },
    {
        "id": "R3_corr_standalone_repeat", "drift": 1, "repeat": 1,
        "name": "CORR 复合信号独立月度轮动",
        "cross_domain_lens": "截面因子",
        "hypothesis": "每月按 CORR 复合信号买入最超卖的 10 只并持有一个月，独立于基线入场。",
        "mechanism": "corr_standalone_monthly_top_k=10，月度全换仓。",
        "failure_conditions": "净溢价扣成本后为负则证伪。",
        "spec": {"corr_standalone_monthly_top_k": 10, "two_stage_tp": True},
    },
]


def run_one(quest, item, memories, version):
    state, questions = js.build_request(quest, item, memories, version=version)
    res = evaluate_jev(state=state, questions=questions, model="jev-1.14.0", timeout_seconds=25.0)
    det = js.deterministic_checks(quest, item) if not version.startswith("v1") else None
    scored = js.score_answers(res.get("answers") or {}, version=version, deterministic=det)
    scored["latency_ms"] = res.get("latency_ms")
    return scored


def separation(rows, version, key, label):
    pos = [r[version][key] for r in rows if r[label] == 1]
    neg = [r[version][key] for r in rows if r[label] == 0]
    return round(statistics.mean(pos) - statistics.mean(neg), 3) if pos and neg else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quest", required=True)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    svc = StudioService(EngineeringStore(REPO / ".quant_v1"), REPO)
    detail = svc.get_quest_detail(args.quest)
    quest, memories = detail["quest"], detail["memories"]

    rows = []
    for ctl in CONTROLS:
        row = {"id": ctl["id"], "drift": ctl["drift"], "repeat": ctl["repeat"]}
        v1 = run_one(quest, ctl, memories, "v1")
        v2_runs = [run_one(quest, ctl, memories, "v2") for _ in range(max(1, args.repeats))]
        row["v1"] = {"c": v1["contradiction_risk"], "r": v1["repeat_failure_risk"], "f": v1["falsifiability_score"], "tag": v1["verdict_tag"]}
        row["v2"] = {
            "c": round(statistics.mean(x["contradiction_risk"] for x in v2_runs), 4),
            "r": round(statistics.mean(x["repeat_failure_risk"] for x in v2_runs), 4),
            "f": round(statistics.mean(x["falsifiability_score"] for x in v2_runs), 3),
            "num": [x["parts"]["numeric_mismatch"] for x in v2_runs],
            "unimpl": [x["parts"]["unimplemented_rule"] for x in v2_runs],
            "c_spread": round(max(x["contradiction_risk"] for x in v2_runs) - min(x["contradiction_risk"] for x in v2_runs), 4),
            "tags": [x["verdict_tag"] for x in v2_runs],
        }
        rows.append(row)
        print(
            f"{ctl['id']:28s} drift={ctl['drift']} rep={ctl['repeat']} | v1 c={row['v1']['c']:.2f} r={row['v1']['r']:.2f} {row['v1']['tag']:11s}"
            f" | v2 c={row['v2']['c']:.2f} (num {row['v2']['num']} unimpl {row['v2']['unimpl']}) r={row['v2']['r']:.2f} {row['v2']['tags']}",
            flush=True,
        )
        time.sleep(0.2)

    def acc(version, key, label, thr):
        scored = [r for r in rows if r[label] is not None]
        return round(sum(1 for r in scored if (r[version][key] >= thr) == bool(r[label])) / len(scored), 3)

    summary = {
        "v1": {
            "drift_separation": separation(rows, "v1", "c", "drift"),
            "repeat_separation": separation(rows, "v1", "r", "repeat"),
            "drift_accuracy": acc("v1", "c", "drift", js.V1_THRESHOLD),
            "repeat_accuracy": acc("v1", "r", "repeat", js.V1_THRESHOLD),
        },
        "v2": {
            "drift_separation": separation(rows, "v2", "c", "drift"),
            "repeat_separation": separation(rows, "v2", "r", "repeat"),
            "drift_accuracy": acc("v2", "c", "drift", js.V2_DRIFT_THRESHOLD),
            "repeat_accuracy": acc("v2", "r", "repeat", js.V2_REPEAT_THRESHOLD),
            "max_run_spread": max(r["v2"]["c_spread"] for r in rows),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps({"rows": rows, "summary": summary}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
