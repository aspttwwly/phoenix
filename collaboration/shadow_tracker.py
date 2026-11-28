"""Forward shadow tracking ("前向影子跟踪") for locked Studio candidates.

A shadow track freezes candidate specs (hash-locked) at a start date and then replays them, together with
the baseline, on market data that only becomes available *after* the lock. It never optimises anything:
it only books paper trades so that the Studio board accumulates genuinely forward evidence.

Data: the newest local raw snapshot under D:\\quant_stock\\data-snapshots (read-only). Warm-up bars before
the start date are read only to compute rolling indicators; the shadow book starts flat at the close of
the last trading day before ``start_date`` (signals from that close fill at the start-date open).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .osc_market_data import bars_from_rows, discover_daily_snapshots, read_bounded_rows
from .studio_verifiers import _load_osc_dataset, _simulate_osc_portfolio

SHADOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_shadow_tracks (
    track_id TEXT PRIMARY KEY,
    quest_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_shadow_quest ON studio_shadow_tracks(quest_id, created_at);
"""

INITIAL_CASH = 200000.0
WARMUP_START = "2025-01-01"


def ensure_shadow_schema(conn) -> None:
    conn.executescript(SHADOW_SCHEMA)


def spec_sha256(spec: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(spec or {}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def build_shadow_dataset(base_dataset_path: str | Path, snapshot: dict[str, Any], warmup_start: str = WARMUP_START) -> dict[str, Any]:
    base, _src = _load_osc_dataset(str(base_dataset_path))
    if base.get("_source") == "synthetic_fixture":
        raise RuntimeError("base OSC dataset unavailable")
    daily_dir = Path(snapshot["daily_dir"])
    symbols: dict[str, Any] = {}
    all_days: set[str] = set()
    missing = []
    for sym, pack in base["symbols"].items():
        src = daily_dir / f"{sym}.csv"
        if not src.is_file():
            missing.append(sym)
            continue
        rows = read_bounded_rows(src, warmup_start, "9999-12-31")
        bars = bars_from_rows(rows, str(pack.get("board") or "main"))
        symbols[sym] = {
            "bars": bars,
            "board": pack.get("board"),
            "quantity_rules": pack.get("quantity_rules"),
            "baseline_parameters": pack.get("baseline_parameters"),
        }
        all_days.update(b["trade_date"] for b in bars)
    calendar = sorted(all_days)
    return {
        "schema": "osc-shadow-input/v1",
        "research_end": calendar[-1] if calendar else warmup_start,
        "calendar": calendar,
        "deployment": {"start": calendar[0] if calendar else warmup_start, "end": calendar[-1] if calendar else warmup_start},
        "fee": base.get("fee"),
        "symbols": symbols,
        "_shadow": {"snapshot": snapshot, "missing_symbols": missing},
    }


def _book(
    dataset: dict[str, Any],
    spec: dict[str, Any],
    signal_day: str,
    end_day: str,
    *,
    engine_version: str = "v1",
) -> dict[str, Any]:
    res = _simulate_osc_portfolio(
        dataset, spec, cost_multiplier=1.0, eval_start=signal_day, eval_end=end_day, engine_version=engine_version
    )
    equity = res.get("daily_equity") or []
    return {
        "net_pnl": res["net_pnl"],
        "net_return": res["net_return"],
        "max_drawdown": res["max_drawdown"],
        "closed_trades": res["closed_trades"],
        "win_rate": res["win_rate"],
        "closed_expectancy": res["closed_expectancy"],
        "trades": (res.get("closed_trade_log") or [])[-30:],
        "open_positions": res.get("open_positions") or [],
        "pending_orders": res.get("pending_orders") or [],
        "equity_curve": equity[-120:],
    }


def refresh_track(track: dict[str, Any], base_dataset_path: str | Path, snapshots_root: Path | None = None) -> dict[str, Any]:
    snaps = discover_daily_snapshots(snapshots_root) if snapshots_root else discover_daily_snapshots()
    if not snaps:
        raise RuntimeError("未发现本地行情快照（tushare_raw/stock_by_code/daily）")
    snap = snaps[0]
    dataset = build_shadow_dataset(base_dataset_path, snap)
    calendar = dataset["calendar"]
    start = track["start_date"]
    prior = [d for d in calendar if d < start]
    if not prior:
        raise RuntimeError(f"行情快照缺少 {start} 之前的交易日，无法建立影子账本起点")
    signal_day = prior[-1]
    last_day = calendar[-1]
    forward_days = [d for d in calendar if d >= start]
    engine_ver = str(track.get("engine_version") or "v1")
    entries = []
    for e in track["entries"]:
        if spec_sha256(e["spec"]) != e["spec_sha256"]:
            raise RuntimeError(f"锁定 spec 哈希不一致：{e['name']}")
        merged = {**track["baseline_spec"], **e["spec"]}
        entries.append(
            {
                "candidate_id": e["candidate_id"],
                "name": e["name"],
                "role": e.get("role", "tracked"),
                **_book(dataset, merged, signal_day, last_day, engine_version=engine_ver),
            }
        )
    baseline = {"name": "基线 e2a2b1c", **_book(dataset, track["baseline_spec"], signal_day, last_day, engine_version=engine_ver)}
    return {
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
        "engine_version": engine_ver,
        "snapshot_date": snap["snapshot_date"],
        "snapshot_version": snap["version"],
        "signal_day": signal_day,
        "last_data_day": last_day,
        "forward_days": len(forward_days),
        "forward_first_day": forward_days[0] if forward_days else None,
        "missing_symbols": dataset["_shadow"]["missing_symbols"],
        "status_note": (
            f"已记账 {len(forward_days)} 个前向交易日（{forward_days[0]}..{last_day}）"
            if forward_days
            else f"本地最新行情止于 {last_day}，尚无 {start} 及之后的数据；已生成 {start} 开盘待执行指令"
        ),
        "entries": entries,
        "baseline": baseline,
    }
