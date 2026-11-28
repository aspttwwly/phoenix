"""Cross-quest & multi-layer lineage DAG builder for Phoenix Research Studio 3D Chamber.

Models scientific discovery as a multi-stage branching & pruning DAG:
  * Stage 0 (ORIGIN)     : Quest / model origin emitters
  * Stage 1 (SIEVE)      : Initial divergence & first-order gate screening
  * Stage 2 (ABLATION)   : Iterative refinement, control ablations & robustness plateaus
  * Stage 3 (GENERALIZE) : Cross-pool naked exams, falsification pivots & orthogonal engines
  * Stage 4 (SHADOW)     : Hash-locked forward shadow paper books & dual-engine delivery

Every candidate may carry an explicit `lineage` dict:
  {
    "parent_ids": ["scnd_...", ...],
    "stage": 1..4,
    "edge_kind": "diverge" | "refine" | "falsify_pivot" | "cross_pool" | "shadow_lock" | "synergy",
    "branch_reason": "Short factual explanation of why this branch was created"
  }
When `lineage` is absent on future quests, deterministic stage & origin rules are inferred cleanly.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .model_governance import canonical_model_key, infer_family, resolve_model_snapshot

STAGE_DEFS: tuple[dict[str, Any], ...] = (
    {"stage": 0, "key": "origin", "label": "L0 · 起点与发射源", "short": "L0 起源", "desc": "多模型发散起点与课题契约锚点"},
    {"stage": 1, "key": "sieve", "label": "L1 · 一阶发散与初筛", "short": "L1 初筛", "desc": "首轮跨界假设与验证器五道门初筛"},
    {"stage": 2, "key": "ablation", "label": "L2 · 消融精炼与高原", "short": "L2 消融/高原", "desc": "基于前代晶体的对照消融、多轮迭代与 6 年 ROBUST 压力审计"},
    {"stage": 3, "key": "generalize", "label": "L3 · 跨池泛化与正交破局", "short": "L3 跨池/正交", "desc": "独立未见大池裸考、证伪转向与低相关第二引擎突破"},
    {"stage": 4, "key": "shadow", "label": "L4 · 前向影子与交付", "short": "L4 影子/交付", "desc": "SHA-256 锁定前向盲测账本与正交双引擎组合交付"},
)


def _infer_stage(cand: dict[str, Any], quest: dict[str, Any]) -> int:
    lin = cand.get("lineage") or {}
    if isinstance(lin.get("stage"), int) and 0 <= lin["stage"] <= 4:
        return int(lin["stage"])
    vid = str(quest.get("verifier_id") or "")
    title = str(quest.get("title") or "")
    if vid == "right_trend_v1" or "B2" in title or "B1" in title:
        return 3
    if int(cand.get("round_index") or 0) >= 2:
        return 2
    return 1


def _metric_summary(cand: dict[str, Any]) -> dict[str, Any]:
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    oos = ev.get("oos_validation") or {}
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
        "robustness_label": rob.get("label"),
        "robustness_summary": rob.get("summary"),
        "full_6yr_net": (rob.get("full") or {}).get("net"),
        "plateau_share": (rob.get("plateau") or {}).get("both_positive_share"),
        "jev_tag": jev.get("verdict_tag") if jev.get("status") == "ok" else None,
        "summary": ev.get("summary") or "",
        "failures": (ev.get("failure_reasons") or [])[:4],
    }


def _norm_score_y(verdict: str, score: float, rob_label: str | None) -> float:
    """Normalize vertical Y height into [-1.0, 1.0] for clean 3D visual stratification."""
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
    """Assemble a 3D-ready multi-layer lineage DAG across one quest or all quests."""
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

    # Shadow tracks table may not exist in freshly initialized stores
    shadow_tracks: list[dict[str, Any]] = []
    try:
        s_rows = conn.execute("SELECT quest_id, data_json FROM studio_shadow_tracks ORDER BY created_at ASC").fetchall()
        for qid, raw in s_rows:
            if qid in active_qids:
                shadow_tracks.append(json.loads(raw))
    except sqlite3.OperationalError:
        pass

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    origin_nodes_created: dict[str, dict[str, Any]] = {}

    def ensure_origin(model_key: str, display_name: str, color: str, family: str) -> str:
        nid = f"origin:{model_key}"
        if nid not in origin_nodes_created:
            node = {
                "id": nid,
                "kind": "origin",
                "quest_id": quest_id or "",
                "quest_title": "多模型发散源",
                "stage": 0,
                "name": display_name,
                "model_key": model_key,
                "model_label": display_name,
                "model_snapshot": display_name,
                "family": family,
                "color": color,
                "verdict": "ORIGIN",
                "robustness": None,
                "score": 50.0,
                "y_norm": 0.0,
                "created_at": "",
                "branch_reason": f"模型发射源：{display_name}",
                "hypothesis": "按固定研究岗位参与跨界发散与消融迭代。",
                "metrics": {},
            }
            origin_nodes_created[nid] = node
            nodes.append(node)
        return nid

    # 1. Build candidate nodes & lineage edges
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
        rob_label = (c.get("robustness_audit") or {}).get("label")
        score = float(c.get("score") or 0.0)
        verdict = str(c.get("verdict") or "PENDING")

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
                "branch_reason": str(lin.get("branch_reason") or "").strip(),
                "metrics": _metric_summary(c),
            }
        )

        # Parent edges (explicit lineage parents if present & in scope, else origin emitter)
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
                        "label": str(lin.get("edge_label") or ""),
                    }
                )
        else:
            origin_id = ensure_origin(mkey, fam_label if fam_key in {"gemini", "deepseek", "gpt", "qwen", "claude"} else disp, color, fam_key)
            edges.append(
                {
                    "id": f"e:{origin_id}->{cid}",
                    "source": origin_id,
                    "target": cid,
                    "kind": "diverge",
                    "label": "",
                }
            )

    # 2. Add Layer-4 Forward Shadow Tracking nodes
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
                "model_label": f"SHA-256 锁定自 {tr.get('start_date')}",
                "model_snapshot": f"shadow@{str(tr.get('start_date') or '')[:7]}",
                "family": "shadow",
                "color": "#0e7490",
                "verdict": "SHADOW",
                "robustness": "LOCKED",
                "score": 115.0 + idx * 4.0,
                "y_norm": 0.62 if idx == 0 else 0.86,
                "created_at": tr.get("locked_at") or tr.get("created_at") or "",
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
                        "label": "主线锁定" if e.get("role") == "primary" else "挑战锁定",
                    }
                )

    # 3. Add cross-quest Left+Right Dual-Engine Synergy delivery node when both Quest #1 GO & Quest #3 ROBUST are in scope
    left_go_id = "scnd_a8a17b2a8db84134b41a864e5bfd6c5c"
    right_rob_id = "scnd_a2c369cf7a7945f2a15e3d4c8fd0f98d"
    right_gpt_id = "scnd_feb07e7ba8d14b189aaf95291f4852be"
    if scope != "quest" and left_go_id in cand_by_id and right_rob_id in cand_by_id:
        syn_id = "synergy:left_right_dual_engine"
        nodes.append(
            {
                "id": syn_id,
                "kind": "synergy",
                "quest_id": cand_by_id[right_rob_id]["quest_id"],
                "quest_title": "跨课题正交双引擎协同",
                "stage": 4,
                "name": "左右脑 50/50 正交组合（Corr +0.04 · Calmar 0.70）",
                "model_key": "dual-engine-synergy",
                "model_label": "左脑震荡 × 右脑突破",
                "model_snapshot": "dual-engine@2026-11",
                "family": "synergy",
                "color": "#7c3aed",
                "verdict": "SYNERGY",
                "robustness": "ROBUST",
                "score": 122.0,
                "y_norm": 0.25,
                "created_at": cand_by_id[right_rob_id].get("created_at") or "",
                "hypothesis": "左脑（13股 MA15 CORR4 左侧均值回归）与右脑（60股 40日/55日右侧突破）日收益相关系数仅 +0.0400、交易重叠 Jaccard=0.000，50/50 联合组合 6 年 1.5x +107,302（CAGR +7.42%），最大回撤反降至 10.59%，Calmar 从 0.38 跃升至 0.70。",
                "branch_reason": "跨课题正交双引擎组合实测验证：收益提升且回撤低于任一单策略。",
                "metrics": {
                    "full_6yr_net": 107302.0,
                    "main_dd": 0.1059,
                    "summary": "6年1.5x +107,302 · CAGR +7.42% · 回撤 10.59% · Calmar 0.70 · 日收益相关性 +0.04",
                },
            }
        )
        for pid, lbl in [(left_go_id, "左脑震荡 50%"), (right_rob_id, "右脑突破 50%"), (right_gpt_id, "右脑备选 55日")]:
            if pid in cand_by_id:
                edges.append({"id": f"e:{pid}->{syn_id}", "source": pid, "target": syn_id, "kind": "synergy", "label": lbl})

    # 4. Deterministic Z-axis layout within each stage (grouped by parent / family for minimal crossings)
    by_stage: dict[int, list[dict[str, Any]]] = {s["stage"]: [] for s in STAGE_DEFS}
    for n in nodes:
        by_stage.setdefault(n["stage"], []).append(n)

    # Sort each stage cleanly by quest -> family -> score descending
    node_z: dict[str, float] = {}
    for st, bucket in by_stage.items():
        bucket.sort(key=lambda x: (x.get("quest_id") or "", x.get("family") or "", -(x.get("score") or 0.0), x["id"]))
        count = len(bucket)
        for idx, n in enumerate(bucket):
            z = 0.0 if count == 1 else ((idx / (count - 1)) * 2.0 - 1.0)
            n["z_norm"] = round(z, 3)
            node_z[n["id"]] = n["z_norm"]

    # Second pass: gently pull child Z toward average parent Z when multiple stages exist to untangle 3D ribbons
    parent_map: dict[str, list[str]] = {}
    for e in edges:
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

    # Stage counts for HUD
    stage_summary = []
    for sd in STAGE_DEFS:
        st_nodes = by_stage.get(sd["stage"]) or []
        stage_summary.append({**sd, "count": len(st_nodes)})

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
        },
    }
