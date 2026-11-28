"""Build an extended (2020-01..2026-08) OSC research dataset for the fixed 13-symbol pool.

Purpose
-------
The original Studio yardstick dataset (``osc-research-202608-v2.json``) only carries bars from
2024-01-02, while the per-symbol baseline parameters were fitted by the November 2026 adoption
pack on the 378-session window ``2025-04-23 .. 2026-11-12``.  Everything after 2025-04-23 is
therefore *in-fit* for the baseline parameters.  This script rebuilds the same 13 symbols from the
read-only raw market snapshot so that the Studio can evaluate candidates on a much longer
**pre-fit (out-of-fit) window** (2020-09 .. 2025-04-22).

Discipline
----------
* Strictly read-only access to ``D:\\quant_stock`` (no writes, no locks).
* Raw rows are parsed only up to ``RESEARCH_END`` (2026-08-31). Parsing stops at the first row
  beyond the cutoff, so sealed 2026-09+ prices never enter memory or the output file.
* Limit prices are derived from ``pre_close`` with board rules (research proxy, see limitations).
* Output goes to the Phoenix data root (``.quant_v1/collaboration_data/osc_datasets``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collaboration.osc_market_data import bars_from_rows, read_bounded_rows  # noqa: E402

RESEARCH_END = "2026-08-31"
DEFAULT_START = "2020-01-02"
FIT_WINDOW = {"start": "2025-04-23", "end": "2026-11-12", "sessions": 378}

SNAPSHOT_ROOT = Path(
    r"D:\quant_stock\data-snapshots\20261112\versions\orangepi-20261112-230014-e53ed8bd\tushare_raw\stock_by_code\daily"
)
CALENDAR_CSV = Path(r"D:\quant_stock\osc\next_open_monthly\out\u261113_65a79bac\data\cal.csv")
BASE_DATASET = Path(r"D:\AI_APP\Inverse_Designed_Platform\data\osc_integration\osc-research-202608-v2.json")
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-extended-2020-202608.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build(start: str, out_path: Path) -> dict:
    base = json.loads(BASE_DATASET.read_text(encoding="utf-8-sig"))
    calendar = []
    with CALENDAR_CSV.open("r", encoding="utf-8-sig") as f:
        for line in f:
            day = line.strip()
            if not day or day == "trade_date":
                continue
            if day > RESEARCH_END:
                break
            if day >= start:
                calendar.append(day)

    symbols: dict[str, dict] = {}
    source_files = []
    for sym, pack in base["symbols"].items():
        board = str(pack.get("board") or "main")
        src = SNAPSHOT_ROOT / f"{sym}.csv"
        raw_rows = read_bounded_rows(src, start, RESEARCH_END)
        bars = bars_from_rows(raw_rows, board, calendar_len=len(calendar))
        symbols[sym] = {
            "bars": bars,
            "board": board,
            "quantity_rules": pack.get("quantity_rules"),
            "baseline_parameters": pack.get("baseline_parameters"),
        }
        source_files.append(
            {
                "symbol": sym,
                "path": str(src),
                "rows_used": len(bars),
                "first": bars[0]["trade_date"] if bars else None,
                "last": bars[-1]["trade_date"] if bars else None,
            }
        )

    dataset = {
        "schema": "osc-research-input/v1",
        "research_end": RESEARCH_END,
        "calendar": calendar,
        "deployment": {"start": "2026-06-01", "end": RESEARCH_END},
        "fee": base.get("fee"),
        "symbols": symbols,
        "baseline_fit_window": FIT_WINDOW,
        "provenance": {
            "builder": "scripts/build_osc_extended_dataset.py",
            "built_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_root": str(SNAPSHOT_ROOT),
            "calendar_source": str(CALENDAR_CSV),
            "base_dataset": str(BASE_DATASET),
            "base_dataset_sha256": _sha256(BASE_DATASET),
            "source_files": source_files,
            "fixed_pool": True,
            "point_in_time_pool": False,
            "seal_policy": "rows parsed only up to 2026-08-31; parsing stops at first later row",
            "limitations": [
                "固定13股来自2026年11月采用包（选股后见偏差仍存在），不是逐月历史时点股票池。",
                "每股基线参数在 2025-04-23..2026-11-12（378 交易日）拟合；该区间对基线参数属于样本内。",
                "涨跌停价由 pre_close 按板块规则推导（主板10%，创业板2020-08-24后20%，科创板20%），未覆盖ST 5%与新股前5日无涨跌幅。",
                "新上市前20根K线标记为 UNKNOWN（不允许成交）。",
                "成交仍为日线开盘价研究代理，不代表真实盘口。",
            ],
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    return {
        "out": str(out_path),
        "sha256": _sha256(out_path),
        "calendar": [calendar[0], calendar[-1], len(calendar)],
        "symbols": {s["symbol"]: [s["first"], s["last"], s["rows_used"]] for s in source_files},
    }


def validate_against_base(out_path: Path) -> dict:
    """Compare overlapping bars with the original v2 dataset (prices, factors, limit prices)."""
    ext = json.loads(out_path.read_text(encoding="utf-8"))
    base = json.loads(BASE_DATASET.read_text(encoding="utf-8-sig"))
    report = {"compared": 0, "price_mismatch": 0, "adj_mismatch": 0, "limit_compared": 0, "limit_mismatch": 0, "examples": []}
    for sym, pack in base["symbols"].items():
        ext_by_day = {b["trade_date"]: b for b in ext["symbols"][sym]["bars"]}
        for b in pack["bars"]:
            e = ext_by_day.get(b["trade_date"])
            if not e:
                continue
            report["compared"] += 1
            if any(abs(float(b[k]) - float(e[k])) > 1e-6 for k in ("open", "close", "high", "low")):
                report["price_mismatch"] += 1
            if abs(float(b["adj_factor"]) - float(e["adj_factor"])) > 1e-6:
                report["adj_mismatch"] += 1
            if b.get("up_limit") is not None and e.get("up_limit") is not None:
                report["limit_compared"] += 1
                if abs(b["up_limit"] - e["up_limit"]) > 0.011 or abs(b["down_limit"] - e["down_limit"]) > 0.011:
                    report["limit_mismatch"] += 1
                    if len(report["examples"]) < 6:
                        report["examples"].append([sym, b["trade_date"], b["up_limit"], e["up_limit"], b["down_limit"], e["down_limit"]])
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    out_path = Path(args.out)
    summary = build(args.start, out_path)
    summary["validation_vs_v2"] = validate_against_base(out_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
