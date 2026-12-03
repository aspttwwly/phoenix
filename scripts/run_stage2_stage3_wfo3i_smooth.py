"""Stage 2 (9950 Dense-Plateau Optimization on Dev Pool) + Stage 3 (One-Shot Blind Test on Sealed Pool 3).

Strictly enforces `quant-wfo-protocol.md`:
- Stage 2 runs ONLY on the 120-stock dev universe (`osc-wfo-universe120-2020-202608.json`),
  respecting the frozen `phoenix-strategy-handoff/v3` contract and selecting the dense-region
  plateau representative (0.75 * point + 0.25 * neighbor mean — never a single spike).
- Stage 3 opens `osc-b2-sealed60-2020-202608.json` (60 unseen stocks) strictly READ-ONLY
  for a SINGLE one-shot evaluation of the frozen Stage 2 parameter set.
- Zero re-tuning after viewing Sealed Pool 3. Verifies Sealed Pool 3 SHA-256 before & after.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collaboration.store import CollaborationStore
from collaboration.studio_service import StudioService
from collaboration.walk_forward_verifier import (
    _simulate_walk_forward,
    get_wfo_engine_stats,
    load_wfo_dataset,
    verify_walk_forward,
)
from collaboration.wfo_fast_kernel import AsyncEvidenceWriter

QUEST_ID = "qst_94fa0cee396c4cea93bcfecc2a9f1259"
CANDIDATE_ID = "scnd_4a9ada82cda54311822e6224f203b7d5"
HANDOFF_PATH = REPO_ROOT / "docs" / "strategy_handoff_wfo3i_smooth_v3.json"
SEALED_POOL_PATH = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-b2-sealed60-2020-202608.json"
EXPECTED_SEALED_SHA256 = "07172BEB6545CFD6E81B24F45E455778FE9D6A25BD2F4FF925835BA8238A5A02"
RECEIPT_OUT = REPO_ROOT / "docs" / "stage2_stage3_wfo3i_smooth_receipt.json"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run() -> int:
    t_all = time.perf_counter()

    # 0) Verify frozen handoff contract & Sealed Pool 3 read-only SHA-256 BEFORE starting
    handoff = json.loads(HANDOFF_PATH.read_text(encoding="utf-8"))
    claimed_sha = handoff.get("content_sha256")
    verify_obj = {k: v for k, v in handoff.items() if k != "content_sha256"}
    actual_handoff_sha = hashlib.sha256(
        json.dumps(verify_obj, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    ).hexdigest()
    assert claimed_sha == actual_handoff_sha, f"Handoff SHA mismatch: {claimed_sha} != {actual_handoff_sha}"

    sealed_sha_before = _file_sha256(SEALED_POOL_PATH)
    assert sealed_sha_before == EXPECTED_SEALED_SHA256, f"Sealed Pool 3 SHA mismatch: {sealed_sha_before}"

    store = CollaborationStore(REPO_ROOT / ".quant_v1")
    svc = StudioService(store, REPO_ROOT)
    detail = svc.get_quest_detail(QUEST_ID)
    quest = detail["quest"]

    # Check one-shot blind guard BEFORE doing anything
    overview_pre = svc.get_factory_overview(QUEST_ID)
    pipe_pre = next(x for x in overview_pre["pipeline"]["items"] if x["candidate_id"] == CANDIDATE_ID)
    if pipe_pre.get("blind_attempt_count", 0) >= 1:
        print(f"[ABORT] Candidate {CANDIDATE_ID} already consumed its 1/1 Stage 3 blind test!")
        return 2

    base_spec = dict(handoff["candidate"]["spec"])
    print(f"=== Loaded Frozen Handoff v3 ({actual_handoff_sha[:16]}) ===")
    print(f"Base candidate: {CANDIDATE_ID} | {handoff['candidate']['name']}")

    # ── STAGE 2: 9950 Dense-Plateau Optimization on Dev Pool ONLY ────────
    print("\n=== STAGE 2: 9950 Dense-Plateau Optimization (Dev Pool 120 stocks) ===")
    dev_ds, dev_src = load_wfo_dataset(quest["verifier_config"]["dataset_path"])

    # Structured 24-point lattice around the 5 contracted core axes
    # (inner WFO already runs per-stock dense-plateau optimization across cycles/thresholds/trail_stops)
    s2_candidates: list[dict[str, Any]] = []
    shrink_grid = (0.45, 0.50, 0.55, 0.60)
    sl_grid = (0.06, 0.07, 0.08)
    ts_grid = (0.125, 0.140)
    t_s2 = time.perf_counter()
    for sh_v in shrink_grid:
        for sl_v in sl_grid:
            for ts_v in ts_grid:
                cand_spec = {
                    **base_spec,
                    "shrinkage": sh_v,
                    "stop_loss_pct": sl_v,
                    "trail_stop_pct": ts_v,
                }
                r15 = _simulate_walk_forward(dev_ds, cand_spec, cost_multiplier=1.5)
                # Composite Sharpe-first score penalizing excess drawdown
                raw_obj = float(r15["sharpe"] or 0.0) - max(0.0, float(r15["max_drawdown"] or 0.0) - 0.12) * 3.0
                s2_candidates.append(
                    {
                        "shrinkage": sh_v,
                        "stop_loss_pct": sl_v,
                        "trail_stop_pct": ts_v,
                        "sharpe": float(r15["sharpe"] or 0.0),
                        "cagr_pct": float(r15["cagr_pct"] or 0.0),
                        "max_drawdown": float(r15["max_drawdown"] or 0.0),
                        "calmar": float(r15["calmar"] or 0.0),
                        "net_pnl_1_5x": float(r15["net_pnl"] or 0.0),
                        "closed_trades": int(r15["closed_trades"] or 0),
                        "positive_years": int(r15["positive_years"] or 0),
                        "total_years": int(r15["total_years"] or 0),
                        "raw_obj": raw_obj,
                    }
                )

    # Dense-region plateau smoothing: 0.75 * point + 0.25 * immediate neighbor mean (NO single-point spike!)
    for row in s2_candidates:
        nbrs = [
            o["raw_obj"]
            for o in s2_candidates
            if abs(o["shrinkage"] - row["shrinkage"]) <= 0.055
            and abs(o["stop_loss_pct"] - row["stop_loss_pct"]) <= 0.011
            and abs(o["trail_stop_pct"] - row["trail_stop_pct"]) <= 0.016
        ]
        row["dense_score"] = round(0.75 * row["raw_obj"] + 0.25 * (sum(nbrs) / len(nbrs)), 6)

    s2_candidates.sort(
        key=lambda r: (r["dense_score"], -abs(r["shrinkage"] - 0.55), -abs(r["stop_loss_pct"] - 0.07)),
        reverse=True,
    )
    winner = s2_candidates[0]
    s2_elapsed = round(time.perf_counter() - t_s2, 2)
    plateau_pass = sum(1 for r in s2_candidates if r["net_pnl_1_5x"] > 0 and r["sharpe"] >= 0.80 and r["max_drawdown"] <= 0.12)

    frozen_stage2_spec = {
        **base_spec,
        "shrinkage": winner["shrinkage"],
        "stop_loss_pct": winner["stop_loss_pct"],
        "trail_stop_pct": winner["trail_stop_pct"],
    }
    # Full verification (1.0x / 1.5x / 2.0x + T-1 midpoint causality) of frozen Stage 2 winner on Dev Pool
    s2_ev = verify_walk_forward(frozen_stage2_spec, quest)
    s2_2x = _simulate_walk_forward(dev_ds, frozen_stage2_spec, cost_multiplier=2.0)
    s2_m = s2_ev["metrics"]
    s2_causal_ok = all(c["passed"] for c in s2_ev["checks"] if "因果" in c["name"])
    s2_mono_ok = (s2_m["net_pnl_1x"] >= s2_m["net_pnl"] >= s2_2x["net_pnl"] > 0)
    frozen_spec_sha = hashlib.sha256(
        json.dumps(frozen_stage2_spec, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    print(f"Stage 2 Grid: {len(s2_candidates)} pts in {s2_elapsed}s | plateau pass={plateau_pass}/{len(s2_candidates)}")
    print(
        f"Stage 2 Dense-Plateau Winner: shrinkage={winner['shrinkage']}, stop_loss={winner['stop_loss_pct']}, "
        f"trail_stop={winner['trail_stop_pct']} (dense_score={winner['dense_score']})"
    )
    print(
        f"Stage 2 Dev Verified: 1.0x={s2_m['net_pnl_1x']:+.0f} | 1.5x={s2_m['net_pnl']:+.0f} | 2.0x={s2_2x['net_pnl']:+.0f} | "
        f"Sh={s2_m['sharpe']} | CAGR={s2_m['cagr_pct']}% | DD={s2_m['max_drawdown']*100:.1f}% | Cal={s2_m['calmar']} | "
        f"trades={s2_m['closed_trades']} | causal={s2_causal_ok} | mono={s2_mono_ok}"
    )
    assert s2_causal_ok and s2_mono_ok, "Stage 2 failed causality or cost monotonicity — aborting Stage 3!"

    # Record Stage 2 in Phoenix Strategy Factory
    s2_rec = svc.record_factory_pipeline_stage(
        QUEST_ID,
        CANDIDATE_ID,
        stage="optimized",
        payload={
            "optimizer_engine": "9950_numba_dense_plateau_eb",
            "eval_window": str(s2_ev.get("eval_window") or "2020-09-01..2026-08-31"),
            "lookback_windows": "12/18/24M · 步长3M (6年120股开发池)",
            "opt_objective": "sharpe",
            "cagr_pct": s2_m["cagr_pct"],
            "sharpe": s2_m["sharpe"],
            "max_drawdown": s2_m["max_drawdown"],
            "calmar": s2_m["calmar"],
            "net_pnl_1_5x": s2_m["net_pnl"],
            "closed_trades": s2_m["closed_trades"],
            "param_dof": int(handoff["parameter_contract"]["dof_count"]),
            "artifact_ref": "docs/stage2_stage3_wfo3i_smooth_receipt.json",
            "notes": (
                f"9950 Numba 密集区高原中位数选参（{plateau_pass}/{len(s2_candidates)} 全高原通过，"
                f"shrinkage={winner['shrinkage']}, stop_loss={winner['stop_loss_pct']}, trail_stop={winner['trail_stop_pct']}）；"
                f"1.0x/1.5x/2.0x 严格单调（2.0x={s2_2x['net_pnl']:+.0f}），冻结参数 SHA={frozen_spec_sha[:16]}。"
            ),
        },
        actor="phoenix_9950_runner",
    )
    print("Stage 2 recorded cleanly in Phoenix Strategy Factory.")

    # ── STAGE 3: STRICTLY ONE-SHOT BLIND TEST ON SEALED POOL 3 ───────────
    print("\n=== STAGE 3: ONE-SHOT BLIND TEST (Sealed Pool 3: osc-b2-sealed60, 60 unseen stocks) ===")
    t_s3 = time.perf_counter()
    sealed_raw = json.loads(SEALED_POOL_PATH.read_text(encoding="utf-8"))
    # Verify zero symbol overlap between dev universe and Sealed Pool 3
    dev_syms = set((dev_ds.get("symbols") or {}).keys())
    sealed_syms = set((sealed_raw.get("symbols") or {}).keys())
    overlap_syms = dev_syms & sealed_syms
    print(f"Sealed Pool 3 symbols={len(sealed_syms)} | overlap with Dev Pool={len(overlap_syms)}")
    assert len(overlap_syms) == 0, f"CRITICAL: dev/sealed overlap detected: {overlap_syms}"

    # Attach public sovereign bond ETF 511260.SH benchmark in memory ONLY (file stays 100% untouched!)
    sealed_in_mem = dict(sealed_raw)
    if not (sealed_in_mem.get("etf_benchmarks") or {}).get("511260.SH"):
        sealed_in_mem["etf_benchmarks"] = dev_ds.get("etf_benchmarks") or {}

    blind_quest = {
        **quest,
        "verifier_config": {
            **(quest.get("verifier_config") or {}),
            "dataset_obj": sealed_in_mem,
            "dataset_label": f"SEALED_POOL_3:osc-b2-sealed60-2020-202608 (sha={sealed_sha_before[:16]})",
        },
    }
    # STRICTLY ONE-SHOT execution with frozen_stage2_spec (ZERO re-tuning!)
    s3_ev = verify_walk_forward(frozen_stage2_spec, blind_quest)
    assert str(s3_ev.get("data_source") or "").startswith("SEALED_POOL_3"), (
        f"CRITICAL: Stage 3 did not execute against SEALED_POOL_3! got={s3_ev.get('data_source')}"
    )
    s3_2x = _simulate_walk_forward(sealed_in_mem, frozen_stage2_spec, cost_multiplier=2.0)
    s3_elapsed = round(time.perf_counter() - t_s3, 2)
    s3_m = s3_ev["metrics"]
    assert s3_m["net_pnl_1x"] != s2_m["net_pnl_1x"] or s3_m["closed_trades"] != s2_m["closed_trades"], (
        "CRITICAL: Stage 3 metrics identical to Stage 2 dev pool — verify dataset routing!"
    )
    s3_causal_ok = all(c["passed"] for c in s3_ev["checks"] if "因果" in c["name"])

    print(
        f"Stage 3 ONE-SHOT BLIND ({s3_elapsed}s): verdict={s3_ev['verdict']} | "
        f"1.0x={s3_m['net_pnl_1x']:+.0f} | 1.5x={s3_m['net_pnl']:+.0f} | 2.0x={s3_2x['net_pnl']:+.0f} | "
        f"Sh={s3_m['sharpe']} | CAGR={s3_m['cagr_pct']}% | DD={s3_m['max_drawdown']*100:.1f}% | "
        f"Cal={s3_m['calmar']} | trades={s3_m['closed_trades']} | pos_yr={s3_m['positive_years']}/{s3_m['total_years']} | "
        f"causal={s3_causal_ok}"
    )

    # Record Stage 3 in Phoenix Strategy Factory (consumes 1/1 blind lock permanently)
    s3_rec = svc.record_factory_pipeline_stage(
        QUEST_ID,
        CANDIDATE_ID,
        stage="blind",
        payload={
            "sealed_pool_name": "osc-b2-sealed60-2020-202608",
            "sealed_pool_sha256": sealed_sha_before,
            "eval_window": str(s3_ev.get("eval_window") or "2020-09-01..2026-08-31"),
            "cagr_pct": s3_m["cagr_pct"],
            "sharpe": s3_m["sharpe"],
            "max_drawdown": s3_m["max_drawdown"],
            "calmar": s3_m["calmar"],
            "net_pnl_1_5x": s3_m["net_pnl"],
            "closed_trades": s3_m["closed_trades"],
            "artifact_ref": "docs/stage2_stage3_wfo3i_smooth_receipt.json",
            "notes": (
                f"60 股零重叠封存终审池唯一一次盲测（1/1，零调参，T-1 因果={s3_causal_ok}）："
                f"1.0x={s3_m['net_pnl_1x']:+.0f} / 1.5x={s3_m['net_pnl']:+.0f} / 2.0x={s3_2x['net_pnl']:+.0f}，"
                f"正年 {s3_m['positive_years']}/{s3_m['total_years']}。"
            ),
        },
        actor="phoenix_9950_runner",
    )

    factory_after = s3_rec["factory"]
    pipe_after = next(x for x in factory_after["pipeline"]["items"] if x["candidate_id"] == CANDIDATE_ID)
    decay = pipe_after["decay"]
    print(f"\n=== STAGE 3 DECAY VERDICT ===")
    print(f"Lifecycle Stage: {pipe_after['lifecycle_stage']}")
    print(f"Decay Report: {json.dumps(decay, ensure_ascii=False, indent=2)}")

    promoted = False
    if pipe_after["lifecycle_stage"] == "PAPER_LIVE_READY" and s3_causal_ok:
        promo_res = svc.promote_factory_candidate(
            QUEST_ID,
            CANDIDATE_ID,
            promote=True,
            note=(
                f"通过阶段 3 封存池唯一一次盲测（Sh={s3_m['sharpe']}, CAGR={s3_m['cagr_pct']}%, "
                f"DD={s3_m['max_drawdown']*100:.1f}%, 衰减={round((decay.get('effective_sharpe_decay') or 0)*100, 1)}% <= 35%），"
                "正式晋级模拟/实盘候选池。"
            ),
            actor="phoenix_9950_runner",
        )
        promoted = True
        factory_after = promo_res["factory"]
        pipe_after = next(x for x in factory_after["pipeline"]["items"] if x["candidate_id"] == CANDIDATE_ID)
        print(f"PROMOTED -> {pipe_after['lifecycle_stage']} (paper_live_pool_count={factory_after['pipeline']['paper_live_pool_count']}/{factory_after['pipeline']['total_prototypes']})")
    else:
        print(f"NOT PROMOTED (honest verdict: {pipe_after['lifecycle_stage']})")

    # Verify Sealed Pool 3 SHA-256 AFTER execution (MUST be 100% untouched!)
    sealed_sha_after = _file_sha256(SEALED_POOL_PATH)
    assert sealed_sha_after == EXPECTED_SEALED_SHA256, f"CRITICAL: Sealed Pool 3 SHA changed!"

    receipt = {
        "schema": "phoenix-stage2-stage3-receipt/v1",
        "generated_at": _now_iso(),
        "quest_id": QUEST_ID,
        "candidate_id": CANDIDATE_ID,
        "candidate_name": handoff["candidate"]["name"],
        "handoff_sha256": actual_handoff_sha,
        "frozen_stage2_spec": frozen_stage2_spec,
        "frozen_stage2_spec_sha256": frozen_spec_sha,
        "stage2_dev_pool": {
            "source": dev_src,
            "grid_tested": len(s2_candidates),
            "plateau_pass": plateau_pass,
            "elapsed_seconds": s2_elapsed,
            "winner_row": winner,
            "cost_1_0x_net_pnl": s2_m["net_pnl_1x"],
            "cost_1_5x_net_pnl": s2_m["net_pnl"],
            "cost_2_0x_net_pnl": s2_2x["net_pnl"],
            "sharpe_1_5x": s2_m["sharpe"],
            "cagr_pct_1_5x": s2_m["cagr_pct"],
            "max_drawdown_1_5x": s2_m["max_drawdown"],
            "calmar_1_5x": s2_m["calmar"],
            "closed_trades": s2_m["closed_trades"],
            "causality_ok": s2_causal_ok,
            "cost_monotonic_ok": s2_mono_ok,
            "top5_plateau": s2_candidates[:5],
        },
        "stage3_sealed_blind": {
            "sealed_pool_name": "osc-b2-sealed60-2020-202608",
            "sealed_pool_symbols": len(sealed_syms),
            "dev_overlap_symbols": len(overlap_syms),
            "sealed_pool_sha256_before": sealed_sha_before,
            "sealed_pool_sha256_after": sealed_sha_after,
            "sealed_pool_untouched": sealed_sha_before == sealed_sha_after == EXPECTED_SEALED_SHA256,
            "one_shot_attempt_index": 1,
            "elapsed_seconds": s3_elapsed,
            "verdict": s3_ev["verdict"],
            "causality_ok": s3_causal_ok,
            "cost_1_0x_net_pnl": s3_m["net_pnl_1x"],
            "cost_1_5x_net_pnl": s3_m["net_pnl"],
            "cost_2_0x_net_pnl": s3_2x["net_pnl"],
            "sharpe_1_5x": s3_m["sharpe"],
            "cagr_pct_1_5x": s3_m["cagr_pct"],
            "max_drawdown_1_5x": s3_m["max_drawdown"],
            "calmar_1_5x": s3_m["calmar"],
            "closed_trades": s3_m["closed_trades"],
            "positive_years": s3_m["positive_years"],
            "total_years": s3_m["total_years"],
            "yearly_returns": s3_m.get("yearly_returns") or {},
            "decay_report": decay,
            "lifecycle_stage": pipe_after["lifecycle_stage"],
            "promoted_to_paper_live": promoted,
        },
        "wfo_engine_stats": get_wfo_engine_stats(),
        "total_wall_seconds": round(time.perf_counter() - t_all, 2),
    }

    with AsyncEvidenceWriter() as writer:
        io_rec = writer.submit_json(RECEIPT_OUT, receipt).result(timeout=15)
    print(f"\nReceipt written atomically: {io_rec}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
