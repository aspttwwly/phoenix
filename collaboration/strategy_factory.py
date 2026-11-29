"""Strategy Factory governance primitives for Phoenix Research Studio.

Completes the 3 lightweight guardrails that turn Phoenix from an ad-hoc
challenger loop into a disciplined autonomous strategy factory:

1. Orthogonality / Correlation Gate:
   Stores compact daily return series per verified strategy candidate and
   computes exact date-aligned Pearson correlations against the existing GO
   champion pool, blocking redundant clones and nudging divergence toward
   genuinely complementary strategy families.

2. Trial Budget Counter & Deflated Promotion Gate (Anti-Overfitting):
   Audits cumulative evaluation trials per (quest, dataset_fingerprint) and
   applies a transparent multiple-testing haircut (Deflated Sharpe + Score
   Hurdle) so promotion becomes progressively stricter as the same dev pool is
   queried repeatedly.

3. 3-Stage Closed-Loop Lifecycle & Decay Board:
   Tracks every strategy prototype across:
     Stage 1 (Raw / Phoenix Default Params)
     -> Stage 2 (Optimized / Downstream Per-Stock WFO)
     -> Stage 3 (One-Shot Sealed Pool Blind Test)
     -> Paper / Live Ready Pool
   Computes exact Stage1->Stage2 gain/stretch and Stage2/1->Stage3 decay rates
   and enforces a one-shot anti-snooping lock on Sealed Pool blind tests.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Any

from .domain import CollaborationError, canonical_json
from .store import _id, _now

STRATEGY_VERIFIER_IDS = frozenset({"walk_forward_v1", "osc_e2a2b1c_lab", "right_trend_v1"})

DEFAULT_MAX_CHAMPION_CORR = 0.60
DEFAULT_SAME_FAMILY_REPLACE_MARGIN = 5.0
DEFAULT_TRIAL_SOFT_CAP = 20
DEFAULT_TRIAL_HARD_CAP = 40
DEFAULT_MIN_DEFLATED_SHARPE = 0.20
DEFAULT_MAX_BLIND_DECAY = 0.35
DEFAULT_MIN_BLIND_SHARPE = 0.45
DEFAULT_MAX_BLIND_DRAWDOWN = 0.18

_FACTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_candidate_returns(
 candidate_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL,
 verifier_id TEXT NOT NULL,
 eval_window TEXT NOT NULL DEFAULT '',
 points_count INTEGER NOT NULL DEFAULT 0,
 dates_json TEXT NOT NULL,
 returns_json TEXT NOT NULL,
 updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_cand_returns_quest ON studio_candidate_returns(quest_id);

CREATE TABLE IF NOT EXISTS studio_trial_ledger(
 trial_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL,
 candidate_id TEXT NOT NULL,
 dataset_fingerprint TEXT NOT NULL,
 verifier_id TEXT NOT NULL,
 raw_verdict TEXT NOT NULL,
 final_verdict TEXT NOT NULL,
 raw_score REAL NOT NULL,
 sharpe REAL,
 created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_trial_ledger_quest ON studio_trial_ledger(quest_id, created_at);

CREATE TABLE IF NOT EXISTS studio_factory_pipeline(
 candidate_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL,
 lifecycle_stage TEXT NOT NULL,
 paper_live_promoted INTEGER NOT NULL DEFAULT 0,
 contaminated INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_factory_pipeline_quest ON studio_factory_pipeline(quest_id, updated_at DESC);
"""


def _err(code: str, message: str, status: int = 409, details: dict[str, Any] | None = None) -> CollaborationError:
    return CollaborationError(code, message, status, details)


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def ensure_factory_schema(conn: sqlite3.Connection) -> None:
    statement = ""
    for line in _FACTORY_SCHEMA.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""


def is_strategy_quest(quest: dict[str, Any]) -> bool:
    return str(quest.get("verifier_id") or "") in STRATEGY_VERIFIER_IDS or str(quest.get("domain") or "") == "strategy"


