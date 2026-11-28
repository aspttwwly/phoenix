"""Cross-quest & multi-layer lineage DAG builder for Phoenix Research Studio 3D Chamber.

100% data-driven (zero hardcoded candidate IDs, zero hardcoded performance numbers, zero title substring guesses):
  * Stage 0 (ORIGIN)     : Participating model families (dynamically discovered)
  * Stage 1 (SIEVE)      : Initial divergence & first-order gate screening
  * Stage 2 (ABLATION)   : Iterative refinement, control ablations & robustness plateaus
  * Stage 3 (GENERALIZE) : Cross-pool naked exams, falsification pivots & orthogonal engines
  * Stage 4 (SHADOW)     : Hash-locked forward shadow paper books & persisted portfolio evaluations

Persisted `studio_portfolio_evaluations` table stores computed multi-engine portfolio evaluations
(including sample_tag: IS / OOS / HOLDOUT, all-day correlation, and co-invested correlation).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .model_governance import canonical_model_key, infer_family, resolve_model_snapshot
from .store import _id, _now

LINEAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_portfolio_evaluations (
    eval_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
"""

STAGE_DEFS: tuple[dict[str, Any], ...] = (
    {"stage": 0, "key": "origin", "label": "L0 · 起点与模型源", "short": "L0 模型源", "desc": "各参与模型家族的发散起点"},
    {"stage": 1, "key": "sieve", "label": "L1 · 一阶发散与初筛", "short": "L1 初筛", "desc": "首轮跨界假设与验证器初筛"},
    {"stage": 2, "key": "ablation", "label": "L2 · 消融精炼与高原", "short": "L2 消融/高原", "desc": "基于前代晶体的对照消融、多轮迭代与 6 年压力审计"},
    {"stage": 3, "key": "generalize", "label": "L3 · 跨池泛化与正交破局", "short": "L3 跨池/正交", "desc": "独立未见大池裸考、证伪转向与低相关第二引擎验证"},
    {"stage": 4, "key": "shadow", "label": "L4 · 前向影子与组合评估", "short": "L4 影子/组合", "desc": "SHA-256 锁定前向盲测账本与数据驱动多引擎组合评估"},
)


def ensure_lineage_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(LINEAGE_SCHEMA)


def save_portfolio_evaluation(conn: sqlite3.Connection, record: dict[str, Any]) -> dict[str, Any]:
    ensure_lineage_schema(conn)
    eval_id = str(record.get("eval_id") or _id("peval"))
    now = str(record.get("created_at") or _now())
    payload = {**record, "eval_id": eval_id, "created_at": now}
    conn.execute(
        """INSERT INTO studio_portfolio_evaluations(eval_id, created_at, data_json)
           VALUES(?,?,?)
           ON CONFLICT(eval_id) DO UPDATE SET created_at=excluded.created_at, data_json=excluded.data_json""",
        (eval_id, now, json.dumps(payload, ensure_ascii=False)),
    )
    conn.commit()
    return payload


def list_portfolio_evaluations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    ensure_lineage_schema(conn)
    rows = conn.execute("SELECT data_json FROM studio_portfolio_evaluations ORDER BY created_at ASC").fetchall()
    return [json.loads(r[0]) for r in rows]


def _infer_stage(cand: dict[str, Any], quest: dict[str, Any]) -> int:
    lin = cand.get("lineage") or {}
    if isinstance(lin.get("stage"), int) and 0 <= lin["stage"] <= 4:
        return int(lin["stage"])
    q_default = quest.get("lineage_stage_default")
    if isinstance(q_default, int) and 1 <= q_default <= 4:
        return int(q_default)
    if int(cand.get("round_index") or 0) >= 2:
        return 2
    return 1


