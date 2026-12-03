"""Seed strictly T-1 causal STRICT_WFO_OOS daily tracks for M600 baselines & backfill Quest #1-#3 returns.

Strictly respects all Phoenix anti-overfitting & read-only rules:
- Never touches D:\\quant_stock, D:\\AI_APP\\Inverse_Designed_Platform, or Sealed Pool 3.
- Computes 100% strictly T-1 causal WFO OOS curves (midpoint-truncation verified) on
  Phoenix's 120-stock development universe (2020-09..2026-08).
- Tags every generated baseline point transparently as `STRICT_WFO_OOS` (never falsely
  claiming `LIVE_REAL`), so future `PAPER_SHADOW` / `LIVE_REAL` CSV appends seamlessly
  stitch on top via `SEGMENT_TRUST_RANK`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.store import CollaborationStore
from collaboration.strategy_factory import (
    compare_candidate_against_baselines,
    ensure_factory_schema,
    import_production_baseline_track,
    save_candidate_returns,
)
from collaboration.studio_service import StudioService
from collaboration.walk_forward_verifier import verify_walk_forward

BASELINE_ARCHETYPES = {
    "bl_live_right_trend": {
        "release_id": "r261201_wfo_oos_v1",
        "spec": {
            "pool_mode": "monthly_balanced",
            "opt_mode": "pool_level",
            "strategy_style": "momentum",
            "pool_size": 21,
            "selector_window": 180,
            "train_window_days": 180,
            "train_window_candidates": [120, 180, 240],
            "dropoff_policy": "keep_until_exit",
            "w_mom": 0.45,
            "w_ma": 0.35,
            "w_vwap": 0.10,
            "w_quiet": 0.10,
            "cycle_window": 40,
            "entry_threshold": 0.85,
            "trail_stop_pct": 0.14,
            "stop_loss_pct": 0.07,
            "breadth_entry_min": 0.45,
            "breadth_exit_min": 0.30,
            "dd_throttle_pct": None,
            "vol_target_pos": 0.0024,
            "max_positions": 7,
            "cooldown_days": 5,
            "idle_etf_511260": False,
        },
    },
    "bl_live_left_trend": {
        "release_id": "l261130_wfo_oos_v1",
        "spec": {
            "pool_mode": "monthly_balanced",
            "opt_mode": "pool_level",
            "strategy_style": "momentum",
            "pool_size": 21,
            "selector_window": 180,
            "train_window_days": 180,
            "train_window_candidates": [120, 180, 240],
            "dropoff_policy": "keep_until_exit",
            "w_mom": 0.15,
            "w_ma": 0.35,
            "w_vwap": 0.35,
            "w_quiet": 0.15,
            "cycle_window": 60,
            "entry_threshold": 0.75,
            "trail_stop_pct": 0.12,
            "stop_loss_pct": 0.07,
            "breadth_entry_min": 0.35,
            "breadth_exit_min": 0.25,
            "dd_throttle_pct": None,
            "vol_target_pos": 0.0024,
            "max_positions": 7,
            "cooldown_days": 5,
            "idle_etf_511260": False,
        },
    },
    "bl_live_osc_nextopen": {
        "release_id": "u261202_wfo_oos_v1",
        "spec": {
            "pool_mode": "monthly_balanced",
            "opt_mode": "pool_level",
            "strategy_style": "oscillation",
            "pool_size": 21,
            "selector_window": 180,
            "train_window_days": 180,
            "train_window_candidates": [120, 180, 240],
            "dropoff_policy": "keep_until_exit",
            "w_mom": 0.10,
            "w_ma": 0.20,
            "w_vwap": 0.45,
            "w_quiet": 0.25,
            "cycle_window": 20,
            "entry_threshold": 0.80,
            "trail_stop_pct": 0.08,
            "stop_loss_pct": 0.06,
            "breadth_entry_min": 0.30,
            "breadth_exit_min": 0.20,
            "dd_throttle_pct": None,
            "vol_target_pos": 0.0024,
            "max_positions": 7,
            "cooldown_days": 5,
            "idle_etf_511260": False,
        },
    },
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", default=".quant_v1", help="Phoenix isolated data root (default .quant_v1)")
    parser.add_argument("--skip-quest-backfill", action="store_true", help="Only seed baseline tracks")
    args = parser.parse_args(argv)

    data_root = (ROOT / args.data_root).resolve()
    store = CollaborationStore(data_root)
    svc = StudioService(store, ROOT)

    print(f"=== Seeding Strictly T-1 Causal STRICT_WFO_OOS Baseline Tracks ({data_root}) ===")
    for bl_id, cfg in BASELINE_ARCHETYPES.items():
        t0 = time.monotonic()
        ev = verify_walk_forward(
            cfg["spec"],
            {"verifier_config": {}, "gates": {}},
        )
        dr = ev.get("daily_returns") or {}
        dates = dr.get("dates") or []
        vals = dr.get("values") or []
        if len(dates) < 60:
            raise RuntimeError(f"Baseline {bl_id} returned insufficient daily points: {len(dates)}")
        records = [
            {
                "date": str(d),
                "daily_return": float(v),
                "segment": "STRICT_WFO_OOS",
                "release_id": cfg["release_id"],
            }
            for d, v in zip(dates, vals)
        ]
        with store._connection() as conn:
            ensure_factory_schema(conn)
            res = import_production_baseline_track(
                conn,
                bl_id,
                records=records,
                default_segment="STRICT_WFO_OOS",
                default_release_id=cfg["release_id"],
                merge_mode="replace",
                actor="wfo_oos_seeder",
            )
            conn.commit()
        bl = res["baseline"]
        ts = bl.get("track_summary") or {}
        print(
            f"  [OK] {bl_id:<22} ({bl['strategy_uid']}) | {ts.get('total_days')}d STRICT_WFO_OOS "
            f"| Sh={bl.get('sharpe')} CAGR={bl.get('cagr_pct')}% DD={round((bl.get('max_drawdown') or 0)*100, 1)}% "
            f"| eligible={bl.get('verdict_eligible')} | {time.monotonic() - t0:.2f}s"
        )

    if not args.skip_quest_backfill:
        print("\n=== Backfilling Top Candidate Daily Returns for Quest #1-#3 ===")
        for qid in (
            "qst_0461c8c2cabb43829b774e55c1553e0d",
            "qst_ebf95728f83746469807193cb4515189",
            "qst_b70128600b13495eb570e21121dcaec6",
        ):
            try:
                detail = svc.get_quest_detail(qid)
            except Exception as exc:
                print(f"  [SKIP] {qid}: {exc}")
                continue
            quest = detail["quest"]
            top_cands = [
                c for c in detail["candidates"]
                if c.get("verdict") in {"GO", "RE_ESTIMATE"} or c.get("selected_for_delivery")
            ][:5]
            saved_cnt = 0
            for c in top_cands:
                cid = c["candidate_id"]
                try:
                    ev = svc._verify_spec(quest, c.get("spec") or {})
                    dr = ev.get("daily_returns")
                    if dr and len(dr.get("dates") or []) >= 20:
                        with store._connection() as conn:
                            ensure_factory_schema(conn)
                            pts = save_candidate_returns(
                                conn,
                                candidate_id=cid,
                                quest_id=qid,
                                verifier_id=str(quest.get("verifier_id") or ""),
                                eval_window=str(ev.get("eval_window") or ""),
                                daily_returns=dr,
                            )
                            conn.commit()
                        if pts >= 20:
                            saved_cnt += 1
                except Exception as exc:
                    print(f"    [WARN] {cid}: {exc}")
            print(f"  [OK] {quest['title'][:28]} ({qid}): backfilled {saved_cnt}/{len(top_cands)} curves")

    # Quick read-only check of WFO-3I vs the newly seeded aligned baselines!
    print("\n=== Live 3-Channel Aligned G7 Preview for WFO-3I (Quest #4) ===")
    detail4 = svc.get_quest_detail("qst_94fa0cee396c4cea93bcfecc2a9f1259")
    wfo3i = next((c for c in detail4["candidates"] if "WFO-3I" in str(c.get("name") or "")), None)
    if wfo3i:
        with store._connection() as conn:
            cmp_res = compare_candidate_against_baselines(
                conn,
                quest=detail4["quest"],
                candidate=wfo3i,
            )
        for ch in cmp_res.get("comparisons") or []:
            chs = ch.get("channels") or {}
            print(
                f"  vs {ch['strategy_uid']:<22} [{ch['comparison_mode']} {ch['overlap_days']}d] "
                f"pass={ch['passed']} | A={chs.get('A',{}).get('passed')} B={chs.get('B',{}).get('passed')} C={chs.get('C',{}).get('passed')} "
                f"| rho={ch.get('correlation')} | chart_pts={len((ch.get('chart') or {}).get('series') or [])}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
