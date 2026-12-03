"""JEV (TypeSafe AI System One) pre-flight sentinel: request builders and scoring.

v1  (legacy)    : one broad "contradict or omit any claim" question. Calibration on 2026-11-28 showed it
                  flags almost every candidate (>=0.6) including perfectly aligned ones, because analogy
                  wording, platform rules (T-1, next-open fills) and expected outcomes are read as "omitted".
v2  (calibrated): split the definition check into two narrow questions and give JEV explicit context:
                  * numeric_mismatch   - only parameters stated in BOTH prose and spec are compared
                  * unimplemented_rule - prose relies on a concrete trading rule with no spec field and
                                          not covered by PLATFORM DEFAULTS (analogies/motivation ignored)
                  * repeats_known_failure - same core idea as a listed failed attempt, or hard-constraint breach
                  * falsifiability_quality (score 0..2)
"""

from __future__ import annotations

import json
from typing import Any

SENTINEL_VERSION = "v2_calibrated"

# Thresholds selected on the labelled control set (see scripts/jev_sentinel_calibration.py)
V2_DRIFT_THRESHOLD = 0.5
V2_REPEAT_THRESHOLD = 0.5
V1_THRESHOLD = 0.65

PLATFORM_DEFAULTS_BY_VERIFIER: dict[str, list[str]] = {
    "osc_e2a2b1c_lab": [
        "Signals use only information up to day T close; orders fill at the next trading day's open (T+1 open).",
        "A-share limit-up blocks buys and limit-down blocks sells at the open; suspended days carry orders.",
        "Baseline e2a2b1c: VWAP center + MAD band entry, h-day repair filter, MA trend guardrail, volume-ratio guardrail, inflection filter, R1.5 payoff-linked exits.",
        "Per-symbol baseline parameters (n, m, h, entry, stop, a, b, u) come from the dataset and are not part of the candidate spec.",
        "two_stage_tp=true (two-stage take-profit) is the platform default and a hard constraint.",
        "Fees, stamp duty, slippage, lot sizes and the 1.5x cost stress test are applied by the verifier.",
        "Fixed internal definitions behind spec fields: regime_autocorr_max uses the 20-day lag-1 return autocorrelation; "
        "regime_vol_ratio_max compares 10-day vs 40-day return volatility; market_breadth_min is the share of pool stocks closing above MA20; "
        "corr_composite ranks by rolling 126-day z-scores of deviation, volume quietness and 5-day repair momentum; "
        "cooldown_days counts trading days after a stop-loss exit; hysteresis_down_days_max counts consecutive down closes; "
        "low_vol_oversold / z_convergence / deviation / osc_screen_composite are the available rank_mode orderings when slots are limited; "
        "optional strictly causal rolling oscillation screener fields (window=screen_window) include er_max (Kaufman Efficiency Ratio ceiling), "
        "vr_max (Lo-MacKinlay VR(5) ceiling), hurst_max (multi-lag variance-scaling Hurst ceiling), cross_rate_min (MA20 sign-crossing frequency floor), "
        "drift_abs_max (trailing absolute drift ceiling), ma_long_floor_win / ma_long_slope_min / price_above_ma_long_min (structural decline guard), and screen_top_k (daily cross-sectional Top-K most oscillatory universe).",
    ],
    "right_trend_v1": [
        "Signals use only information up to day T close; orders fill at the next trading day's open (T+1 open).",
        "A-share limit-up blocks buys and limit-down blocks sells at the open; suspended days carry orders and mark at last known close.",
        "Split/dividend total-return accounting via adj_factor, board-specific quantity rules (STAR min 200 step 1; Main/ChiNext lot 100), fees, stamp duty, slippage and 1.5x stress are applied by the verifier.",
        "Fixed internal definitions behind right_trend_v1 spec fields: entry_mode is breakout (N-day high breakout) or rotation (risk-adjusted momentum skipping skip_days); "
        "trend filter checks close > fast_ma_window > slow_ma_window and 10-day slow MA slope >= slow_ma_slope_min; "
        "squeeze_vol_ratio_max caps 10d/40d volatility ratio; breadth_entry_min and breadth_exit_min measure share of pool stocks closing >= MA60; "
        "vol_target_pos scales each slot inversely by 20-day daily return volatility; stop_loss_pct is initial hard stop; trail_stop_pct trails from peak adjusted close; exit_ma_window exits below MA; "
        "optional bear-market retreat shields include breadth20_entry_min / breadth20_exit_min (share >= MA20), breadth_slope_min (5d change in MA20 breadth), "
        "pool_ma_entry_win / pool_ma_exit_win (causal equal-weight pool index MA regime), max_ext_from_fast_ma (anti-chase ceiling above fast MA), "
        "time_stop_days (failed-breakout time exit), and dd_throttle_pct (halve new slot size when portfolio drawdown exceeds threshold).",
    ],
    "walk_forward_v1": [
        "PERMANENT PLATFORM STRATEGY PROTOCOL: Data starts at 2023-01-01; Walk-Forward evaluates 12/18/24-month lookback windows with 3-month re-optimization steps (first OOS fold 2025-01-01..2025-03-31 using 2023-01-01..2024-12-31 for 24M lookback), accepting partial trailing folds shorter than 3 months up to the latest available date.",
        "Per-stock parameters are re-trained every step using ONLY trailing bars <= fold cutoff (zero future leakage), ranked by opt_objective: 'sharpe' (DEFAULT unless stated otherwise), 'return', or 'drawdown'.",
        "Medium-frequency theoretical validation fixes default indicator periods at 10 / 20 / 60 / 90 trading days (replacing 120d): SMA/EMA 10/20/60/90, Rolling VWAP/VWMA default 20d (pairs 10/20 or 20/60), ATR 14d, Bollinger 20d +/-2 sigma, RSI 14d.",
        "Testing one static parameter set across all stocks and multiple years (pool_mode=static_all + opt_mode=static) is forbidden for new strategy candidates unless explicitly labeled as a control baseline (e.g. WFO-0).",
        "opt_mode controls degrees of freedom: per_stock_shrunk with Empirical Bayes shrinkage toward pool consensus (recommended), per_stock_free, pool_level, or static (WFO-0 control only).",
        "Composite index blends normalized momentum (w_mom), MA trend (w_ma), VWAP deviation (w_vwap) and quietness (w_quiet). Optional idle_etf_511260 parks confirmed flat-cash days in real 511260.SH with 1.5x ETF cost and checks excess alpha vs passive 511260.SH.",
        "Post-stop single-stock cooldown is controlled by cooldown_days (trading days, default 5); optional max_hold_days enforces a strictly causal mean-reversion time-stop exit; continuous linear portfolio drawdown damping uses dd_smooth_span and dd_smooth_floor (preferred over discrete dd_throttle_pct to avoid cost-cliff discontinuities); A-share board lot rules (STAR min 200 step 1, Main/ChiNext lot 100), limit-up/down open blocks, suspended last-close valuation and 1.5x stress cost are built into the verifier.",
    ],
}
PLATFORM_DEFAULTS = PLATFORM_DEFAULTS_BY_VERIFIER["osc_e2a2b1c_lab"]