def _metric_summary(cand: dict[str, Any]) -> dict[str, Any]:
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    oos = ev.get("oos_validation") or {}
    ho = ev.get("holdout_validation") or {}
    rob = cand.get("robustness_audit") or {}
    jev = cand.get("jev_sentinel") or {}
    return {
        "main_1_5x": m.get("stress_1_5x_net_pnl"),
        "main_net": m.get("net_pnl"),
        "main_dd": m.get("max_drawdown"),
        "main_trades": m.get("closed_trades"),
        "main_win_rate": m.get("win_rate"),
        "main_payoff": m.get("realized_payoff"),
        "oos_passed": oos.get("passed") if oos.get("status") == "ok" else None,
        "oos_1_5x": oos.get("stress_1_5x_net_pnl"),
        "oos_dd": oos.get("max_drawdown"),
        "oos_subwindows": oos.get("positive_subwindows"),
        "holdout_passed": ho.get("passed") if ho.get("status") == "ok" else None,
        "holdout_6yr_1_5x": ho.get("stress_1_5x_net_pnl"),
        "holdout_dd": ho.get("max_drawdown"),
        "holdout_oos_20_24": ho.get("oos_20_24_1_5x"),
        "robustness_label": rob.get("label"),
        "robustness_summary": rob.get("summary"),
        "full_6yr_net": (rob.get("full") or {}).get("net"),
        "plateau_share": (rob.get("plateau") or {}).get("both_positive_share"),
        "jev_tag": jev.get("verdict_tag") if jev.get("status") == "ok" else None,
        "summary": ev.get("summary") or "",
        "failures": (ev.get("failure_reasons") or [])[:4],
    }


def _norm_score_y(verdict: str, score: float, rob_label: str | None) -> float:
    if verdict == "FAIL_CLOSED":
        return -0.92
    if verdict == "NO_EFFECT":
        return max(-0.82, min(-0.22, -0.55 + (score / 180.0)))
    base = max(-0.35, min(0.78, (score - 35.0) / 95.0))
    if verdict == "GO":
        base = max(base, 0.58) + 0.16
    if rob_label == "ROBUST":
        base += 0.12
    elif rob_label == "FRAGILE":
        base -= 0.18
    return round(max(-0.95, min(0.96, base)), 3)


