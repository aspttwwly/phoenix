"""M600 Live / Paper-Shadow Daily Track Drop-In Importer & Status Inspector.

Usage:
  # 1. Inspect current segment counts on all M600 baselines + read-only shadow pointer status
  python scripts/import_m600_live_csv.py --status

  # 2. Generate ready-to-fill CSV templates for all registered M600 baselines
  python scripts/import_m600_live_csv.py --write-templates docs/m600_live_track_templates

  # 3. Append real broker/M600 CSV (supports date + daily_return OR nav/equity/总资产, UTF-8 BOM, 1+ days)
  python scripts/import_m600_live_csv.py --baseline STRAT-TREND-RIGHT-01 --csv path/to/live.csv --segment LIVE_REAL --merge append
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collaboration.store import CollaborationStore
from collaboration.studio_service import StudioService

DEFAULT_QUANT_STOCK = Path(r"D:\quant_stock")


def _inspect_m600_shadow_pointers(quant_stock_root: Path) -> dict[str, Any]:
    """Read-only inspection of D:\\quant_stock\\monitoring\\market_pointer\\模拟记录 (signal snapshots)."""
    sim_dir = quant_stock_root / "monitoring" / "market_pointer" / "模拟记录"
    if not sim_dir.exists():
        return {"exists": False, "signal_snapshot_dates": []}
    dates = sorted(d.name for d in sim_dir.iterdir() if d.is_dir())
    return {
        "exists": True,
        "path": str(sim_dir),
        "signal_snapshot_count": len(dates),
        "first_date": dates[0] if dates else None,
        "latest_date": dates[-1] if dates else None,
        "note": "仅含 M600 盘前/盘后信号指针快照（不含真实账户成交净值）；真实实盘/模拟盘净值请以券商或台账 CSV 追加导入。",
    }


def _resolve_baseline(baselines: list[dict[str, Any]], key: str) -> dict[str, Any]:
    kl = key.strip().lower()
    for b in baselines:
        if str(b.get("baseline_id") or "").lower() == kl or str(b.get("strategy_uid") or "").lower() == kl:
            return b
    raise SystemExit(f"Baseline not found: {key}. Available: {[b.get('strategy_uid') for b in baselines]}")


def main() -> int:
    parser = argparse.ArgumentParser(description="M600 live/shadow CSV drop-in importer for Phoenix baselines")
    parser.add_argument("--data-root", default=".quant_v1", help="Phoenix workspace data root")
    parser.add_argument("--status", action="store_true", help="Print current baseline track status & M600 shadow pointer check")
    parser.add_argument("--write-templates", default="", help="Directory to write standard live/shadow CSV templates")
    parser.add_argument("--baseline", default="", help="Target strategy_uid or baseline_id (e.g. STRAT-TREND-RIGHT-01)")
    parser.add_argument("--csv", default="", help="Path to real LIVE_REAL or PAPER_SHADOW CSV file")
    parser.add_argument("--segment", default="LIVE_REAL", choices=["LIVE_REAL", "PAPER_SHADOW", "STRICT_WFO_OOS"])
    parser.add_argument("--merge", default="append", choices=["append", "replace"])
    parser.add_argument("--release-id", default="", help="Optional release/run id tag")
    args = parser.parse_args()

    store = CollaborationStore(REPO_ROOT / args.data_root)
    svc = StudioService(store, REPO_ROOT)
    baselines = svc.list_factory_baselines()

    if args.write_templates:
        out_dir = (REPO_ROOT / args.write_templates).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[str] = []
        for b in baselines:
            uid = str(b.get("strategy_uid") or b.get("baseline_id"))
            rel = str(b.get("live_run_id") or "live_release_id")
            fn = out_dir / f"{uid.lower()}_live_template.csv"
            body = "\n".join(
                [
                    "date,daily_return,nav,segment,release_id",
                    f"# 基线: {b.get('name')} ({uid})",
                    "# 填表说明: 填写 daily_return (例如 0.0042 或 0.42%) 或 nav/总资产 任一列即可; 删除这两行示例后填入真实记录",
                    f"# 2026-12-01,0.0042,,LIVE_REAL,{rel}",
                    f"# 2026-12-02,-0.0018,,PAPER_SHADOW,{rel}",
                ]
            ) + "\n"
            fn.write_text("\ufeff" + body, encoding="utf-8")
            written.append(str(fn))
        print(json.dumps({"templates_written": written}, ensure_ascii=False, indent=2))
        return 0

    if args.baseline and args.csv:
        target = _resolve_baseline(baselines, args.baseline)
        csv_path = Path(args.csv).resolve()
        if not csv_path.exists():
            raise SystemExit(f"CSV file not found: {csv_path}")
        raw_lines = [
            ln for ln in csv_path.read_text(encoding="utf-8-sig").splitlines() if not ln.lstrip().startswith("#")
        ]
        res = svc.import_factory_baseline_track(
            target["baseline_id"],
            {
                "csv_text": "\n".join(raw_lines),
                "default_segment": args.segment,
                "default_release_id": args.release_id or target.get("live_run_id") or "",
                "merge_mode": args.merge,
            },
            actor="m600_csv_cli",
        )
        print(
            json.dumps(
                {
                    "baseline_id": target["baseline_id"],
                    "strategy_uid": target.get("strategy_uid"),
                    "imported_points": res.get("imported_points"),
                    "total_points": res.get("total_points"),
                    "track_summary": (res.get("baseline") or {}).get("track_summary"),
                    "warning": res.get("warning"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    # Default / --status report
    report = {
        "baselines": [
            {
                "baseline_id": b["baseline_id"],
                "strategy_uid": b.get("strategy_uid"),
                "name": b.get("name"),
                "style_scope": b.get("style_scope"),
                "enabled": b.get("enabled"),
                "verdict_eligible": b.get("verdict_eligible"),
                "sharpe": b.get("sharpe"),
                "cagr_pct": b.get("cagr_pct"),
                "max_drawdown": b.get("max_drawdown"),
                "track_summary": {
                    k: (b.get("track_summary") or {}).get(k)
                    for k in ("total_days", "wfo_days", "shadow_days", "live_days", "replay_days", "confidence_tier", "date_range")
                },
            }
            for b in baselines
        ],
        "m600_shadow_pointer_audit": _inspect_m600_shadow_pointers(DEFAULT_QUANT_STOCK),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
