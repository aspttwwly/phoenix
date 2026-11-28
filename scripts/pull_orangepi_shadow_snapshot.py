"""Read-only Orange Pi 5 Plus shadow market snapshot puller (strictly writes inside Phoenix .quant_v1).

Reads incremental published parquet packages (stock_daily.parquet + stock_adj_factor.parquet) from the
Orange Pi 5 Plus read-only Samba share (``\\\\100.86.235.71\\quant-published``), verifies each package's
``manifest.json`` + ``manifest.sha256``, appends rows newer than the local base snapshot up to ``--as-of``
for the 13 Quest #1 symbols, and writes an immutable shadow snapshot under:
  ``.quant_v1/collaboration_data/osc_snapshots/<YYYYMMDD>/versions/orangepi-shadow-<YYYYMMDD>/tushare_raw/stock_by_code/daily/``

Safety guarantees:
  * NEVER writes to ``D:\\quant_stock`` or ``D:\\AI_APP\\Inverse_Designed_Platform``.
  * NEVER stores or logs SMB passwords (uses the user's already-authenticated Windows SMB session).
  * Intended for forward shadow tracking only; historical research verifiers stay capped at <= 2026-08-31.

Run with a Python environment that has pandas + pyarrow (e.g. ``C:\\ProgramData\\miniconda3\\python.exe``):
  C:\\ProgramData\\miniconda3\\python.exe -B scripts\\pull_orangepi_shadow_snapshot.py --as-of 2026-11-27
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_DATASET = Path(r"D:\AI_APP\Inverse_Designed_Platform\data\osc_integration\osc-research-202608-v2.json")
BASE_SNAPSHOT_DAILY = Path(
    r"D:\quant_stock\data-snapshots\20261112\versions\orangepi-20261112-230014-e53ed8bd\tushare_raw\stock_by_code\daily"
)
DEFAULT_PUBLISHED_SHARE = Path(r"\\100.86.235.71\quant-published")
DEFAULT_OUT_ROOT = REPO_ROOT / ".quant_v1" / "collaboration_data" / "osc_snapshots"
PKG_RE = re.compile(r"^(20\d{6})_\d{4}(?:_stock(?:_candidate)?)?$")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _verify_manifest(pkg_dir: Path) -> dict:
    m_path = pkg_dir / "manifest.json"
    s_path = pkg_dir / "manifest.sha256"
    if not (m_path.is_file() and s_path.is_file()):
        raise RuntimeError(f"交付包缺少 manifest.json 或 manifest.sha256：{pkg_dir}")
    hashes: dict[str, str] = {}
    for line in s_path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        digest, name = line.split(maxsplit=1)
        hashes[name.lstrip("*").strip()] = digest.lower()
    if hashes.get("manifest.json") != _sha256(m_path):
        raise RuntimeError(f"manifest.json 散列校验失败：{pkg_dir.name}")
    manifest = json.loads(m_path.read_text(encoding="utf-8-sig"))
    for f in manifest.get("files") or []:
        rel = str(f.get("path") or "")
        if Path(rel).name in {"stock_daily.parquet", "stock_adj_factor.parquet"}:
            fp = pkg_dir / rel
            if not fp.is_file():
                raise RuntimeError(f"缺少文件：{fp}")
            if hashes.get(rel) != str(f.get("sha256") or "").lower() or _sha256(fp) != hashes.get(rel):
                raise RuntimeError(f"Parquet 散列校验失败：{fp}")
    return manifest


def _find_packages(published_root: Path, after_yyyymmdd: str, as_of_yyyymmdd: str) -> list[Path]:
    if not published_root.is_dir():
        raise RuntimeError(
            f"无法访问 Orange Pi 5 Plus 共享目录：{published_root}\n"
            "请先在本地终端执行一次只读共享挂载（Windows 会掩码提示输入 quantreader 密码）：\n"
            r"  net use \\100.86.235.71\quant-published * /user:quantreader"
        )
    pkgs_by_day: dict[str, Path] = {}
    for entry in sorted(published_root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        m = PKG_RE.match(entry.name)
        if not m:
            continue
        day = m.group(1)
        if after_yyyymmdd < day <= as_of_yyyymmdd:
            if (entry / "stock_daily.parquet").is_file() and (entry / "stock_adj_factor.parquet").is_file():
                # Keep the latest package for each day (e.g. _stock supersedes earlier core bundle)
                pkgs_by_day[day] = entry
    return [pkgs_by_day[d] for d in sorted(pkgs_by_day)]


def pull_snapshot(
    *,
    as_of: str,
    published_root: Path = DEFAULT_PUBLISHED_SHARE,
    base_daily_dir: Path = BASE_SNAPSHOT_DAILY,
    out_root: Path = DEFAULT_OUT_ROOT,
) -> dict:
    try:
        import pandas as pd
    except Exception as exc:
        raise RuntimeError("需要 pandas + pyarrow（请使用 C:\\ProgramData\\miniconda3\\python.exe 运行）") from exc
    try:
        import pyarrow  # noqa: F401
    except Exception as exc:
        raise RuntimeError("当前 Python 缺少 pyarrow（请使用 C:\\ProgramData\\miniconda3\\python.exe 运行）") from exc

    as_of_compact = as_of.replace("-", "")
    if not re.fullmatch(r"20\d{6}", as_of_compact):
        raise ValueError("as_of 格式应为 YYYY-MM-DD")

    base_meta = json.loads(BASE_DATASET.read_text(encoding="utf-8-sig"))
    symbols = sorted(base_meta["symbols"].keys())
    if not base_daily_dir.is_dir():
        raise RuntimeError(f"基准只读快照目录不存在：{base_daily_dir}")

    # Determine base latest date from first symbol
    sample_df = pd.read_csv(base_daily_dir / f"{symbols[0]}.csv", dtype={"trade_date": str})
    base_last = str(sample_df["trade_date"].astype(str).str.replace("-", "", regex=False).max())

    pkgs = _find_packages(published_root, base_last, as_of_compact)
    if not pkgs:
        raise RuntimeError(f"在 {published_root} 中未找到 {base_last} 之后至 {as_of_compact} 的 stock_daily 交付包。")

    daily_frames = []
    factor_frames = []
    verified_pkgs = []
    for pkg in pkgs:
        _verify_manifest(pkg)
        d_df = pd.read_parquet(pkg / "stock_daily.parquet")
        f_df = pd.read_parquet(pkg / "stock_adj_factor.parquet")
        d_df["ts_code"] = d_df["ts_code"].astype(str).str.upper().str.strip()
        f_df["ts_code"] = f_df["ts_code"].astype(str).str.upper().str.strip()
        d_df["trade_date"] = d_df["trade_date"].astype(str).str.replace("-", "", regex=False)
        f_df["trade_date"] = f_df["trade_date"].astype(str).str.replace("-", "", regex=False)
        d_df = d_df[d_df["ts_code"].isin(symbols) & (d_df["trade_date"] > base_last) & (d_df["trade_date"] <= as_of_compact)]
        f_df = f_df[f_df["ts_code"].isin(symbols) & (f_df["trade_date"] > base_last) & (f_df["trade_date"] <= as_of_compact)]
        if not d_df.empty:
            daily_frames.append(d_df)
        if not f_df.empty:
            factor_frames.append(f_df)
        verified_pkgs.append(pkg.name)

    if not daily_frames or not factor_frames:
        raise RuntimeError(f"已扫描 {len(pkgs)} 个交付包，但未包含 13 股在 {base_last} 之后的新行情。")

    new_daily = pd.concat(daily_frames, ignore_index=True).drop_duplicates(["ts_code", "trade_date"], keep="last")
    new_factor = pd.concat(factor_frames, ignore_index=True).drop_duplicates(["ts_code", "trade_date"], keep="last")
    merged = new_daily.drop(columns=["adj_factor"], errors="ignore").merge(
        new_factor[["ts_code", "trade_date", "adj_factor"]], on=["ts_code", "trade_date"], how="left", validate="one_to_one"
    )
    for col in ("open", "high", "low", "close", "pre_close", "adj_factor", "vol", "amount"):
        if col in merged.columns:
            merged[col] = pd.to_numeric(merged[col], errors="coerce")
    if merged[["open", "high", "low", "close", "adj_factor"]].isna().any().any():
        raise RuntimeError("新增行情或复权因子存在缺失值，拒绝写入快照。")

    latest_date = str(merged["trade_date"].max())
    version_name = f"orangepi-shadow-{latest_date}"
    out_daily_dir = out_root / latest_date / "versions" / version_name / "tushare_raw" / "stock_by_code" / "daily"
    out_daily_dir.mkdir(parents=True, exist_ok=True)

    written: dict[str, dict] = {}
    for sym in symbols:
        base_csv = base_daily_dir / f"{sym}.csv"
        base_df = pd.read_csv(base_csv, dtype={"trade_date": str})
        base_df["trade_date"] = base_df["trade_date"].astype(str).str.replace("-", "", regex=False)
        cols = list(base_df.columns)
        sym_new = merged[merged["ts_code"] == sym].copy()
        if not sym_new.empty:
            sym_new["adj_mode"] = "hfq"
            sym_new["adj_anchor_factor"] = 1.0
            for c in ("open", "high", "low", "close", "pre_close"):
                if c in sym_new.columns:
                    sym_new[f"raw_{c}"] = sym_new[c]
                    sym_new[f"adj_{c}"] = sym_new[c] * sym_new["adj_factor"]
            sym_new["after_hours_source_status"] = "unavailable_in_orangepi_bundle"
            sym_new["data_version"] = version_name
            for c in cols:
                if c not in sym_new.columns:
                    sym_new[c] = ""
            combined = pd.concat([base_df, sym_new[cols]], ignore_index=True)
            combined = combined.drop_duplicates(["trade_date"], keep="last").sort_values("trade_date")
        else:
            combined = base_df
        out_csv = out_daily_dir / f"{sym}.csv"
        combined.to_csv(out_csv, index=False, encoding="utf-8")
        written[sym] = {
            "rows": int(len(combined)),
            "added": int(len(sym_new)),
            "last_date": str(combined["trade_date"].max()),
        }

    meta = {
        "schema": "phoenix-orangepi-shadow-snapshot/v1",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "as_of_requested": as_of,
        "latest_trade_date": f"{latest_date[:4]}-{latest_date[4:6]}-{latest_date[6:8]}",
        "base_last_date": f"{base_last[:4]}-{base_last[4:6]}-{base_last[6:8]}",
        "published_root": str(published_root),
        "packages_verified": verified_pkgs,
        "out_daily_dir": str(out_daily_dir),
        "symbols": written,
    }
    (out_root / latest_date / "versions" / version_name / "shadow_manifest.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def _resolve_published_root(preferred: Path) -> Path:
    if preferred.is_dir():
        return preferred
    z_drive = Path("Z:\\")
    if preferred == DEFAULT_PUBLISHED_SHARE and z_drive.is_dir():
        return z_drive
    return preferred


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--as-of", default=datetime.now().strftime("%Y-%m-%d"), help="截止日期 YYYY-MM-DD（默认今天）")
    ap.add_argument("--published-root", default=str(DEFAULT_PUBLISHED_SHARE), help="Orange Pi 共享路径（默认自动检测 UNC 或 Z:\\）")
    ap.add_argument("--base-daily-dir", default=str(BASE_SNAPSHOT_DAILY))
    ap.add_argument("--out-root", default=str(DEFAULT_OUT_ROOT))
    args = ap.parse_args()
    meta = pull_snapshot(
        as_of=args.as_of,
        published_root=_resolve_published_root(Path(args.published_root)),
        base_daily_dir=Path(args.base_daily_dir),
        out_root=Path(args.out_root),
    )
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