def dataset_fingerprint(quest: dict[str, Any]) -> str:
    vcfg = quest.get("verifier_config") or {}
    payload = {
        "verifier_id": str(quest.get("verifier_id") or ""),
        "dataset_path": str(vcfg.get("dataset_path") or ""),
        "data_start": str(vcfg.get("data_start") or ""),
        "eval_start": str(vcfg.get("eval_start") or ""),
        "eval_end": str(vcfg.get("eval_end") or ""),
        "lookback_windows_months": vcfg.get("lookback_windows_months"),
        "reopt_step_months": vcfg.get("reopt_step_months"),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


# ── Daily Returns Storage & Math Utilities ───────────────────────────


def equity_to_daily_returns(daily_equity: list[tuple[str, float]] | list[list[Any]]) -> dict[str, list[Any]]:
    """Convert [(day, equity), ...] into compact {'dates': [...], 'values': [...]} daily return series."""
    dates: list[str] = []
    values: list[float] = []
    prev_eq: float | None = None
    for row in daily_equity or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        day = str(row[0] or "").strip()
        eq = _to_float(row[1])
        if not day or eq is None or eq <= 0:
            continue
        if prev_eq is not None and prev_eq > 0:
            ret = (eq / prev_eq) - 1.0
            if math.isfinite(ret):
                dates.append(day)
                values.append(round(ret, 6))
        prev_eq = eq
    return {"dates": dates, "values": values}


def metrics_from_daily_returns(dates: list[str], values: list[float]) -> dict[str, float | None]:
    """Compute annualized Sharpe, Sortino, CAGR(%), MaxDD, Calmar from compact daily returns."""
    n = len(values)
    if n < 5:
        return {"sharpe": None, "sortino": None, "cagr_pct": None, "max_drawdown": None, "calmar": None}
    mu = sum(values) / n
    var = sum((x - mu) ** 2 for x in values) / n
    sd = math.sqrt(max(0.0, var))
    sharpe = (mu / sd * math.sqrt(243.0)) if sd > 1e-12 else 0.0
    neg = [x for x in values if x < 0.0]
    down_sd = math.sqrt(sum(x * x for x in neg) / n) if neg else 0.0
    sortino = (mu / down_sd * math.sqrt(243.0)) if down_sd > 1e-12 else 0.0
    nav = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in values:
        nav *= max(1e-6, 1.0 + r)
        if nav > peak:
            peak = nav
        dd = (peak - nav) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    years = max(0.25, n / 243.0)
    cagr_pct = ((nav ** (1.0 / years)) - 1.0) * 100.0 if nav > 0 else -100.0
    calmar = (cagr_pct / (max_dd * 100.0)) if max_dd > 1e-9 else 0.0
    return {
        "sharpe": _round(sharpe, 2),
        "sortino": _round(sortino, 2),
        "cagr_pct": _round(cagr_pct, 2),
        "max_drawdown": _round(max_dd, 4),
        "calmar": _round(calmar, 2),
    }


def save_candidate_returns(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    quest_id: str,
    verifier_id: str,
    eval_window: str,
    daily_returns: dict[str, list[Any]] | None,
) -> int:
    ensure_factory_schema(conn)
    if not isinstance(daily_returns, dict):
        return 0
    dates = [str(d) for d in (daily_returns.get("dates") or [])]
    values = [round(float(v), 6) for v in (daily_returns.get("values") or []) if _to_float(v) is not None]
    n = min(len(dates), len(values))
    if n == 0:
        return 0
    dates = dates[:n]
    values = values[:n]
    conn.execute(
        """INSERT INTO studio_candidate_returns(candidate_id, quest_id, verifier_id, eval_window, points_count, dates_json, returns_json, updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(candidate_id) DO UPDATE SET
             quest_id=excluded.quest_id,
             verifier_id=excluded.verifier_id,
             eval_window=excluded.eval_window,
             points_count=excluded.points_count,
             dates_json=excluded.dates_json,
             returns_json=excluded.returns_json,
             updated_at=excluded.updated_at""",
        (candidate_id, quest_id, verifier_id, eval_window, n, json.dumps(dates), json.dumps(values), _now()),
    )
    return n


def load_quest_returns(conn: sqlite3.Connection, quest_id: str) -> dict[str, dict[str, Any]]:
    ensure_factory_schema(conn)
    rows = conn.execute(
        "SELECT candidate_id, verifier_id, eval_window, points_count, dates_json, returns_json, updated_at FROM studio_candidate_returns WHERE quest_id=?",
        (quest_id,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for cid, vid, win, cnt, d_json, r_json, upd in rows:
        try:
            dates = json.loads(d_json)
            vals = json.loads(r_json)
        except ValueError:
            continue
        out[cid] = {
            "candidate_id": cid,
            "verifier_id": vid,
            "eval_window": win,
            "points_count": int(cnt),
            "dates": dates,
            "values": vals,
            "updated_at": upd,
        }
    return out


def pearson_daily_corr(
    dates_a: list[str],
    vals_a: list[float],
    dates_b: list[str],
    vals_b: list[float],
    *,
    min_overlap: int = 20,
) -> tuple[float | None, int]:
    """Compute Pearson correlation on exact intersecting trading dates."""
    if not dates_a or not dates_b:
        return None, 0
    map_a = dict(zip(dates_a, vals_a))
    xs: list[float] = []
    ys: list[float] = []
    for d, vb in zip(dates_b, vals_b):
        va = map_a.get(d)
        if va is not None:
            xs.append(float(va))
            ys.append(float(vb))
    n = len(xs)
    if n < min_overlap:
        return None, n
    mx = sum(xs) / n
    my = sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-18 or vy <= 1e-18:
        return 0.0, n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    corr = max(-1.0, min(1.0, cov / math.sqrt(vx * vy)))
    return round(corr, 4), n


# ── Pillar 1: Orthogonality / Correlation Gate ───────────────────────


def evaluate_orthogonality_gate(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidate_id: str,
    raw_score: float,
    daily_returns: dict[str, list[Any]] | None,
    existing_candidates: list[dict[str, Any]],
    trial_score_penalty: float = 0.0,
) -> dict[str, Any]:
    """Check candidate daily-return correlation against existing GO champions."""
    gates_cfg = quest.get("gates") or {}
    threshold = float(gates_cfg.get("max_champion_corr", DEFAULT_MAX_CHAMPION_CORR))
    replace_margin = float(gates_cfg.get("same_family_replace_margin", DEFAULT_SAME_FAMILY_REPLACE_MARGIN))
    enforce = bool(gates_cfg.get("enforce_orthogonality_gate", True))

    if not is_strategy_quest(quest):
        return {
            "applicable": False,
            "enforced": False,
            "passed": True,
            "status": "NOT_APPLICABLE",
            "family_role": "non_strategy",
            "threshold": threshold,
            "max_corr": None,
            "avg_corr": None,
            "pairwise": [],
            "summary": "非策略课题，无需日收益正交门控。",
        }

    champions = [
        c
        for c in existing_candidates
        if c.get("candidate_id") != candidate_id and c.get("verdict") == "GO"
    ]
    if not champions:
        return {
            "applicable": True,
            "enforced": enforce,
            "passed": True,
            "status": "SEED_CHAMPION",
            "family_role": "seed_family",
            "threshold": threshold,
            "max_corr": None,
            "avg_corr": None,
            "champion_pool_size": 0,
            "compared_count": 0,
            "missing_returns_count": 0,
            "most_correlated_champion": None,
            "pairwise": [],
            "summary": "本课题首个冠军种子，天然开辟第 1 个策略家族。",
        }

    if not isinstance(daily_returns, dict) or len(daily_returns.get("dates") or []) < 20:
        return {
            "applicable": True,
            "enforced": False,
            "passed": True,
            "status": "MISSING_CANDIDATE_RETURNS",
            "family_role": "unmeasured",
            "threshold": threshold,
            "max_corr": None,
            "avg_corr": None,
            "champion_pool_size": len(champions),
            "compared_count": 0,
            "missing_returns_count": len(champions),
            "most_correlated_champion": None,
            "pairwise": [],
            "summary": "当前验证未返回足够日收益序列（<20 交易日），跳过相关性拦截。",
        }

    stored_map = load_quest_returns(conn, quest["quest_id"])
    cand_dates = [str(d) for d in (daily_returns.get("dates") or [])]
    cand_vals = [float(v) for v in (daily_returns.get("values") or [])]

    pairwise: list[dict[str, Any]] = []
    missing_returns = 0
    for ch in champions:
        cid = ch["candidate_id"]
        rec = stored_map.get(cid)
        if not rec:
            missing_returns += 1
            continue
        corr, overlap = pearson_daily_corr(cand_dates, cand_vals, rec["dates"], rec["values"])
        if corr is None:
            missing_returns += 1
            continue
        pairwise.append(
            {
                "candidate_id": cid,
                "name": ch.get("name") or cid,
                "score": float(ch.get("score") or 0.0),
                "corr": corr,
                "overlap_days": overlap,
            }
        )

    pairwise.sort(key=lambda x: x["corr"], reverse=True)
    if not pairwise:
        return {
            "applicable": True,
            "enforced": False,
            "passed": True,
            "status": "CHAMPIONS_UNINDEXED",
            "family_role": "unmeasured",
            "threshold": threshold,
            "max_corr": None,
            "avg_corr": None,
            "champion_pool_size": len(champions),
            "compared_count": 0,
            "missing_returns_count": missing_returns,
            "most_correlated_champion": None,
            "pairwise": [],
            "summary": f"已有 {len(champions)} 个历史冠军尚未回填日收益曲线；请点击「补算日收益相关矩阵」启用严格对比。",
        }

    top = pairwise[0]
    max_corr = float(top["corr"])
    avg_corr = round(sum(p["corr"] for p in pairwise) / len(pairwise), 4)
    required_margin = round(replace_margin + max(0.0, float(trial_score_penalty)), 2)
    score_gap = round(float(raw_score) - float(top["score"]), 2)

    if max_corr <= threshold:
        status = "ORTHOGONAL_NEW_FAMILY"
        family_role = "new_family"
        passed = True
        summary = (
            f"正交通过：与现有 {len(pairwise)} 个冠军最高日收益相关系数 r={max_corr:.2f}"
            f"（≤ {threshold:.2f}，均值 {avg_corr:.2f}），判定为互补新策略家族。"
        )
    elif score_gap >= required_margin:
        status = "SAME_FAMILY_UPGRADE"
        family_role = "family_upgrade"
        passed = True
        summary = (
            f"同族显著升级：与「{top['name']}」相关度 r={max_corr:.2f}（>{threshold:.2f}），"
            f"但综合分领先 {score_gap:+.2f}（≥ 同族替代溢价 +{required_margin:.2f}），允许作为同族替代冠军。"
        )
    else:
        status = "REDUNDANT_CORRELATED"
        family_role = "redundant"
        passed = not enforce
        summary = (
            f"高相关同质拦截：与现有冠军「{top['name']}」日收益相关系数 r={max_corr:.2f}（>{threshold:.2f}），"
            f"且评分差 {score_gap:+.2f} 未达到同族替代溢价 +{required_margin:.2f}；请探索真正低相关的互补策略家族。"
        )

    return {
        "applicable": True,
        "enforced": enforce,
        "passed": passed,
        "status": status,
        "family_role": family_role,
        "threshold": threshold,
        "replace_margin_required": required_margin,
        "score_gap_vs_closest": score_gap,
        "max_corr": max_corr,
        "avg_corr": avg_corr,
        "champion_pool_size": len(champions),
        "compared_count": len(pairwise),
        "missing_returns_count": missing_returns,
        "most_correlated_champion": top,
        "pairwise": pairwise[:12],
        "summary": summary,
    }


def build_correlation_matrix(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build N x N champion-pool daily return correlation matrix and independent family clusters."""
    threshold = float((quest.get("gates") or {}).get("max_champion_corr", DEFAULT_MAX_CHAMPION_CORR))
    stored_map = load_quest_returns(conn, quest["quest_id"])

    # Prioritize GO champions + selected_for_delivery + top RE_ESTIMATE with returns (capped at 12 for crisp matrix)
    pool = [c for c in candidates if c.get("verdict") == "GO" or c.get("selected_for_delivery")]
    if not pool:
        pool = [c for c in candidates if c.get("candidate_id") in stored_map][:8]
    pool = pool[:12]

    nodes = []
    indexed_ids: list[str] = []
    missing_ids: list[str] = []
    for c in pool:
        cid = c["candidate_id"]
        rec = stored_map.get(cid)
        has_ret = bool(rec and rec.get("points_count", 0) >= 20)
        if has_ret:
            indexed_ids.append(cid)
        else:
            missing_ids.append(cid)
        nodes.append(
            {
                "candidate_id": cid,
                "name": c.get("name") or cid,
                "verdict": c.get("verdict"),
                "score": float(c.get("score") or 0.0),
                "has_returns": has_ret,
                "points_count": int(rec["points_count"]) if rec else 0,
                "eval_window": rec["eval_window"] if rec else str((c.get("evaluation") or {}).get("eval_window") or ""),
            }
        )

    n = len(nodes)
    matrix: list[list[float | None]] = [[None for _ in range(n)] for _ in range(n)]
    off_diag: list[float] = []
    adj: dict[int, set[int]] = {i: set() for i in range(n)}
    high_corr_pairs: list[dict[str, Any]] = []

    for i in range(n):
        ci = nodes[i]["candidate_id"]
        ri = stored_map.get(ci)
        for j in range(i, n):
            if i == j:
                matrix[i][j] = 1.0 if nodes[i]["has_returns"] else None
                continue
            cj = nodes[j]["candidate_id"]
            rj = stored_map.get(cj)
            if not ri or not rj:
                continue
            corr, overlap = pearson_daily_corr(ri["dates"], ri["values"], rj["dates"], rj["values"])
            matrix[i][j] = corr
            matrix[j][i] = corr
            if corr is not None:
                off_diag.append(corr)
                if corr > threshold:
                    adj[i].add(j)
                    adj[j].add(i)
                    high_corr_pairs.append(
                        {
                            "a_id": ci,
                            "a_name": nodes[i]["name"],
                            "b_id": cj,
                            "b_name": nodes[j]["name"],
                            "corr": corr,
                            "overlap_days": overlap,
                        }
                    )

    # Connected components over high-correlation edges => distinct orthogonal strategy families
    visited: set[int] = set()
    clusters: list[dict[str, Any]] = []
    for i in range(n):
        if i in visited or not nodes[i]["has_returns"]:
            continue
        stack = [i]
        comp: list[int] = []
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            comp.append(cur)
            for nxt in adj[cur]:
                if nxt not in visited:
                    stack.append(nxt)
        comp.sort(key=lambda idx: nodes[idx]["score"], reverse=True)
        clusters.append(
            {
                "family_id": f"F{len(clusters) + 1}",
                "lead_candidate_id": nodes[comp[0]]["candidate_id"],
                "lead_name": nodes[comp[0]]["name"],
                "lead_score": nodes[comp[0]]["score"],
                "member_ids": [nodes[idx]["candidate_id"] for idx in comp],
                "member_names": [nodes[idx]["name"] for idx in comp],
                "size": len(comp),
            }
        )

    high_corr_pairs.sort(key=lambda x: x["corr"], reverse=True)
    return {
        "threshold": threshold,
        "nodes": nodes,
        "matrix": matrix,
        "indexed_count": len(indexed_ids),
        "missing_returns_count": len(missing_ids),
        "avg_pairwise_corr": round(sum(off_diag) / len(off_diag), 4) if off_diag else None,
        "max_pairwise_corr": round(max(off_diag), 4) if off_diag else None,
        "independent_family_count": len(clusters),
        "families": clusters,
        "high_corr_pairs": high_corr_pairs[:10],
    }


# ── Pillar 2: Trial Budget Counter & Deflated Promotion Gate ─────────


def get_trial_budget_state(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidates: list[dict[str, Any]],
    next_trial_offset: int = 0,
) -> dict[str, Any]:
    """Compute cumulative dev-pool trial count and multiple-testing promotion penalties."""
    ensure_factory_schema(conn)
    fp = dataset_fingerprint(quest)
    budget_cfg = quest.get("budget") or {}
    gates_cfg = quest.get("gates") or {}
    soft_cap = max(5, int(budget_cfg.get("trial_soft_cap") or max(DEFAULT_TRIAL_SOFT_CAP, int(budget_cfg.get("max_candidates") or DEFAULT_TRIAL_SOFT_CAP))))
    hard_cap = max(soft_cap + 5, int(budget_cfg.get("trial_hard_cap") or max(soft_cap * 2, DEFAULT_TRIAL_HARD_CAP)))

    ledger_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM studio_trial_ledger WHERE quest_id=? AND dataset_fingerprint=?",
            (quest["quest_id"], fp),
        ).fetchone()[0]
    )
    # Count historical evaluated candidates on this quest (excluding empty-spec syntax blocks)
    hist_eval_count = sum(
        1
        for c in candidates
        if isinstance(c.get("evaluation"), dict)
        and bool(c.get("evaluation").get("metrics") or c.get("evaluation").get("gates"))
        and "拦截空 spec" not in str((c.get("evaluation") or {}).get("summary") or "")
    )
    trials_used = max(ledger_count, hist_eval_count)
    effective_n = max(1, trials_used + max(0, int(next_trial_offset)))

    # Expected maximum of N independent standard normals ~ sqrt(2 * ln(N))
    expected_max_z = math.sqrt(2.0 * math.log(effective_n)) if effective_n > 1 else 0.0
    sharpe_haircut = round(0.08 * expected_max_z, 3)
    score_penalty = round(2.5 * math.log(effective_n), 2) if effective_n > 1 else 0.0

    base_min_ds = float(gates_cfg.get("min_deflated_sharpe", DEFAULT_MIN_DEFLATED_SHARPE))
    exhausted_surcharge = 0.10 if effective_n > hard_cap else 0.0
    effective_min_deflated_sharpe = round(base_min_ds + exhausted_surcharge, 3)

    if effective_n > hard_cap:
        budget_status = "exhausted"
        advice = (
            f"开发池累计试验已达 {effective_n} 次（超硬上限 {hard_cap}），刷榜过拟合风险高；"
            "晋升门槛已自动额外抬高，强烈建议切入新时间窗/新股池或交付现有正交冠军。"
        )
    elif effective_n > soft_cap:
        budget_status = "warning"
        advice = (
            f"开发池累计试验 {effective_n}/{soft_cap} 次，进入多重检验衰减预警区："
            f"当前夏普扣减 -{sharpe_haircut:.2f}、同族替代分溢价 +{score_penalty:.1f}。"
        )
    else:
        budget_status = "healthy"
        advice = (
            f"试验预算健康（{effective_n}/{soft_cap} 次）；当前多重检验夏普扣减 -{sharpe_haircut:.2f}，"
            f"综合分防刷榜溢价 +{score_penalty:.1f}。"
        )

    go_scores = [float(c.get("score") or 0.0) for c in candidates if c.get("verdict") == "GO"]
    best_champ_score = max(go_scores) if go_scores else None
    return {
        "dataset_fingerprint": fp,
        "trials_used": trials_used,
        "effective_trial_index": effective_n,
        "soft_cap": soft_cap,
        "hard_cap": hard_cap,
        "usage_pct": round(min(150.0, (trials_used / max(1, soft_cap)) * 100.0), 1),
        "budget_status": budget_status,
        "expected_max_z": round(expected_max_z, 3),
        "sharpe_haircut": sharpe_haircut,
        "score_penalty": score_penalty,
        "min_deflated_sharpe": effective_min_deflated_sharpe,
        "best_champion_score": round(best_champ_score, 3) if best_champ_score is not None else None,
        "required_new_champion_score": round(best_champ_score + score_penalty, 2) if best_champ_score is not None else None,
        "advice": advice,
    }


def evaluate_trial_budget_gate(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidates: list[dict[str, Any]],
    evaluation: dict[str, Any],
    daily_returns: dict[str, list[Any]] | None,
) -> dict[str, Any]:
    """Apply Deflated Sharpe / multiple-testing promotion hurdle to a verified candidate."""
    state = get_trial_budget_state(conn, quest=quest, candidates=candidates, next_trial_offset=1)
    if not is_strategy_quest(quest):
        return {
            **state,
            "applicable": False,
            "enforced": False,
            "passed": True,
            "raw_sharpe": None,
            "deflated_sharpe": None,
            "summary": f"非策略课题，仅记录第 {state['effective_trial_index']} 次试验计数。",
        }

    metrics = evaluation.get("metrics") or {}
    raw_sharpe = _to_float(metrics.get("sharpe"))
    if raw_sharpe is None and isinstance(daily_returns, dict) and len(daily_returns.get("values") or []) >= 20:
        derived = metrics_from_daily_returns(daily_returns["dates"], daily_returns["values"])
        raw_sharpe = derived.get("sharpe")

    is_synthetic = "synthetic" in str(evaluation.get("data_source") or "").lower()
    gates_cfg = quest.get("gates") or {}
    enforce = bool(gates_cfg.get("enforce_trial_budget_gate", True)) and not is_synthetic

    deflated_sharpe = round(raw_sharpe - state["sharpe_haircut"], 3) if raw_sharpe is not None else None
    min_ds = state["min_deflated_sharpe"]
    if raw_sharpe is None:
        passed = True
        summary = f"第 {state['effective_trial_index']} 次试验（无夏普指标，按得分溢价 +{state['score_penalty']:.1f} 记账）。"
    elif deflated_sharpe >= min_ds:
        passed = True
        summary = (
            f"通过防刷榜校正（第 {state['effective_trial_index']} 次试验）："
            f"原始夏普 {raw_sharpe:.2f} − 扣减 {state['sharpe_haircut']:.2f} = 校正夏普 {deflated_sharpe:.2f}（≥ {min_ds:.2f}）。"
        )
    else:
        passed = not enforce
        summary = (
            f"防刷榜衰减拦截（第 {state['effective_trial_index']} 次试验）："
            f"原始夏普 {raw_sharpe:.2f} 扣除多重检验惩罚 {state['sharpe_haircut']:.2f} 后校正夏普仅 {deflated_sharpe:.2f}（< {min_ds:.2f}）。"
        )

    return {
        **state,
        "applicable": True,
        "enforced": enforce,
        "passed": passed,
        "raw_sharpe": raw_sharpe,
        "deflated_sharpe": deflated_sharpe,
        "summary": summary,
    }


def record_trial_ledger(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidate_id: str,
    raw_verdict: str,
    final_verdict: str,
    raw_score: float,
    sharpe: float | None,
) -> str:
    ensure_factory_schema(conn)
    trial_id = _id("strl")
    conn.execute(
        """INSERT INTO studio_trial_ledger(trial_id, quest_id, candidate_id, dataset_fingerprint, verifier_id, raw_verdict, final_verdict, raw_score, sharpe, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            trial_id,
            quest["quest_id"],
            candidate_id,
            dataset_fingerprint(quest),
            str(quest.get("verifier_id") or ""),
            raw_verdict,
            final_verdict,
            float(raw_score),
            sharpe,
            _now(),
        ),
    )
    return trial_id


def apply_factory_gates(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidate_id: str,
    evaluation: dict[str, Any],
    existing_candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, list[Any]] | None]:
    """Run Pillar 1 (orthogonality) + Pillar 2 (trial budget) on a fresh verifier result.

    Extracts and strips raw `daily_returns` from `evaluation` so `studio_candidates.data_json`
    stays compact, while attaching structured `factory_gates` summary + appending visible gate chips.
    """
    ev = dict(evaluation or {})
    daily_returns = ev.pop("daily_returns", None)
    if not isinstance(daily_returns, dict):
        daily_returns = None

    raw_verdict = str(ev.get("verdict") or "RE_ESTIMATE")
    raw_score = float(ev.get("score") or 0.0)
    ev["raw_verdict"] = raw_verdict
    ev["raw_score"] = raw_score

    # Save daily returns right away (if any) before correlation query excludes self
    if daily_returns:
        save_candidate_returns(
            conn,
            candidate_id=candidate_id,
            quest_id=quest["quest_id"],
            verifier_id=str(quest.get("verifier_id") or ""),
            eval_window=str(ev.get("eval_window") or ""),
            daily_returns=daily_returns,
        )

    trial_gate = evaluate_trial_budget_gate(
        conn,
        quest=quest,
        candidates=existing_candidates,
        evaluation=ev,
        daily_returns=daily_returns,
    )
    ortho_gate = evaluate_orthogonality_gate(
        conn,
        quest=quest,
        candidate_id=candidate_id,
        raw_score=raw_score,
        daily_returns=daily_returns,
        existing_candidates=existing_candidates,
        trial_score_penalty=float(trial_gate.get("score_penalty") or 0.0),
    )

    # Record trial ledger for real evaluations (skip syntax-level empty spec blocks)
    if bool(ev.get("metrics") or ev.get("gates")) and "拦截空 spec" not in str(ev.get("summary") or ""):
        record_trial_ledger(
            conn,
            quest=quest,
            candidate_id=candidate_id,
            raw_verdict=raw_verdict,
            final_verdict=raw_verdict,  # updated below if downgraded
            raw_score=raw_score,
            sharpe=trial_gate.get("raw_sharpe"),
        )

    # Append factory gate chips to evaluation.gates for full UI transparency
    gates = list(ev.get("gates") or [])
    failure_reasons = list(ev.get("failure_reasons") or [])
    final_verdict = raw_verdict

    if trial_gate.get("applicable") and trial_gate.get("raw_sharpe") is not None:
        gates.append(
            {
                "name": "试验预算防刷榜校正 (Deflated Sharpe)",
                "passed": bool(trial_gate["passed"]),
                "actual": f"第{trial_gate['effective_trial_index']}次 · 校正夏普 {trial_gate['deflated_sharpe']:.2f} (原{trial_gate['raw_sharpe']:.2f}−{trial_gate['sharpe_haircut']:.2f})",
                "threshold": f">= {trial_gate['min_deflated_sharpe']:.2f}",
            }
        )
        if not trial_gate["passed"]:
            failure_reasons.append(trial_gate["summary"])

    if ortho_gate.get("applicable") and ortho_gate.get("max_corr") is not None:
        gates.append(
            {
                "name": "冠军池正交相关性门控",
                "passed": bool(ortho_gate["passed"]),
                "actual": f"max r={ortho_gate['max_corr']:.2f} ({ortho_gate['status']})",
                "threshold": f"<= {ortho_gate['threshold']:.2f} 或同族溢价>=+{ortho_gate['replace_margin_required']:.1f}",
            }
        )
        if not ortho_gate["passed"]:
            failure_reasons.append(ortho_gate["summary"])

    downgrade_reasons: list[str] = []
    if raw_verdict == "GO":
        if ortho_gate.get("applicable") and ortho_gate.get("enforced") and not ortho_gate.get("passed"):
            downgrade_reasons.append("冠军池高相关同质拦截")
        if trial_gate.get("applicable") and trial_gate.get("enforced") and not trial_gate.get("passed"):
            downgrade_reasons.append("试验预算防刷榜校正未过")
        if downgrade_reasons:
            final_verdict = "RE_ESTIMATE"
            ev["verdict"] = final_verdict
            ev["passed"] = False
            ev["summary"] = f"{ev.get('summary', '')} ｜ 【工厂门控降级：{' + '.join(downgrade_reasons)}】".strip()
            # Keep ledger final_verdict consistent
            conn.execute(
                "UPDATE studio_trial_ledger SET final_verdict=? WHERE candidate_id=? AND quest_id=?",
                (final_verdict, candidate_id, quest["quest_id"]),
            )

    ev["gates"] = gates
    ev["failure_reasons"] = failure_reasons
    ev["factory_gates"] = {
        "orthogonality": ortho_gate,
        "trial_budget": trial_gate,
        "downgraded_from_go": bool(downgrade_reasons),
        "downgrade_reasons": downgrade_reasons,
    }
    return ev, daily_returns


# ── Pillar 3: 3-Stage Closed-Loop Lifecycle & Decay Board ────────────


def _extract_stage1_raw(
    cand: dict[str, Any],
    returns_rec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    derived = (
        metrics_from_daily_returns(returns_rec["dates"], returns_rec["values"])
        if returns_rec and returns_rec.get("points_count", 0) >= 20
        else {}
    )
    fg = ev.get("factory_gates") or {}
    ortho = fg.get("orthogonality") or {}
    tb = fg.get("trial_budget") or {}
    return {
        "eval_window": str(ev.get("eval_window") or (returns_rec or {}).get("eval_window") or ""),
        "cagr_pct": _to_float(m.get("cagr_pct")) if _to_float(m.get("cagr_pct")) is not None else derived.get("cagr_pct"),
        "sharpe": _to_float(m.get("sharpe")) if _to_float(m.get("sharpe")) is not None else derived.get("sharpe"),
        "sortino": _to_float(m.get("sortino")) if _to_float(m.get("sortino")) is not None else derived.get("sortino"),
        "max_drawdown": _to_float(m.get("max_drawdown")) if _to_float(m.get("max_drawdown")) is not None else derived.get("max_drawdown"),
        "calmar": _to_float(m.get("calmar")) if _to_float(m.get("calmar")) is not None else derived.get("calmar"),
        "net_pnl_1_5x": _to_float(m.get("stress_1_5x_net_pnl") if m.get("stress_1_5x_net_pnl") is not None else m.get("net_pnl")),
        "closed_trades": int(m.get("closed_trades") or 0),
        "win_rate": _to_float(m.get("win_rate")),
        "deflated_sharpe": _to_float(tb.get("deflated_sharpe")),
        "orthogonality_status": ortho.get("status"),
        "max_corr": _to_float(ortho.get("max_corr")),
    }


def compute_decay_report(
    stage1_raw: dict[str, Any],
    stage2_optimized: dict[str, Any] | None,
    stage3_blind: dict[str, Any] | None,
    *,
    contaminated: bool = False,
    paper_live_promoted: bool = False,
    gates_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute Stage1->Stage2 optimization stretch and Stage2/1->Stage3 blind decay rates."""
    g = gates_cfg or {}
    max_decay = float(g.get("max_blind_decay", DEFAULT_MAX_BLIND_DECAY))
    min_blind_sharpe = float(g.get("min_blind_sharpe", DEFAULT_MIN_BLIND_SHARPE))
    max_blind_dd = float(g.get("max_blind_drawdown", DEFAULT_MAX_BLIND_DRAWDOWN))

    r_sh = _to_float(stage1_raw.get("sharpe"))
    r_cg = _to_float(stage1_raw.get("cagr_pct"))
    o_sh = _to_float((stage2_optimized or {}).get("sharpe"))
    o_cg = _to_float((stage2_optimized or {}).get("cagr_pct"))
    o_dof = _to_float((stage2_optimized or {}).get("param_dof"))
    b_sh = _to_float((stage3_blind or {}).get("sharpe"))
    b_cg = _to_float((stage3_blind or {}).get("cagr_pct"))
    b_dd = _to_float((stage3_blind or {}).get("max_drawdown"))

    opt_sharpe_gain_pct = (
        round((o_sh - r_sh) / max(abs(r_sh), 0.05), 4)
        if (o_sh is not None and r_sh is not None)
        else None
    )
    opt_cagr_delta = round(o_cg - r_cg, 2) if (o_cg is not None and r_cg is not None) else None
    overfit_stretch_alert = bool(
        (o_sh is not None and r_sh is not None and r_sh > 0.05 and (o_sh / r_sh) > 2.2)
        or (o_dof is not None and o_dof > 6)
    )

    blind_vs_opt_sharpe_decay = (
        round(1.0 - (b_sh / o_sh), 4) if (b_sh is not None and o_sh is not None and o_sh > 1e-6) else None
    )
    blind_vs_opt_cagr_decay = (
        round(1.0 - (b_cg / o_cg), 4) if (b_cg is not None and o_cg is not None and o_cg > 1e-6) else None
    )
    blind_vs_raw_sharpe_decay = (
        round(1.0 - (b_sh / r_sh), 4) if (b_sh is not None and r_sh is not None and r_sh > 1e-6) else None
    )
    blind_vs_raw_cagr_decay = (
        round(1.0 - (b_cg / r_cg), 4) if (b_cg is not None and r_cg is not None and r_cg > 1e-6) else None
    )

    eff_sh_decay = blind_vs_opt_sharpe_decay if blind_vs_opt_sharpe_decay is not None else blind_vs_raw_sharpe_decay
    eff_cg_decay = blind_vs_opt_cagr_decay if blind_vs_opt_cagr_decay is not None else blind_vs_raw_cagr_decay
    decay_vals = [v for v in (eff_sh_decay, eff_cg_decay) if v is not None]
    worst_decay = round(max(decay_vals), 4) if decay_vals else None

    rejection_reasons: list[str] = []
    if not stage3_blind:
        lifecycle_stage = "OPTIMIZED" if stage2_optimized else "PROTOTYPE"
        ready_for_paper_live = False
    else:
        if contaminated:
            rejection_reasons.append("封存池发生多次重复盲测污染，永久禁止晋升实盘")
        if b_sh is None or b_sh < min_blind_sharpe:
            rejection_reasons.append(f"封存池盲测夏普 {b_sh if b_sh is not None else '—'} < 最低门槛 {min_blind_sharpe:.2f}")
        if b_cg is None or b_cg <= 0.0:
            rejection_reasons.append(f"封存池盲测年化 {b_cg if b_cg is not None else '—'}% 未达正收益")
        if b_dd is not None and b_dd > max_blind_dd:
            rejection_reasons.append(f"封存池盲测最大回撤 {b_dd * 100:.1f}% > 上限 {max_blind_dd * 100:.0f}%")
        if eff_sh_decay is not None and eff_sh_decay > max_decay:
            rejection_reasons.append(f"盲测夏普衰减 {eff_sh_decay * 100:.1f}% > 红线 {max_decay * 100:.0f}%")
        if eff_cg_decay is not None and eff_cg_decay > max_decay:
            rejection_reasons.append(f"盲测年化衰减 {eff_cg_decay * 100:.1f}% > 红线 {max_decay * 100:.0f}%")

        if rejection_reasons:
            lifecycle_stage = "DECAY_REJECTED"
            ready_for_paper_live = False
        else:
            ready_for_paper_live = True
            lifecycle_stage = "PAPER_LIVE_PROMOTED" if paper_live_promoted else "PAPER_LIVE_READY"

    return {
        "lifecycle_stage": lifecycle_stage,
        "ready_for_paper_live": ready_for_paper_live,
        "contaminated": bool(contaminated),
        "opt_sharpe_gain_pct": opt_sharpe_gain_pct,
        "opt_cagr_delta": opt_cagr_delta,
        "overfit_stretch_alert": overfit_stretch_alert,
        "blind_vs_opt_sharpe_decay": blind_vs_opt_sharpe_decay,
        "blind_vs_opt_cagr_decay": blind_vs_opt_cagr_decay,
        "blind_vs_raw_sharpe_decay": blind_vs_raw_sharpe_decay,
        "blind_vs_raw_cagr_decay": blind_vs_raw_cagr_decay,
        "effective_sharpe_decay": eff_sh_decay,
        "effective_cagr_decay": eff_cg_decay,
        "worst_decay": worst_decay,
        "thresholds": {
            "max_blind_decay": max_decay,
            "min_blind_sharpe": min_blind_sharpe,
            "max_blind_drawdown": max_blind_dd,
        },
        "rejection_reasons": rejection_reasons,
    }


def _load_pipeline_rows(conn: sqlite3.Connection, quest_id: str) -> dict[str, dict[str, Any]]:
    ensure_factory_schema(conn)
    rows = conn.execute(
        "SELECT candidate_id, data_json FROM studio_factory_pipeline WHERE quest_id=?",
        (quest_id,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for cid, dj in rows:
        try:
            out[cid] = json.loads(dj)
        except ValueError:
            continue
    return out


def record_pipeline_stage(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidate: dict[str, Any],
    stage: str,
    payload: dict[str, Any],
    actor: str = "local_owner",
) -> dict[str, Any]:
    """Record Stage 2 (downstream optimization) or Stage 3 (one-shot sealed blind test) metrics."""
    ensure_factory_schema(conn)
    if stage not in {"optimized", "blind"}:
        raise _err("invalid_pipeline_stage", "阶段类型仅支持 optimized（下游寻优）或 blind（封存池盲测）。", 422)

    cid = candidate["candidate_id"]
    qid = quest["quest_id"]
    row = conn.execute("SELECT data_json FROM studio_factory_pipeline WHERE candidate_id=?", (cid,)).fetchone()
    record: dict[str, Any] = (
        json.loads(row[0])
        if row
        else {
            "candidate_id": cid,
            "quest_id": qid,
            "stage2_optimized": None,
            "stage3_blind": None,
            "blind_attempt_count": 0,
            "contaminated": False,
            "paper_live_promoted": False,
            "promoted_at": None,
            "promoted_by": None,
            "audit_log": [],
            "created_at": _now(),
        }
    )

    now = _now()
    cagr_pct = _to_float(payload.get("cagr_pct"))
    sharpe = _to_float(payload.get("sharpe"))
    max_dd = _to_float(payload.get("max_drawdown"))
    if max_dd is not None and max_dd > 1.0:
        # Gracefully accept percentage input like 11.4 -> 0.114
        max_dd = round(max_dd / 100.0, 4)
    calmar = _to_float(payload.get("calmar"))
    if calmar is None and cagr_pct is not None and max_dd is not None and max_dd > 1e-6:
        calmar = round(cagr_pct / (max_dd * 100.0), 2)
    net_pnl = _to_float(payload.get("net_pnl_1_5x") if payload.get("net_pnl_1_5x") is not None else payload.get("net_pnl"))

    if stage == "optimized":
        if sharpe is None and cagr_pct is None:
            raise _err("missing_stage_metrics", "录入阶段 2 寻优结果至少需要提供 sharpe 或 cagr_pct。", 422)
        record["stage2_optimized"] = {
            "optimizer_engine": str(payload.get("optimizer_engine") or "wfo_per_stock_optimizer")[:80],
            "eval_window": str(payload.get("eval_window") or "2025-01-01..latest")[:80],
            "lookback_windows": str(payload.get("lookback_windows") or "12/18/24M · 步长3M")[:60],
            "opt_objective": str(payload.get("opt_objective") or "sharpe")[:24],
            "cagr_pct": _round(cagr_pct, 2),
            "sharpe": _round(sharpe, 2),
            "max_drawdown": _round(max_dd, 4),
            "calmar": _round(calmar, 2),
            "net_pnl_1_5x": _round(net_pnl, 2),
            "closed_trades": int(payload.get("closed_trades") or 0),
            "param_dof": int(payload["param_dof"]) if payload.get("param_dof") is not None else None,
            "artifact_ref": str(payload.get("artifact_ref") or "")[:300],
            "notes": str(payload.get("notes") or "")[:1000],
            "recorded_by": actor,
            "recorded_at": now,
        }
        record["audit_log"] = (record.get("audit_log") or [])[-29:] + [
            {"action": "record_stage2_optimized", "actor": actor, "at": now, "sharpe": sharpe, "cagr_pct": cagr_pct}
        ]
    else:
        if sharpe is None or cagr_pct is None:
            raise _err("missing_blind_metrics", "录入阶段 3 封存池盲测结果必须提供 sharpe 和 cagr_pct。", 422)
        prev_attempts = int(record.get("blind_attempt_count") or 0)
        allow_override = bool(payload.get("allow_audit_override"))
        override_reason = str(payload.get("override_reason") or "").strip()
        if prev_attempts >= 1:
            if not allow_override or not override_reason:
                raise _err(
                    "sealed_blind_already_consumed",
                    "防窥探单次锁：该候选已消耗唯一一次封存池盲测机会，禁止重复测试调参；"
                    "若确需事后审计复核，必须显式勾选覆写并填写原因（将永久标记为污染且禁止进实盘）。",
                    409,
                )
            record["contaminated"] = True
            record["paper_live_promoted"] = False

        record["blind_attempt_count"] = prev_attempts + 1
        record["stage3_blind"] = {
            "sealed_pool_name": str(payload.get("sealed_pool_name") or "osc-b2-sealed60")[:80],
            "sealed_pool_sha256": str(payload.get("sealed_pool_sha256") or "")[:80],
            "eval_window": str(payload.get("eval_window") or "2025-01-01..latest")[:80],
            "cagr_pct": _round(cagr_pct, 2),
            "sharpe": _round(sharpe, 2),
            "max_drawdown": _round(max_dd, 4),
            "calmar": _round(calmar, 2),
            "net_pnl_1_5x": _round(net_pnl, 2),
            "closed_trades": int(payload.get("closed_trades") or 0),
            "artifact_ref": str(payload.get("artifact_ref") or "")[:300],
            "notes": str(payload.get("notes") or "")[:1000],
            "attempt_index": record["blind_attempt_count"],
            "override_reason": override_reason[:300] if prev_attempts >= 1 else "",
            "recorded_by": actor,
            "recorded_at": now,
        }
        record["audit_log"] = (record.get("audit_log") or [])[-29:] + [
            {
                "action": "record_stage3_blind",
                "actor": actor,
                "at": now,
                "attempt": record["blind_attempt_count"],
                "contaminated": bool(record["contaminated"]),
                "sharpe": sharpe,
                "cagr_pct": cagr_pct,
            }
        ]

    returns_map = load_quest_returns(conn, qid)
    stage1 = _extract_stage1_raw(candidate, returns_map.get(cid))
    decay = compute_decay_report(
        stage1,
        record.get("stage2_optimized"),
        record.get("stage3_blind"),
        contaminated=bool(record.get("contaminated")),
        paper_live_promoted=bool(record.get("paper_live_promoted")),
        gates_cfg=quest.get("gates") or {},
    )
    if not decay["ready_for_paper_live"]:
        record["paper_live_promoted"] = False
    record["lifecycle_stage"] = decay["lifecycle_stage"]
    record["updated_at"] = now

    conn.execute(
        """INSERT INTO studio_factory_pipeline(candidate_id, quest_id, lifecycle_stage, paper_live_promoted, contaminated, updated_at, data_json)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(candidate_id) DO UPDATE SET
             lifecycle_stage=excluded.lifecycle_stage,
             paper_live_promoted=excluded.paper_live_promoted,
             contaminated=excluded.contaminated,
             updated_at=excluded.updated_at,
             data_json=excluded.data_json""",
        (
            cid,
            qid,
            record["lifecycle_stage"],
            1 if record.get("paper_live_promoted") else 0,
            1 if record.get("contaminated") else 0,
            now,
            json.dumps(record, ensure_ascii=False),
        ),
    )
    return {
        "candidate_id": cid,
        "name": candidate.get("name"),
        "stage1_raw": stage1,
        "stage2_optimized": record.get("stage2_optimized"),
        "stage3_blind": record.get("stage3_blind"),
        "blind_attempt_count": int(record.get("blind_attempt_count") or 0),
        "contaminated": bool(record.get("contaminated")),
        "paper_live_promoted": bool(record.get("paper_live_promoted")),
        "promoted_at": record.get("promoted_at"),
        "decay": decay,
        "lifecycle_stage": decay["lifecycle_stage"],
    }


def promote_pipeline_candidate(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidate: dict[str, Any],
    promote: bool = True,
    note: str = "",
    actor: str = "local_owner",
) -> dict[str, Any]:
    """Promote a low-decay blind-verified strategy into the Paper/Live Ready pool (or demote)."""
    ensure_factory_schema(conn)
    cid = candidate["candidate_id"]
    qid = quest["quest_id"]
    row = conn.execute("SELECT data_json FROM studio_factory_pipeline WHERE candidate_id=?", (cid,)).fetchone()
    if not row:
        raise _err("pipeline_stage3_required", "该候选尚未完成阶段 3 封存池盲测，禁止直接晋升模拟/实盘池。", 409)
    record = json.loads(row[0])
    returns_map = load_quest_returns(conn, qid)
    stage1 = _extract_stage1_raw(candidate, returns_map.get(cid))
    decay = compute_decay_report(
        stage1,
        record.get("stage2_optimized"),
        record.get("stage3_blind"),
        contaminated=bool(record.get("contaminated")),
        paper_live_promoted=False,
        gates_cfg=quest.get("gates") or {},
    )
    if promote and not decay["ready_for_paper_live"]:
        reasons = "；".join(decay["rejection_reasons"] or ["尚未通过阶段 3 封存池低衰减盲测"])
        raise _err("not_ready_for_paper_live", f"不满足准模拟/实盘门槛：{reasons}", 409)

    now = _now()
    record["paper_live_promoted"] = bool(promote)
    record["promoted_at"] = now if promote else None
    record["promoted_by"] = actor if promote else None
    record["promotion_note"] = str(note or "")[:400]
    record["audit_log"] = (record.get("audit_log") or [])[-29:] + [
        {"action": "promote_paper_live" if promote else "demote_paper_live", "actor": actor, "at": now, "note": str(note or "")[:200]}
    ]
    decay_after = compute_decay_report(
        stage1,
        record.get("stage2_optimized"),
        record.get("stage3_blind"),
        contaminated=bool(record.get("contaminated")),
        paper_live_promoted=bool(record["paper_live_promoted"]),
        gates_cfg=quest.get("gates") or {},
    )
    record["lifecycle_stage"] = decay_after["lifecycle_stage"]
    record["updated_at"] = now

    conn.execute(
        """UPDATE studio_factory_pipeline
           SET lifecycle_stage=?, paper_live_promoted=?, updated_at=?, data_json=?
           WHERE candidate_id=?""",
        (
            record["lifecycle_stage"],
            1 if record["paper_live_promoted"] else 0,
            now,
            json.dumps(record, ensure_ascii=False),
            cid,
        ),
    )
    return {
        "candidate_id": cid,
        "name": candidate.get("name"),
        "stage1_raw": stage1,
        "stage2_optimized": record.get("stage2_optimized"),
        "stage3_blind": record.get("stage3_blind"),
        "blind_attempt_count": int(record.get("blind_attempt_count") or 0),
        "contaminated": bool(record.get("contaminated")),
        "paper_live_promoted": bool(record.get("paper_live_promoted")),
        "promoted_at": record.get("promoted_at"),
        "promotion_note": record.get("promotion_note") or "",
        "decay": decay_after,
        "lifecycle_stage": decay_after["lifecycle_stage"],
    }


def build_factory_overview(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble full Strategy Factory dashboard snapshot (all 3 guardrails in one read)."""
    ensure_factory_schema(conn)
    qid = quest["quest_id"]
    trial_budget = get_trial_budget_state(conn, quest=quest, candidates=candidates, next_trial_offset=0)
    corr_matrix = build_correlation_matrix(conn, quest=quest, candidates=candidates)
    returns_map = load_quest_returns(conn, qid)
    pipe_map = _load_pipeline_rows(conn, qid)

    # Include every GO champion, delivery-selected candidate, or any candidate with recorded pipeline progress
    pipeline_candidates = [
        c
        for c in candidates
        if c.get("verdict") == "GO" or c.get("selected_for_delivery") or c.get("candidate_id") in pipe_map
    ]
    # Also compute live max correlation vs other champions in matrix for each pipeline item
    idx_by_cid = {n["candidate_id"]: i for i, n in enumerate(corr_matrix["nodes"])}
    mat = corr_matrix["matrix"]

    items: list[dict[str, Any]] = []
    stage_counts = {
        "PROTOTYPE": 0,
        "OPTIMIZED": 0,
        "PAPER_LIVE_READY": 0,
        "PAPER_LIVE_PROMOTED": 0,
        "DECAY_REJECTED": 0,
    }
    blind_decays: list[float] = []

    for c in pipeline_candidates:
        cid = c["candidate_id"]
        rec = pipe_map.get(cid) or {}
        stage1 = _extract_stage1_raw(c, returns_map.get(cid))
        # Enrich max_corr from current matrix if not already recorded on candidate
        if stage1.get("max_corr") is None and cid in idx_by_cid:
            row_i = idx_by_cid[cid]
            others = [mat[row_i][j] for j in range(len(mat)) if j != row_i and mat[row_i][j] is not None]
            if others:
                stage1["max_corr"] = round(max(others), 4)
        decay = compute_decay_report(
            stage1,
            rec.get("stage2_optimized"),
            rec.get("stage3_blind"),
            contaminated=bool(rec.get("contaminated")),
            paper_live_promoted=bool(rec.get("paper_live_promoted")),
            gates_cfg=quest.get("gates") or {},
        )
        st = decay["lifecycle_stage"]
        stage_counts[st] = stage_counts.get(st, 0) + 1
        if decay.get("effective_sharpe_decay") is not None:
            blind_decays.append(float(decay["effective_sharpe_decay"]))
        items.append(
            {
                "candidate_id": cid,
                "name": c.get("name") or cid,
                "verdict": c.get("verdict"),
                "score": float(c.get("score") or 0.0),
                "cross_domain_lens": c.get("cross_domain_lens") or "",
                "route_label": (c.get("provenance") or {}).get("route_label") or "外部导入",
                "selected_for_delivery": bool(c.get("selected_for_delivery")),
                "spec": c.get("spec") or {},
                "stage1_raw": stage1,
                "stage2_optimized": rec.get("stage2_optimized"),
                "stage3_blind": rec.get("stage3_blind"),
                "blind_attempt_count": int(rec.get("blind_attempt_count") or 0),
                "contaminated": bool(rec.get("contaminated")),
                "paper_live_promoted": bool(rec.get("paper_live_promoted")),
                "promoted_at": rec.get("promoted_at"),
                "promotion_note": rec.get("promotion_note") or "",
                "decay": decay,
                "lifecycle_stage": st,
            }
        )

    stage_order = {"PAPER_LIVE_PROMOTED": 5, "PAPER_LIVE_READY": 4, "OPTIMIZED": 3, "PROTOTYPE": 2, "DECAY_REJECTED": 1}
    items.sort(key=lambda x: (stage_order.get(x["lifecycle_stage"], 0), x["score"]), reverse=True)

    # Count orthogonality rejections across all candidates on this quest
    ortho_blocked = sum(
        1
        for c in candidates
        if (((c.get("evaluation") or {}).get("factory_gates") or {}).get("orthogonality") or {}).get("status")
        == "REDUNDANT_CORRELATED"
    )
    budget_blocked = sum(
        1
        for c in candidates
        if (((c.get("evaluation") or {}).get("factory_gates") or {}).get("trial_budget") or {}).get("enforced")
        and not (((c.get("evaluation") or {}).get("factory_gates") or {}).get("trial_budget") or {}).get("passed", True)
    )

    return {
        "quest_id": qid,
        "applicable": is_strategy_quest(quest),
        "trial_budget": trial_budget,
        "orthogonality": {
            **corr_matrix,
            "redundant_blocked_count": ortho_blocked,
            "budget_blocked_count": budget_blocked,
        },
        "pipeline": {
            "items": items,
            "counts": stage_counts,
            "total_prototypes": len(items),
            "paper_live_pool_count": stage_counts["PAPER_LIVE_READY"] + stage_counts["PAPER_LIVE_PROMOTED"],
            "avg_blind_sharpe_decay": round(sum(blind_decays) / len(blind_decays), 4) if blind_decays else None,
        },
    }


def format_factory_prompt_section(overview: dict[str, Any]) -> str:
    """Build concise prompt guidance section nudging LLMs toward orthogonal families & respecting trial budget."""
    if not overview.get("applicable"):
        return ""
    tb = overview.get("trial_budget") or {}
    ortho = overview.get("orthogonality") or {}
    lines = [
        f"- **开发池试验预算（防刷榜衰减）**：已累计消耗 {tb.get('trials_used', 0)}/{tb.get('soft_cap', 20)} 次试验"
        f"（状态 `{tb.get('budget_status', 'healthy')}`），当前多重检验夏普扣减 `-{tb.get('sharpe_haircut', 0):.2f}`、"
        f"晋升综合分溢价 `+{tb.get('score_penalty', 0):.1f}`；校正后夏普须 `>= {tb.get('min_deflated_sharpe', 0.20):.2f}`。",
        f"- **正交性/低相关家族门控**：新候选与现有冠军池日收益相关系数须 `<= {ortho.get('threshold', DEFAULT_MAX_CHAMPION_CORR):.2f}`"
        " 才能作为独立互补新家族晋级 GO；禁止围绕现有冠军做微调换皮，若与既有冠军高相关须显著超越其综合分（含防刷榜溢价）才允许同族替代。",
    ]
    families = ortho.get("families") or []
    if families:
        fam_desc = "；".join(
            f"{f['family_id']}={f['lead_name']}(成员{f['size']}个, 最高分{f['lead_score']:.1f})"
            for f in families[:5]
        )
        lines.append(f"- **已有冠军家族（请刻意寻找与之风格/节奏/因子正交的新家族）**：{fam_desc}")
    return "## 策略工厂护栏（正交低相关 + 试验预算防刷榜）\n" + "\n".join(lines)
