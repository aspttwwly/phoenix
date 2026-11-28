"""Robustness audit for OSC Studio candidates (parameter plateau, cost stress, leave-one-symbol-out, bootstrap).

Runs on two windows of the extended 13-symbol dataset (strictly <= 2026-08-31):
  * IS  : 2024-08-01 .. 2026-08-31  (Studio main yardstick window; in-fit for baseline params after 2025-04-23)
  * OOS : 2020-09-01 .. 2024-07-31  (before the baseline parameter fit window)
and a continuous FULL window 2020-09-01 .. 2026-08-31 for leave-one-symbol-out / bootstrap / yearly view.

Usage:
  python scripts/osc_robustness_audit.py --quest <quest_id> [--candidates id1,id2] [--write]
With --write the audit block is attached to each candidate (field ``robustness_audit``) and a summary
memory is recorded so the Phoenix Studio board stays in sync.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from collaboration.engineering_store import EngineeringStore  # noqa: E402
from collaboration.studio_service import StudioService  # noqa: E402
from collaboration.studio_templates import EXTENDED_OSC_DATA  # noqa: E402
from collaboration.studio_verifiers import (  # noqa: E402
    _load_osc_dataset,
    _simulate_osc_portfolio,
    _simulate_right_trend_portfolio,
)

WINDOWS = {"is": ("2024-08-01", "2026-08-31"), "oos": ("2020-09-01", "2024-07-31"), "full": ("2020-09-01", "2026-08-31")}
YEARS = [
    ("2020-09-01", "2021-08-31"),
    ("2021-09-01", "2022-08-31"),
    ("2022-09-01", "2023-08-31"),
    ("2023-09-01", "2024-08-31"),
    ("2024-09-01", "2025-08-31"),
    ("2025-09-01", "2026-08-31"),
]
STEPS = {
    "entry_scale": 0.04,
    "payoff_r": 0.05,
    "trend_ma_window": 2,
    "trend_slope_min": 0.003,
    "vol_ratio_max": 0.04,
    "z_convergence_min": 0.01,
    "regime_vol_ratio_max": 0.04,
    "regime_autocorr_max": 0.02,
    "hysteresis_down_days_max": 1,
    "cooldown_days": 3,
    "max_positions": 1,
    "market_breadth_min": 0.04,
    # right_trend_v1 levers
    "breakout_window": 5,
    "fast_ma_window": 3,
    "slow_ma_window": 10,
    "stop_loss_pct": 0.01,
    "trail_stop_pct": 0.02,
    "breadth_entry_min": 0.05,
    "breadth_exit_min": 0.05,
    "vol_target_pos": 0.0005,
    "squeeze_vol_ratio_max": 0.05,
}


def _neighbors(spec: dict) -> list[tuple[str, dict]]:
    out = []
    for key, step in STEPS.items():
        val = spec.get(key)
        if val is None or isinstance(val, bool):
            continue
        for sign in (-1, 1):
            nv = val + sign * step
            if isinstance(val, int) and not isinstance(step, float):
                nv = int(nv)
                if nv < (2 if key in {"max_positions", "fast_ma_window", "slow_ma_window", "breakout_window"} else (1 if key == "hysteresis_down_days_max" else 0)):
                    continue
            else:
                nv = round(nv, 4)
                if key in {"stop_loss_pct", "trail_stop_pct", "vol_target_pos"} and nv <= 0:
                    continue
            out.append((f"{key}{'+' if sign > 0 else '-'}", {**spec, key: nv}))
    return out


def _sim(dataset, spec, window, cost=1.0, verifier_id: str = "osc_e2a2b1c_lab"):
    fn = _simulate_right_trend_portfolio if verifier_id == "right_trend_v1" else _simulate_osc_portfolio
    return fn(dataset, spec, cost_multiplier=cost, eval_start=window[0], eval_end=window[1])


def audit_spec(dataset, baseline_spec: dict, cand_spec: dict, seed: int = 7, verifier_id: str = "osc_e2a2b1c_lab") -> dict:
    spec = {**baseline_spec, **cand_spec}
    res: dict = {}
    for wk in ("is", "oos"):
        w = WINDOWS[wk]
        res[wk] = {
            "net": _sim(dataset, spec, w, verifier_id=verifier_id)["net_pnl"],
            "stress_1_5x": _sim(dataset, spec, w, 1.5, verifier_id=verifier_id)["net_pnl"],
            "stress_2x": _sim(dataset, spec, w, 2.0, verifier_id=verifier_id)["net_pnl"],
            "stress_3x": _sim(dataset, spec, w, 3.0, verifier_id=verifier_id)["net_pnl"],
        }

    # Parameter plateau (one-at-a-time neighbours, 1.5x cost) on both windows
    neigh = _neighbors(cand_spec)
    rows = []
    for label, nspec in neigh:
        merged = {**baseline_spec, **nspec}
        is_n = _sim(dataset, merged, WINDOWS["is"], 1.5, verifier_id=verifier_id)["net_pnl"]
        oos_n = _sim(dataset, merged, WINDOWS["oos"], 1.5, verifier_id=verifier_id)["net_pnl"]
        rows.append({"perturb": label, "is_1_5x": is_n, "oos_1_5x": oos_n})
    both_pos = sum(1 for r in rows if r["is_1_5x"] > 0 and r["oos_1_5x"] > 0)
    plateau = {
        "neighbours": len(rows),
        "both_positive_share": round(both_pos / len(rows), 3) if rows else None,
        "is_median": round(statistics.median(r["is_1_5x"] for r in rows), 2) if rows else None,
        "oos_median": round(statistics.median(r["oos_1_5x"] for r in rows), 2) if rows else None,
        "oos_min": round(min(r["oos_1_5x"] for r in rows), 2) if rows else None,
        "worst": sorted(rows, key=lambda r: r["oos_1_5x"])[:3],
    }

    # Continuous full window: LOSO, bootstrap, yearly
    full = _sim(dataset, spec, WINDOWS["full"], verifier_id=verifier_id)
    pnls = full["trade_pnls"]
    rng = random.Random(seed)
    boots = []
    for _ in range(2000):
        sample = [pnls[rng.randrange(len(pnls))] for _ in pnls] if pnls else [0.0]
        boots.append(sum(sample) / len(sample))
    p_pos = round(sum(1 for b in boots if b > 0) / len(boots), 3)
    # For large pools (>15 symbols), test LOSO on top 10 profit contributors (guaranteed to include worst drop)
    syms_to_drop = list(dataset["symbols"].keys())
    if len(syms_to_drop) > 15:
        pnl_by_s: dict[str, float] = {}
        for t in full.get("closed_trade_log") or []:
            pnl_by_s[t["symbol"]] = pnl_by_s.get(t["symbol"], 0.0) + float(t.get("pnl") or 0.0)
        top_syms = [s for s, _ in sorted(pnl_by_s.items(), key=lambda kv: kv[1], reverse=True)[:10]]
        syms_to_drop = top_syms or syms_to_drop[:10]
    loso = []
    for sym in syms_to_drop:
        sub = {**dataset, "symbols": {k: v for k, v in dataset["symbols"].items() if k != sym}}
        loso.append((sym, _sim(sub, spec, WINDOWS["full"], verifier_id=verifier_id)["net_pnl"]))
    loso.sort(key=lambda x: x[1])
    yearly = []
    for ys, ye in YEARS:
        r = _sim(dataset, spec, (ys, ye), verifier_id=verifier_id)
        b = _sim(dataset, baseline_spec, (ys, ye), verifier_id=verifier_id)
        yearly.append({"period": f"{ys[:7]}..{ye[:7]}", "net": r["net_pnl"], "trades": r["closed_trades"], "baseline_net": b["net_pnl"]})
    base_full = _sim(dataset, baseline_spec, WINDOWS["full"], verifier_id=verifier_id)

    plateau_ok = (plateau["both_positive_share"] or 0) >= 0.7
    cost_ok = res["is"]["stress_2x"] > 0 and res["oos"]["stress_2x"] > 0
    loso_ok = loso[0][1] > 0
    boot_ok = p_pos >= 0.9
    positive_years = sum(1 for y in yearly if y["net"] > 0)
    years_ok = positive_years >= 4
    score = sum([plateau_ok, cost_ok, loso_ok, boot_ok, years_ok])
    label = "ROBUST" if score == 5 else ("PARTIAL" if score >= 3 else "FRAGILE")
    return {
        "label": label,
        "criteria": "邻域双窗1.5x同正>=70%、IS与OOS 2x成本均>0、剔除任一股后6年净利>0、自助法P>=0.90、盈利年>=4/6",
        "checks": {"plateau_ok": plateau_ok, "cost_2x_ok": cost_ok, "loso_ok": loso_ok, "bootstrap_ok": boot_ok, "years_ok": years_ok},
        "windows": res,
        "plateau": plateau,
        "full": {
            "window": f"{WINDOWS['full'][0]}..{WINDOWS['full'][1]}",
            "net": full["net_pnl"],
            "baseline_net": base_full["net_pnl"],
            "trades": full["closed_trades"],
            "win_rate": full["win_rate"],
            "expectancy": full["closed_expectancy"],
            "max_drawdown": full["max_drawdown"],
            "top1_profit_share": full["top1_profit_share"],
            "bootstrap_p_mean_gt_0": p_pos,
            "loso_worst": loso[:3],
            "yearly": yearly,
            "positive_years": positive_years,
        },
    }


def summarize(name: str, a: dict) -> str:
    f = a["full"]
    p = a["plateau"]
    return (
        f"{a['label']}｜6年连续 {f['net']:+.0f}（基线 {f['baseline_net']:+.0f}）{f['trades']}笔、盈利年 {f['positive_years']}/6、"
        f"回撤 {f['max_drawdown'] * 100:.1f}%、自助法P(期望>0)={f['bootstrap_p_mean_gt_0']:.2f}｜"
        f"参数邻域双窗1.5x同正 {p['both_positive_share'] * 100:.0f}%（OOS中位 {p['oos_median']:+.0f}）｜"
        f"2x成本 IS {a['windows']['is']['stress_2x']:+.0f} / OOS {a['windows']['oos']['stress_2x']:+.0f}｜"
        f"剔除单股最差 {f['loso_worst'][0][0]} → {f['loso_worst'][0][1]:+.0f}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quest", required=True)
    ap.add_argument("--candidates", default="")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    svc = StudioService(EngineeringStore(REPO / ".quant_v1"), REPO)
    detail = svc.get_quest_detail(args.quest)
    quest = detail["quest"]
    verifier_id = str(quest.get("verifier_id") or "osc_e2a2b1c_lab")
    vcfg = quest.get("verifier_config") or {}
    baseline_spec = dict(vcfg.get("baseline_spec") or {})
    ds_target = str(vcfg.get("oos_validation", {}).get("dataset_path") or vcfg.get("dataset_path") or EXTENDED_OSC_DATA)
    dataset, src = _load_osc_dataset(ds_target)
    if dataset.get("_source") == "synthetic_fixture":
        raise SystemExit("extended dataset unavailable; run scripts/build_osc_extended_dataset.py first")
    wanted = {x.strip() for x in args.candidates.split(",") if x.strip()}
    report = []
    for c in detail["candidates"]:
        if wanted and c["candidate_id"] not in wanted:
            continue
        if c.get("verdict") == "FAIL_CLOSED":
            continue
        a = audit_spec(dataset, baseline_spec, c.get("spec") or {}, verifier_id=verifier_id)
        a["summary"] = summarize(c["name"], a)
        a["audited_at"] = datetime.now(timezone.utc).isoformat()
        a["dataset"] = src
        report.append({"candidate_id": c["candidate_id"], "name": c["name"], "verdict": c["verdict"], "audit": a})
        print(f"[{c['verdict']:11s}] {c['name']}\n    {a['summary']}", flush=True)
        if args.write:
            svc.annotate_candidate(args.quest, c["candidate_id"], key="robustness_audit", value=a)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
