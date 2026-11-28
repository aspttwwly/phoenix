"""Build the B2 zero-lookahead, zero-survivorship 60-stock independent A-share dataset.

Design & Anti-Leakage Guarantees:
1. Reads ONLY read-only local snapshot CSVs under D:\\quant_stock\\data-snapshots (never modifies source).
2. Strictly excludes all 13 symbols from Quest #1 (0% overlap).
3. Selection uses ONLY 2020-01-01..2020-08-31 rows (BEFORE the 2020-09-01..2026-08-31 evaluation window):
   - >= 140 valid trading days in 2020-01..2020-08
   - Median daily turnover between 1e8 and 8e8 RMB (tushare amount 100,000..800,000 thousand RMB)
   - Median raw close >= 5.0 RMB
   - Does NOT filter out stocks that later delisted (zero survivorship bias).
4. Deterministic stratified sampling via SHA-256("phoenix-b2-independent-v1:" + symbol):
   - 30 Main Board + 20 ChiNext + 10 STAR = 60 completely unseen stocks.
5. Hard-caps all bar data at <= 2026-08-31 (sealed holdout untouched).
6. Assigns universal un-fitted median baseline parameters (zero per-stock parameter fitting).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collaboration.osc_market_data import bars_from_rows, read_bounded_rows

SNAPSHOT_DAILY = Path(
    r"D:\quant_stock\data-snapshots\20261112\versions\orangepi-20261112-230014-e53ed8bd\tushare_raw\stock_by_code\daily"
)
ORIG13_DATASET = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-extended-2020-202608.json"
OUT_PATH = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-b2-independent60-2020-202608.json"

SELECTION_SEED = "phoenix-b2-independent-v1"
START_DATE = "2020-01-01"
END_DATE = "2026-08-31"

# Universal un-fitted median baseline parameters (from Quest #1's 13-stock median, ZERO per-stock fitting)
UNIVERSAL_BASELINE_PARAMS: dict[str, Any] = {
    "n": 34,
    "m": 17,
    "h": 3,
    "u": 0.0015,
    "entry": 1.0,
    "a": 0.05,
    "b": 0.6,
    "stop": 1.1,
    "filtered": True,
}

BOARD_QUOTAS = {"main": 30, "chinext": 20, "star": 10}


def _board_of(sym: str) -> str:
    if sym.startswith("688"):
        return "star"
    if sym.startswith("300") or sym.startswith("301"):
        return "chinext"
    return "main"


def _fast_scan_2020_window(csv_path: Path) -> tuple[int, float, float, str] | None:
    """Fast line-split scan strictly inspecting 20200101..20200831 (plus overall <=20260831 last date for audit)."""
    with csv_path.open("r", encoding="utf-8-sig") as fh:
        header_line = fh.readline().strip()
        if not header_line:
            return None
        cols = header_line.split(",")
        try:
            i_td = cols.index("trade_date")
            i_amt = cols.index("amount")
            i_rc = cols.index("raw_close") if "raw_close" in cols else cols.index("close")
        except ValueError:
            return None

        amts: list[float] = []
        closes: list[float] = []
        last_seen = ""
        for line in fh:
            parts = line.rstrip("\r\n").split(",")
            if len(parts) <= max(i_td, i_amt, i_rc):
                continue
            td = parts[i_td].replace("-", "")
            if td <= "20260831" and td > last_seen:
                last_seen = td
            if "20200101" <= td <= "20200831":
                try:
                    c = float(parts[i_rc])
                    a = float(parts[i_amt])
                except ValueError:
                    continue
                if c > 0 and a > 0:
                    closes.append(c)
                    amts.append(a)
    if len(amts) < 140:
        return None
    return len(amts), statistics.median(amts), statistics.median(closes), last_seen


def build_dataset(
    *,
    selection_seed: str = SELECTION_SEED,
    pool_name: str = "b2_independent60_zero_lookahead",
    out_path: Path = OUT_PATH,
    exclude_dataset_paths: list[Path] | None = None,
) -> dict[str, Any]:
    orig_data = json.loads(ORIG13_DATASET.read_text(encoding="utf-8"))
    excluded: set[str] = set(orig_data["symbols"].keys())
    for ex_path in exclude_dataset_paths or []:
        if ex_path.is_file():
            ex_data = json.loads(ex_path.read_text(encoding="utf-8"))
            excluded.update((ex_data.get("symbols") or {}).keys())

    eligible: dict[str, list[dict[str, Any]]] = {"main": [], "chinext": [], "star": []}
    for csv_file in sorted(SNAPSHOT_DAILY.glob("*.csv")):
        sym = csv_file.stem
        if sym in excluded or sym.endswith(".BJ"):
            continue
        scanned = _fast_scan_2020_window(csv_file)
        if not scanned:
            continue
        n_days, med_amt, med_close, last_seen = scanned
        if med_close < 5.0 or med_amt < 100000.0 or med_amt > 800000.0:
            continue
        board = _board_of(sym)
        rank_hash = hashlib.sha256(f"{selection_seed}:{sym}".encode("utf-8")).hexdigest()
        eligible[board].append(
            {
                "symbol": sym,
                "board": board,
                "days_2020": n_days,
                "med_amt_k": round(med_amt, 1),
                "med_close": round(med_close, 2),
                "last_seen_le_202608": last_seen,
                "rank_hash": rank_hash,
                "csv_path": csv_file,
            }
        )

    selected: list[dict[str, Any]] = []
    for board, quota in BOARD_QUOTAS.items():
        bucket = sorted(eligible[board], key=lambda x: x["rank_hash"])
        if len(bucket) < quota:
            raise RuntimeError(f"Board {board} has only {len(bucket)} eligible stocks (< {quota})")
        selected.extend(bucket[:quota])

    symbols_out: dict[str, Any] = {}
    all_dates: set[str] = set()
    delisted_selected = []
    for item in sorted(selected, key=lambda x: x["symbol"]):
        sym = item["symbol"]
        board = item["board"]
        rows = read_bounded_rows(item["csv_path"], START_DATE, END_DATE)
        bars = bars_from_rows(rows, board)
        if not bars:
            continue
        all_dates.update(b["trade_date"] for b in bars)
        if item["last_seen_le_202608"] < "20260801":
            delisted_selected.append((sym, item["last_seen_le_202608"]))
        symbols_out[sym] = {
            "bars": bars,
            "board": board,
            "quantity_rules": {"minimum": 200 if board == "star" else 100, "step": 1 if board == "star" else 100, "lot_size": 200 if board == "star" else 100, "min_order_qty": 200 if board == "star" else 100},
            "baseline_parameters": dict(UNIVERSAL_BASELINE_PARAMS),
            "selection_2020": {
                "days": item["days_2020"],
                "med_amt_k": item["med_amt_k"],
                "med_close": item["med_close"],
            },
        }

    calendar = sorted(all_dates)
    dataset = {
        "schema": "osc-research-input/v1",
        "pool_name": pool_name,
        "selection_seed": selection_seed,
        "selection_window": "2020-01-01..2020-08-31",
        "research_end": END_DATE,
        "excluded_symbols": sorted(excluded),
        "universal_baseline_parameters": UNIVERSAL_BASELINE_PARAMS,
        "calendar": calendar,
        "deployment": {"start": "2024-08-01", "end": END_DATE},
        "fee": orig_data.get("fee") or {"commission_rate": 0.00025, "sell_stamp_rate": 0.0005, "slippage_bps": 10.0},
        "symbols": symbols_out,
        "audit_meta": {
            "eligible_counts": {b: len(v) for b, v in eligible.items()},
            "selected_counts": BOARD_QUOTAS,
            "total_selected": len(symbols_out),
            "delisted_before_202608": delisted_selected,
            "overlap_with_excluded": len(set(symbols_out.keys()) & excluded),
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    return dataset


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=SELECTION_SEED)
    ap.add_argument("--pool-name", default="b2_independent60_zero_lookahead")
    ap.add_argument("--out", default=str(OUT_PATH))
    ap.add_argument("--exclude", action="append", default=[], help="Extra dataset JSON paths whose symbols must be excluded")
    args = ap.parse_args()
    out_p = Path(args.out)
    ds = build_dataset(
        selection_seed=args.seed,
        pool_name=args.pool_name,
        out_path=out_p,
        exclude_dataset_paths=[Path(p) for p in args.exclude],
    )
    meta = ds["audit_meta"]
    print(f"WROTE: {out_p} ({out_p.stat().st_size / 1e6:.2f} MB)")
    print(f"CALENDAR: {ds['calendar'][0]} .. {ds['calendar'][-1]} ({len(ds['calendar'])} days)")
    print(f"META: {json.dumps(meta, ensure_ascii=False)}")
    print(f"SAMPLE SYMBOLS: {sorted(ds['symbols'].keys())[:10]}")
