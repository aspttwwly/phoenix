"""Build a 120-stock Walk-Forward research universe (Pool 1 + Pool 2, 0 overlap with Sealed Pool 3)
with embedded real 511260.SH (10Y Treasury ETF) daily bars, strictly capped at <= 2026-08-31.

Never touches sealed 2026-09+ data or Pool 3 (osc-b2-sealed60-2020-202608.json).
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from collaboration.osc_market_data import iso_day

DATA_DIR = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_datasets"
POOL1 = DATA_DIR / "osc-b2-independent60-2020-202608.json"
POOL2 = DATA_DIR / "osc-b2-validation60-2020-202608.json"
POOL3_SEALED = DATA_DIR / "osc-b2-sealed60-2020-202608.json"
OUT_PATH = DATA_DIR / "osc-wfo-universe120-2020-202608.json"
ETF_511260_CSV = Path(
    r"D:\quant_stock\data-snapshots\20260831\versions\investing-close-r1\tushare_raw\etf\daily_by_code\511260.SH.csv"
)


def _board_of(sym: str) -> str:
    if sym.startswith("688"):
        return "star"
    if sym.startswith(("300", "301")):
        return "chinext"
    return "main"


def main() -> None:
    d1 = json.loads(POOL1.read_text(encoding="utf-8-sig"))
    d2 = json.loads(POOL2.read_text(encoding="utf-8-sig"))
    s1 = set(d1["symbols"].keys())
    s2 = set(d2["symbols"].keys())
    assert not (s1 & s2), f"Pool 1 and Pool 2 overlap: {s1 & s2}"

    if POOL3_SEALED.is_file():
        d3 = json.loads(POOL3_SEALED.read_text(encoding="utf-8-sig"))
        s3 = set(d3["symbols"].keys())
        assert not ((s1 | s2) & s3), "Overlap detected with Sealed Pool 3!"

    calendar = sorted(set(d1["calendar"]) | set(d2["calendar"]))
    calendar = [d for d in calendar if d <= "2026-08-31"]

    merged_symbols = {}
    board_counts = Counter()
    for src_name, ds in (("pool1_design", d1), ("pool2_validation", d2)):
        for sym, pack in ds["symbols"].items():
            board = pack.get("board") or _board_of(sym)
            board_counts[board] += 1
            qrules = pack.get("quantity_rules") or (
                {"minimum": 200, "step": 1, "maximum": 10000000}
                if board == "star"
                else {"minimum": 100, "step": 100, "maximum": 10000000}
            )
            merged_symbols[sym] = {
                "board": board,
                "source_pool": src_name,
                "quantity_rules": qrules,
                "bars": [b for b in pack["bars"] if str(b["trade_date"]) <= "2026-08-31"],
            }

    # Embed real 511260.SH daily total-return bars strictly <= 2026-08-31
    etf_bars = []
    if ETF_511260_CSV.is_file():
        with ETF_511260_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                day = iso_day(row["trade_date"])
                if "2020-01-01" <= day <= "2026-08-31":
                    etf_bars.append(
                        {
                            "trade_date": day,
                            "open": float(row["open"]),
                            "close": float(row["close"]),
                            "adj_factor": float(row.get("adj_factor") or 1.0),
                        }
                    )
        etf_bars.sort(key=lambda b: b["trade_date"])

    out_doc = {
        "schema": "wfo-universe/v1",
        "pool_name": "wfo-universe120-2020-202608",
        "research_end": "2026-08-31",
        "deployment": {"start": "2020-09-01", "end": "2026-08-31"},
        "fee": {"commission_rate": 0.00025, "sell_stamp_rate": 0.0005, "etf_oneway_cost": 0.0006},
        "slippage": 0.001,
        "calendar": calendar,
        "board_counts": dict(board_counts),
        "symbols": merged_symbols,
        "etf_benchmarks": {"511260.SH": etf_bars},
    }
    OUT_PATH.write_text(json.dumps(out_doc, ensure_ascii=False), encoding="utf-8")
    print(
        f"Built {OUT_PATH.name}: {len(merged_symbols)} stocks {dict(board_counts)}, "
        f"{len(calendar)} trading days ({calendar[0]}..{calendar[-1]}), "
        f"511260.SH={len(etf_bars)} bars ({etf_bars[0]['trade_date']}..{etf_bars[-1]['trade_date'] if etf_bars else ''}), "
        f"size={OUT_PATH.stat().st_size / 1024 / 1024:.2f} MB"
    )


if __name__ == "__main__":
    main()