def build_lineage_graph(
    conn: sqlite3.Connection,
    *,
    quest_id: str | None = None,
    scope: str = "all",
) -> dict[str, Any]:
    """Assemble a 100% data-driven 3D multi-layer lineage DAG across one quest or all quests."""
    ensure_lineage_schema(conn)
    q_rows = conn.execute("SELECT quest_id, data_json FROM studio_quests ORDER BY updated_at ASC").fetchall()
    quests_by_id: dict[str, dict[str, Any]] = {r[0]: json.loads(r[1]) for r in q_rows}
    if scope == "quest" and quest_id and quest_id in quests_by_id:
        active_qids = {quest_id}
    else:
        active_qids = set(quests_by_id.keys())

    c_rows = conn.execute("SELECT quest_id, data_json FROM studio_candidates ORDER BY created_at ASC").fetchall()
    cands: list[dict[str, Any]] = []
    cand_by_id: dict[str, dict[str, Any]] = {}
    for qid, raw in c_rows:
        if qid not in active_qids:
            continue
        c = json.loads(raw)
        cands.append(c)
        cand_by_id[c["candidate_id"]] = c

    shadow_tracks: list[dict[str, Any]] = []
    try:
        s_rows = conn.execute("SELECT quest_id, data_json FROM studio_shadow_tracks ORDER BY created_at ASC").fetchall()
        for qid, raw in s_rows:
            if qid in active_qids:
                shadow_tracks.append(json.loads(raw))
    except sqlite3.OperationalError:
        pass

    portfolio_evals = list_portfolio_evaluations(conn)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    origin_nodes: dict[str, dict[str, Any]] = {}

    def ensure_origin(fam_key: str, display_name: str, color: str) -> str:
        nid = f"origin:{fam_key}"
        if nid not in origin_nodes:
            node = {
                "id": nid,
                "kind": "origin",
                "quest_id": quest_id or "",
                "quest_title": "多模型发散源",
                "stage": 0,
                "name": display_name,
                "model_key": fam_key,
                "model_label": display_name,
                "model_snapshot": display_name,
                "family": fam_key,
                "color": color,
                "verdict": "ORIGIN",
                "robustness": None,
                "score": 50.0,
                "y_norm": 0.0,
                "created_at": "",
                "lineage_source": "recorded",
                "branch_reason": f"参与发散/迭代的模型家族：{display_name}",
                "hypothesis": "按固定研究岗位参与跨界发散与消融迭代。",
                "metrics": {},
            }
            origin_nodes[nid] = node
            nodes.append(node)
        return nid

    # 1. Build candidate nodes & lineage edges (also ensure every participating model family appears in L0!)
    for c in cands:
        cid = c["candidate_id"]
        qid = c["quest_id"]
        q = quests_by_id.get(qid) or {}
        prov = c.get("provenance") or {}
        mkey = canonical_model_key(
            route_id=prov.get("route_id"),
            route_label=prov.get("route_label") or prov.get("source_label"),
            actual_model=prov.get("actual_model"),
            requested_model=prov.get("requested_model"),
        )
        raw_label = str(prov.get("route_label") or prov.get("source_label") or prov.get("actual_model") or mkey)
        disp = raw_label.split("·")[0].strip()[:26] or mkey
        fam_key, fam_label, color = infer_family(f"{mkey} {raw_label}")
        stage = _infer_stage(c, q)
        lin = c.get("lineage") or {}
        lin_source = str(lin.get("source") or "recorded")
        rob_label = (c.get("robustness_audit") or {}).get("label")
        score = float(c.get("score") or 0.0)
        verdict = str(c.get("verdict") or "PENDING")

        # Register every participating model family on L0 so all models (Gemini/DeepSeek/GPT/Qwen/etc.) are visible
        origin_id = ensure_origin(fam_key, fam_label, color)

        nodes.append(
            {
                "id": cid,
                "kind": "candidate",
                "quest_id": qid,
                "quest_title": str(q.get("title") or qid)[:48],
                "verifier_id": str(q.get("verifier_id") or ""),
                "stage": stage,
                "round_index": int(c.get("round_index") or 0),
                "name": c.get("name") or cid,
                "model_key": mkey,
                "model_label": disp,
                "model_snapshot": prov.get("model_snapshot") or resolve_model_snapshot(prov, c.get("created_at")),
                "family": fam_key,
                "color": color,
                "verdict": verdict,
                "robustness": rob_label,
                "score": round(score, 2),
                "y_norm": _norm_score_y(verdict, score, rob_label),
                "created_at": c.get("created_at") or "",
                "cross_domain_lens": c.get("cross_domain_lens") or "",
                "hypothesis": c.get("hypothesis") or "",
                "lineage_source": lin_source,
                "branch_reason": str(lin.get("branch_reason") or "").strip(),
                "metrics": _metric_summary(c),
            }
        )

        explicit_parents = [p for p in (lin.get("parent_ids") or []) if p in cand_by_id]
        edge_kind = str(lin.get("edge_kind") or ("diverge" if stage <= 1 else "refine"))
        if explicit_parents:
            for pid in explicit_parents:
                edges.append(
                    {
                        "id": f"e:{pid}->{cid}",
                        "source": pid,
                        "target": cid,
                        "kind": edge_kind,
                        "lineage_source": lin_source,
                        "label": str(lin.get("edge_label") or ""),
                    }
                )
            # Connect Stage 1 candidates from a different model family subtly to their L0 emitter too
            if stage == 1 and all(
                infer_family(
                    f"{(cand_by_id[p].get('provenance') or {}).get('route_id', '')} {(cand_by_id[p].get('provenance') or {}).get('route_label', '')}"
                )[0]
                != fam_key
                for p in explicit_parents
            ):
                edges.append(
                    {
                        "id": f"e:{origin_id}->{cid}",
                        "source": origin_id,
                        "target": cid,
                        "kind": "model_emit",
                        "lineage_source": "recorded",
                        "label": fam_label,
                    }
                )
        else:
            edges.append(
                {
                    "id": f"e:{origin_id}->{cid}",
                    "source": origin_id,
                    "target": cid,
                    "kind": "diverge",
                    "lineage_source": lin_source,
                    "label": "",
                }
            )

    # 2. Layer-4 Forward Shadow Tracking nodes (100% from SQLite studio_shadow_tracks)
    for idx, tr in enumerate(shadow_tracks):
        tid = tr["track_id"]
        lr = tr.get("last_refresh") or {}
        entries = tr.get("entries") or []
        valid_parents = [e["candidate_id"] for e in entries if e.get("candidate_id") in cand_by_id]
        if not valid_parents:
            continue
        nodes.append(
            {
                "id": tid,
                "kind": "shadow",
                "quest_id": tr.get("quest_id") or "",
                "quest_title": "前向影子盲测账本",
                "stage": 4,
                "name": tr.get("label") or f"影子跟踪 · {tr.get('start_date')}",
                "model_key": "shadow-paper-book",
                "model_label": f"SHA-256 锁定自 {tr.get('start_date')} · engine={tr.get('engine_version') or 'v1'}",
                "model_snapshot": f"shadow@{str(tr.get('start_date') or '')[:7]}",
                "family": "shadow",
                "color": "#0e7490",
                "verdict": "SHADOW",
                "robustness": "LOCKED",
                "score": 115.0 + idx * 4.0,
                "y_norm": 0.62 if idx == 0 else 0.86,
                "created_at": tr.get("locked_at") or tr.get("created_at") or "",
                "lineage_source": "recorded",
                "hypothesis": lr.get("status_note") or f"自 {tr.get('start_date')} 锁定 {len(entries)} 支策略进行不可篡改前向盲测。",
                "branch_reason": f"锁定 {len(entries)} 核（{' / '.join(e['name'][:14] for e in entries)}）进入真实日线前向验证。",
                "metrics": {
                    "forward_days": lr.get("forward_days", 0),
                    "snapshot_date": lr.get("snapshot_date"),
                    "last_data_day": lr.get("last_data_day"),
                    "entries_count": len(entries),
                    "summary": lr.get("status_note") or "",
                },
            }
        )
        for e in entries:
            pid = e.get("candidate_id")
            if pid in cand_by_id:
                edges.append(
                    {
                        "id": f"e:{pid}->{tid}",
                        "source": pid,
                        "target": tid,
                        "kind": "shadow_lock",
                        "lineage_source": "recorded",
                        "label": "主线锁定" if e.get("role") == "primary" else "挑战锁定",
                    }
                )

    # 3. Layer-4 Data-Driven Portfolio Evaluations (100% from SQLite studio_portfolio_evaluations)
    for idx, pev in enumerate(portfolio_evals):
        comps = pev.get("components") or []
        valid_comps = [cp for cp in comps if cp.get("candidate_id") in cand_by_id]
        if not valid_comps:
            continue
        if scope == "quest" and len(valid_comps) < len(comps):
            continue
        pid_node = pev["eval_id"]
        sample_tag = str(pev.get("sample_tag") or "IS").upper()
        metrics = pev.get("metrics") or {}
        nodes.append(
            {
                "id": pid_node,
                "kind": "synergy",
                "quest_id": valid_comps[0].get("quest_id") or "",
                "quest_title": f"组合评估（{sample_tag}）",
                "stage": 4,
                "name": f"{pev.get('name') or pid_node} [{sample_tag}]",
                "model_key": "portfolio-eval",
                "model_label": f"样本属性：{sample_tag}",
                "model_snapshot": f"portfolio-{sample_tag.lower()}@{str(pev.get('created_at') or '')[:7]}",
                "family": "synergy",
                "color": "#7c3aed" if sample_tag == "HOLDOUT" else "#9a5b13",
                "verdict": "SYNERGY",
                "robustness": sample_tag,
                "score": float(metrics.get("calmar") or 0.0) * 100.0,
                "y_norm": round(max(-0.5, min(0.45, 0.28 - idx * 0.28)), 3),
                "created_at": pev.get("created_at") or "",
                "lineage_source": "recorded",
                "hypothesis": str(pev.get("notes") or ""),
                "branch_reason": str(pev.get("summary") or ""),
                "metrics": {
                    "full_6yr_net": metrics.get("net_1_5x"),
                    "main_dd": metrics.get("max_drawdown"),
                    "corr_all_days": metrics.get("corr_all_days"),
                    "corr_co_invested": metrics.get("corr_co_invested"),
                    "sample_tag": sample_tag,
                    "summary": str(pev.get("summary") or ""),
                },
            }
        )
        for cp in valid_comps:
            cid = cp["candidate_id"]
            w_pct = int(round(float(cp.get("weight") or 0.0) * 100))
            edges.append(
                {
                    "id": f"e:{cid}->{pid_node}",
                    "source": cid,
                    "target": pid_node,
                    "kind": "synergy",
                    "lineage_source": "recorded",
                    "label": f"{cp.get('role') or '成分'} {w_pct}%",
                }
            )

    # 4. Deterministic Z-axis layout within each stage
    by_stage: dict[int, list[dict[str, Any]]] = {s["stage"]: [] for s in STAGE_DEFS}
    for n in nodes:
        by_stage.setdefault(n["stage"], []).append(n)

    node_z: dict[str, float] = {}
    for st, bucket in by_stage.items():
        bucket.sort(key=lambda x: (x.get("quest_id") or "", x.get("family") or "", -(x.get("score") or 0.0), x["id"]))
        count = len(bucket)
        for idx, n in enumerate(bucket):
            z = 0.0 if count == 1 else ((idx / (count - 1)) * 2.0 - 1.0)
            n["z_norm"] = round(z, 3)
            node_z[n["id"]] = n["z_norm"]

    parent_map: dict[str, list[str]] = {}
    for e in edges:
        if e.get("kind") != "model_emit":
            parent_map.setdefault(e["target"], []).append(e["source"])
    for st in (1, 2, 3, 4):
        bucket = by_stage.get(st) or []
        if len(bucket) <= 1:
            continue

        def avg_pz(node: dict[str, Any]) -> float:
            ps = parent_map.get(node["id"]) or []
            vals = [node_z[p] for p in ps if p in node_z]
            return sum(vals) / len(vals) if vals else node["z_norm"]

        bucket.sort(key=lambda x: (avg_pz(x), -(x.get("score") or 0.0), x["id"]))
        count = len(bucket)
        for idx, n in enumerate(bucket):
            z = ((idx / (count - 1)) * 2.0 - 1.0) * 0.92
            n["z_norm"] = round(z, 3)
            node_z[n["id"]] = n["z_norm"]

    stage_summary = [{**sd, "count": len(by_stage.get(sd["stage"]) or [])} for sd in STAGE_DEFS]
    return {
        "scope": scope,
        "quest_id": quest_id,
        "stages": stage_summary,
        "nodes": nodes,
        "edges": edges,
        "counts": {
            "nodes": len(nodes),
            "edges": len(edges),
            "quests": len(active_qids),
            "go": sum(1 for n in nodes if n["verdict"] == "GO"),
            "robust": sum(1 for n in nodes if n.get("robustness") == "ROBUST"),
            "shadows": sum(1 for n in nodes if n["kind"] == "shadow"),
            "portfolios": sum(1 for n in nodes if n["kind"] == "synergy"),
        },
    }
