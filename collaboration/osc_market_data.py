"""Read-only market data helpers for OSC research/shadow datasets (raw tushare snapshot -> Studio bars).

Shared by scripts/build_osc_extended_dataset.py (historical research rebuild, hard-capped at 2026-08-31)
and collaboration/shadow_tracker.py (forward shadow book, reads up to the latest local snapshot).
Never writes to the snapshot tree.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

SNAPSHOTS_ROOT = Path(r"D:\quant_stock\data-snapshots")
PHOENIX_SHADOW_SNAPSHOTS = Path(__file__).resolve().parents[1] / ".quant_v1" / "collaboration_data" / "osc_snapshots"
CHINEXT_REFORM = "2020-08-24"
NEW_LISTING_SKIP_BARS = 20


def iso_day(raw: str) -> str:
    raw = str(raw).strip()
    return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}" if len(raw) == 8 and raw.isdigit() else raw


def limit_pct(board: str, day: str) -> float:
    if board == "star":
        return 0.20
    if board == "chinext":
        return 0.20 if day >= CHINEXT_REFORM else 0.10
    return 0.10


def round_price(x: float) -> float:
    return float(f"{x + 1e-9:.2f}")


def read_bounded_rows(path: Path, start: str, end: str) -> list[dict[str, str]]:
    """Parse rows with start <= trade_date <= end; stop at the first row beyond ``end`` (files are ascending)."""
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            day = iso_day(row["trade_date"])
            if day > end:
                break
            if day < start:
                continue
            row["_day"] = day
            rows.append(row)
    return rows


def bars_from_rows(rows: list[dict[str, str]], board: str, *, calendar_len: int | None = None) -> list[dict[str, Any]]:
    bars = []
    for idx, row in enumerate(rows):
        day = row["_day"]
        vol = float(row.get("vol") or 0.0)
        pre_close = float(row.get("pre_close") or 0.0)
        pct = limit_pct(board, day)
        new_listing = calendar_len is not None and idx < NEW_LISTING_SKIP_BARS and day >= "2020-02-01" and len(rows) < calendar_len
        up = round_price(pre_close * (1 + pct)) if pre_close > 0 else None
        down = round_price(pre_close * (1 - pct)) if pre_close > 0 else None
        exec_status = "UNKNOWN" if new_listing else ("SUSPENDED" if vol <= 0 else "NORMAL")
        bars.append(
            {
                "trade_date": day,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "adj_factor": float(row.get("adj_factor") or 1.0),
                "vol": vol,
                "amount": float(row.get("amount") or 0.0),
                "limit_status": "LIMITED" if up is not None else "UNKNOWN",
                "up_limit": up,
                "down_limit": down,
                "open_execution_status": exec_status,
            }
        )
    return bars


_SNAP_RE = re.compile(r"^\d{8}$")


def discover_daily_snapshots(root: Path | None = None) -> list[dict[str, Any]]:
    """List local snapshots exposing tushare_raw/stock_by_code/daily, newest first.

    When ``root`` is None, scans both Phoenix's own shadow snapshot folder
    (``.quant_v1/collaboration_data/osc_snapshots``) and the read-only
    ``D:\\quant_stock\\data-snapshots`` archive.
    """
    roots = [root] if root is not None else [PHOENIX_SHADOW_SNAPSHOTS, SNAPSHOTS_ROOT]
    out: list[dict[str, Any]] = []
    seen_dirs: set[str] = set()
    for priority, base_root in enumerate(roots):
        if not base_root or not base_root.is_dir():
            continue
        for day_dir in base_root.iterdir():
            if not (day_dir.is_dir() and _SNAP_RE.match(day_dir.name)):
                continue
            versions = day_dir / "versions"
            if not versions.is_dir():
                continue
            for ver in sorted(versions.iterdir(), reverse=True):
                daily = ver / "tushare_raw" / "stock_by_code" / "daily"
                if daily.is_dir():
                    key = str(daily.resolve())
                    if key not in seen_dirs:
                        seen_dirs.add(key)
                        out.append(
                            {
                                "snapshot_date": iso_day(day_dir.name),
                                "version": ver.name,
                                "daily_dir": str(daily),
                                "_priority": priority,
                            }
                        )
                    break
    out.sort(key=lambda x: (x["snapshot_date"], -x["_priority"], x["version"]), reverse=True)
    for item in out:
        item.pop("_priority", None)
    return out