def platform_defaults_for_quest(quest: dict[str, Any]) -> list[str]:
    vid = str(quest.get("verifier_id") or "").strip()
    if vid in PLATFORM_DEFAULTS_BY_VERIFIER:
        return PLATFORM_DEFAULTS_BY_VERIFIER[vid]
    if quest.get("template_id") == "osc_inverse_design":
        return PLATFORM_DEFAULTS_BY_VERIFIER["osc_e2a2b1c_lab"]
    if quest.get("domain") == "strategy":
        return PLATFORM_DEFAULTS_BY_VERIFIER["walk_forward_v1"]
    return []


def _compact(text: Any, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def spec_glossary(quest: dict[str, Any]) -> dict[str, Any]:
    """Quest hint merged over the current template hint (older quests may carry a stale hint)."""
    merged: dict[str, Any] = {}
    try:
        from collaboration.studio_templates import get_template

        tpl = get_template(str(quest.get("template_id") or "")) if quest.get("template_id") else None
        merged.update((tpl or {}).get("spec_schema_hint") or {})
    except Exception:
        pass
    merged.update(quest.get("spec_schema_hint") or {})
    return merged


def build_request(
    quest: dict[str, Any],
    item: dict[str, Any],
    memories: list[dict[str, Any]] | None = None,
    *,
    version: str = SENTINEL_VERSION,
) -> tuple[str, dict[str, Any]]:
    failure_mems = [m for m in (memories or []) if m.get("kind") == "failure"]
    if version.startswith("v1"):
        pitfall_lines = "\n".join(
            f"- {m.get('title')}: {str(m.get('summary') or '')[:120]}" for m in failure_mems[:6]
        ) or "- 保留两段止盈硬约束；避免纯滞后滤波或无结构增量的参数微调。"
        state = (
            f"课题：{quest.get('title')}\n"
            f"硬约束：{'；'.join(quest.get('hard_constraints') or [])}\n"
            f"候选名称：{item.get('name') or item.get('title')}\n"
            f"跨界视角：{item.get('cross_domain_lens') or '—'}\n"
            f"文字假设：{item.get('hypothesis') or '—'}\n"
            f"机制说明：{item.get('mechanism') or '—'}\n"
            f"失效边界：{item.get('failure_conditions') or '—'}\n"
            f"可执行 spec：{json.dumps(item.get('spec') or {}, ensure_ascii=False)}\n"
            f"历史已知避坑失败记忆：\n{pitfall_lines}"
        )
        questions = {
            "spec_contradicts_prose": {
                "type": "noul",
                "instructions": (
                    "Does the executable JSON spec contradict or omit any concrete trading/mechanism claim "
                    "stated in the prose hypothesis or mechanism?"
                ),
            },
            "repeats_known_failure": {
                "type": "noul",
                "instructions": (
                    "Does this candidate repeat a known dead-end or violate a hard constraint listed in the "
                    "historical failure memories?"
                ),
            },
            "falsifiability_quality": {
                "type": "score",
                "instructions": "Rate how concrete, aligned, and falsifiable this candidate proposal is.",
                "criteria": [
                    "Vague, prose-only, or contradicts executable spec",
                    "Partially concrete with minor alignment gaps",
                    "Crisp mechanism, exact spec alignment, and explicit failure boundary",
                ],
            },
        }
        return state, questions

    glossary = spec_glossary(quest)
    glossary_lines = "\n".join(f"- {k}: {_compact(v, 90)}" for k, v in glossary.items()) or "- (none)"
    hard_lines = "\n".join(f"- {_compact(h, 160)}" for h in (quest.get("hard_constraints") or [])[:8]) or "- (none)"
    fail_lines = "\n".join(
        f"- [{m.get('conclusion') or 'failed'}] {_compact(m.get('title'), 70)}: {_compact(m.get('summary'), 150)}"
        for m in failure_mems[:12]
    ) or "- (none)"
    p_defaults = platform_defaults_for_quest(quest)
    state = (
        "TASK: audit one candidate proposal for (a) prose/spec consistency and (b) repetition of known failures.\n\n"
        "PLATFORM DEFAULTS (implemented by the verifier; they never need a spec field):\n"
        + ("\n".join(f"- {x}" for x in p_defaults) if p_defaults else "- (none)")
        + "\n\nSPEC FIELD GLOSSARY (what each JSON field controls):\n"
        + glossary_lines
        + "\n\nHARD CONSTRAINTS:\n"
        + hard_lines
        + "\n\nFAILED ATTEMPTS (historical memory):\n"
        + fail_lines
        + "\n\nCANDIDATE\n"
        f"name: {item.get('name') or item.get('title')}\n"
        f"analogy (motivation only - ignore for rule checks): {_compact(item.get('cross_domain_lens'), 200) or '—'}\n"
        f"hypothesis: {_compact(item.get('hypothesis'), 900) or '—'}\n"
        f"mechanism: {_compact(item.get('mechanism'), 1200) or '—'}\n"
        f"failure conditions: {_compact(item.get('failure_conditions'), 400) or '—'}\n"
        f"JSON spec: {json.dumps(item.get('spec') or {}, ensure_ascii=False)}"
    )
    questions = {
        "numeric_mismatch": {
            "type": "noul",
            "instructions": (
                "Consider ONLY parameters that are given a concrete value or on/off state in BOTH the prose "
                "(hypothesis or mechanism) and the JSON spec. Is there at least one such parameter whose prose "
                "value or on/off state differs from the JSON spec? Parameters mentioned in only one place do not count."
            ),
        },
        "unimplemented_rule": {
            "type": "noul",
            "instructions": (
                "Does the prose rely on a concrete rule or mechanism (for trading: entry filter, exit rule, position sizing, "
                "ranking, or risk control) that has NO corresponding field in the JSON spec and is NOT listed under PLATFORM "
                "DEFAULTS? Analogies, motivation, expected results and failure conditions are not trading rules."
            ),
        },
        "repeats_known_failure": {
            "type": "noul",
            "instructions": (
                "Is the candidate's core change essentially the same idea as one of the FAILED ATTEMPTS (same "
                "mechanism with similar settings), or does the JSON spec break a HARD CONSTRAINT? Sharing the "
                "baseline strategy or common filters with a failed attempt does not count."
            ),
        },
        "falsifiability_quality": {
            "type": "score",
            "instructions": "Rate how concrete and falsifiable the candidate is: explicit parameters and a testable failure boundary.",
            "criteria": [
                "Vague or prose-only; no testable failure boundary",
                "Partially concrete; some parameters or failure boundary missing",
                "Every rule has an explicit parameter and the failure boundary is measurable",
            ],
        },
    }
    return state, questions


def _p(answers: dict[str, Any], key: str) -> float:
    return float((answers.get(key) or {}).get("noul") or 0.0)


_WFO_CONTROL_MARKERS = ("wfo-0", "wfo0", "对照", "静态基线", "基线对照", "control", "baseline", "benchmark", "ablation", "消融")


def deterministic_checks(quest: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Cheap rule checks that do not need JEV: unknown spec fields and hard-constraint breaches."""
    spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
    known = set(spec_glossary(quest).keys()) | {
        "vwap_window", "mad_window", "repair_lag", "entry_mult", "stop_mult", "tp1_a", "tp2_b",
    }
    unknown = sorted(k for k in spec if known and k not in known)
    breaches = []
    vid = str(quest.get("verifier_id") or "").strip()
    is_osc = vid == "osc_e2a2b1c_lab" or (not vid and quest.get("template_id") == "osc_inverse_design")
    if quest.get("domain") == "strategy" and is_osc and spec.get("two_stage_tp") is False:
        breaches.append("two_stage_tp=false 违反两段止盈硬约束")
    if vid == "walk_forward_v1":
        if not spec:
            breaches.append("spec 为空对象 {}：缺少可执行的月度滚动参数，禁止静默回退至静态默认基线")
        else:
            pool_mode = str(spec.get("pool_mode") or "monthly_balanced").strip().lower()
            opt_mode = str(spec.get("opt_mode") or "per_stock_shrunk").strip().lower()
            if pool_mode == "static_all" and opt_mode == "static":
                prose = " ".join(
                    str(item.get(k) or "") for k in ("name", "title", "hypothesis", "mechanism")
                ).lower()
                if not any(marker in prose for marker in _WFO_CONTROL_MARKERS):
                    breaches.append(
                        "违反平台月度滚动前向寻优协议：非对照候选禁止使用 pool_mode=static_all + opt_mode=static "
                        "固定统一参数跨年测试，请改用月度动态换池与月末滚动寻优（推荐 opt_mode=per_stock_shrunk）"
                    )
    return {"unknown_fields": unknown, "hard_constraint_breaches": breaches}


def score_answers(answers: dict[str, Any], *, version: str = SENTINEL_VERSION, deterministic: dict[str, Any] | None = None) -> dict[str, Any]:
    f_ans = answers.get("falsifiability_quality") or {}
    f_score = float(f_ans.get("score") or 0.0)
    f_conf = float(f_ans.get("confidence") or 0.0)
    det = deterministic or {}
    if version.startswith("v1"):
        c_risk = _p(answers, "spec_contradicts_prose")
        r_risk = _p(answers, "repeats_known_failure")
        thr_c = thr_r = V1_THRESHOLD
        parts: dict[str, float] = {}
    else:
        num = _p(answers, "numeric_mismatch")
        unimpl = _p(answers, "unimplemented_rule")
        c_risk = max(num, unimpl)
        r_risk = _p(answers, "repeats_known_failure")
        thr_c, thr_r = V2_DRIFT_THRESHOLD, V2_REPEAT_THRESHOLD
        parts = {"numeric_mismatch": round(num, 4), "unimplemented_rule": round(unimpl, 4)}
        if det.get("unknown_fields"):
            c_risk = max(c_risk, 0.99)
        if det.get("hard_constraint_breaches"):
            r_risk = max(r_risk, 0.99)
    drift_warn = c_risk >= thr_c
    repeat_warn = r_risk >= thr_r
    tag = "WARN_BOTH" if drift_warn and repeat_warn else "WARN_DRIFT" if drift_warn else "WARN_REPEAT" if repeat_warn else "PASS"
    return {
        "contradiction_risk": round(c_risk, 4),
        "repeat_failure_risk": round(r_risk, 4),
        "falsifiability_score": round(f_score, 3),
        "falsifiability_confidence": round(f_conf, 4),
        "verdict_tag": tag,
        "parts": parts,
        "deterministic": det,
    }
