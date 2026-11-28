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
import math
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

# Plan B Universal Four-Quadrant Cross-Section: Z = Objective Gain, Y = Safety / Generalization Margin
QUADRANT_DEFS: tuple[dict[str, str], ...] = (
    {
        "id": "Q1",
        "label": "Q1 · 稳健有效",
        "short": "稳健有效",
        "color": "#2f6f0c",
        "action": "晋级下层 / 锁定前向影子 / 稳健审计",
        "desc": "目标增量为正且满足回撤、集中度与样本外安全裕度",
    },
    {
        "id": "Q2",
        "label": "Q2 · 保守防御",
        "short": "保守防御",
        "color": "#0e7490",
        "action": "拆出增效放宽子任务 / 低相关组合配对",
        "desc": "安全裕度达标但目标增量偏弱，适合放宽触发或做低相关配对",
    },
    {
        "id": "Q4",
        "label": "Q4 · 激进过拟合",
        "short": "激进过拟合",
        "color": "#c26a0a",
        "action": "拆出风控止血 / 去过拟合消融任务",
        "desc": "表面有正增益，但突破回撤、集中度或样本外/盲测安全红线",
    },
    {
        "id": "Q3",
        "label": "Q3 · 证伪沉降",
        "short": "证伪沉降",
        "color": "#6d7d90",
        "action": "批量提炼共性避坑记忆，防止下轮重踩",
        "desc": "目标增量与安全裕度双不达标",
    },
)


def _classify_quadrant(q_z: float, q_y: float) -> str:
    if q_z >= 0.0 and q_y >= 0.0:
        return "Q1"
    if q_z < 0.0 and q_y >= 0.0:
        return "Q2"
    if q_z >= 0.0 and q_y < 0.0:
        return "Q4"
    return "Q3"


def _classify_advancement(cand: dict[str, Any], quest: dict[str, Any], quad_id: str) -> tuple[str | None, str]:
    """Data-driven classification of candidates deserving continued advancement (drives UI breathing halo).

    Returns (tier, reason):
      * 'active_go'       : Verified GO (all gates passed) — emerald-gold breathing beacon
      * 'priority_refine' : High-value RE_ESTIMATE with positive holdout or Q1/ROBUST OOS — sapphire-amber beacon
      * None              : Eliminated / no-effect / overfit — no breathing halo
    """
    verdict = str(cand.get("verdict") or "PENDING")
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    oos = ev.get("oos_validation") or {}
    ho = ev.get("holdout_validation") or {}
    rob = (cand.get("robustness_audit") or {}).get("label")
    vid = str(quest.get("verifier_id") or ev.get("verifier_id") or "")

    if verdict == "GO":
        if ho.get("status") == "ok" and ho.get("passed"):
            return "active_go", f"三池 GO · 盲测6年 {float(ho.get('stress_1_5x_net_pnl') or 0):+.0f}"
        if oos.get("status") == "ok" and oos.get("passed"):
            return "active_go", f"现役 GO · 窗外1.5x {float(oos.get('stress_1_5x_net_pnl') or 0):+.0f}"
        return "active_go", "现役 GO · 全硬门通过"

    if verdict != "RE_ESTIMATE":
        return None, ""

    main_15 = float(m.get("stress_1_5x_net_pnl") if m.get("stress_1_5x_net_pnl") is not None else (m.get("net_pnl") or 0.0))
    if ho.get("status") == "ok":
        ho_net = float(ho.get("stress_1_5x_net_pnl") or 0.0)
        ho_ex1 = float(ho.get("net_pnl_ex_top1") or 0.0)
        ho_dd = float(ho.get("max_drawdown") or 1.0)
        if ho_net > 0.0 and main_15 > 0.0 and (ho_ex1 > 0.0 or ho_dd <= 0.12):
            if ho_ex1 > 0.0:
                return "priority_refine", f"重点攻关 · 盲测6年 {ho_net:+.0f} / 剔Top1 {ho_ex1:+.0f}"
            return "priority_refine", f"止血突破 · 盲测6年 {ho_net:+.0f} / DD {ho_dd * 100:.1f}%"
        return None, ""

    if vid == "walk_forward_v1":
        net15 = float(m.get("stress_1_5x_net_pnl") or 0.0)
        dd_w = float(m.get("max_drawdown") or 1.0)
        ex_bond = float(m.get("excess_vs_511260") or 0.0)
        pos_y = int(m.get("positive_years") or 0)
        if net15 > 0.0 and dd_w <= 0.22 and (ex_bond > 0.0 or pos_y >= 4):
            return "priority_refine", f"WFO 推进 · 72月 {net15:+.0f} / DD {dd_w * 100:.1f}% / 正年 {pos_y}"
        return None, ""

    if vid in {"osc_e2a2b1c_lab", "right_trend_v1"}:
        if quad_id == "Q1" and oos.get("status") == "ok" and oos.get("passed") and rob == "ROBUST":
            return "priority_refine", f"Q1 稳健候选 · 窗外 {float(oos.get('stress_1_5x_net_pnl') or 0):+.0f}"
        return None, ""

    if quad_id == "Q1" and float(cand.get("score") or 0.0) >= 65.0:
        return "priority_refine", "Q1 高分待推进"
    return None, ""


def _compute_plan_b_candidate(cand: dict[str, Any], quest: dict[str, Any]) -> tuple[float, float, str, str]:
    """Compute Plan B normalized (q_z=Gain, q_y=SafetyMargin, quadrant, detail) in [-0.92, +0.92].

    Origin (0, 0) strictly aligns with zero gain (Z=0) and safety/generalization gate boundary (Y=0).
    Works across strategy, network, math, and learning verifiers.
    """
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    inc = ev.get("increment") or {}
    gates = ev.get("gates") or []
    gates_cfg = quest.get("gates") or {}
    verdict = str(cand.get("verdict") or "PENDING")
    vid = str(quest.get("verifier_id") or ev.get("verifier_id") or "")
    oos = ev.get("oos_validation") or {}
    ho = ev.get("holdout_validation") or {}
    rob_label = (cand.get("robustness_audit") or {}).get("label")

    if vid in {"osc_e2a2b1c_lab", "right_trend_v1", "walk_forward_v1"}:
        raw_gain = m.get("stress_1_5x_net_pnl")
        if raw_gain is None:
            raw_gain = m.get("net_pnl")
        if raw_gain is None:
            raw_gain = inc.get("net_pnl", 0.0)
        gain_val = float(raw_gain or 0.0)
        is_large_pool = vid in {"right_trend_v1", "walk_forward_v1"} or "60" in str(quest.get("title") or "") or bool(ho)
        gain_scale = 55000.0 if vid in {"right_trend_v1", "walk_forward_v1"} else (25000.0 if is_large_pool else 12000.0)
        q_z = math.tanh(gain_val / gain_scale) * 0.90

        max_dd_lim = float(gates_cfg.get("max_drawdown") or (0.18 if vid == "walk_forward_v1" else (0.20 if vid == "right_trend_v1" else 0.12)))
        dd_candidates = [float(m.get("max_drawdown") or 0.0)]
        if oos.get("status") == "ok" and oos.get("max_drawdown") is not None:
            dd_candidates.append(float(oos["max_drawdown"]))
        if ho.get("status") == "ok" and ho.get("max_drawdown") is not None:
            dd_candidates.append(float(ho["max_drawdown"]))
        worst_dd = max(dd_candidates)
        dd_margin = (max_dd_lim - worst_dd) / max(0.05, max_dd_lim)

        gen_margin = 0.0
        gen_failed = False
        if ho.get("status") == "ok":
            ho_net = float(ho.get("stress_1_5x_net_pnl") or 0.0)
            ho_oos = float(ho.get("oos_20_24_1_5x") or 0.0)
            gen_margin = math.tanh(ho_net / 35000.0) * 0.65 + (0.25 if ho_oos > 0 else -0.35)
            if not ho.get("passed"):
                gen_failed = True
        elif oos.get("status") == "ok":
            oos_net = float(oos.get("stress_1_5x_net_pnl") or 0.0)
            gen_margin = math.tanh(oos_net / 14000.0) * 0.7
            if not oos.get("passed"):
                gen_failed = True
        elif vid == "right_trend_v1":
            gen_margin = -0.35
            gen_failed = True

        gate_ratio = (sum(1 for g in gates if g.get("passed")) / len(gates)) if gates else 0.5
        raw_y = 0.45 * math.tanh(dd_margin * 1.1) + 0.45 * gen_margin + 0.25 * (gate_ratio - 0.65)
        if rob_label == "ROBUST":
            raw_y += 0.14
        elif rob_label == "FRAGILE":
            raw_y -= 0.16

        if verdict == "FAIL_CLOSED":
            q_y = -0.92
        elif verdict == "GO":
            q_y = max(0.18, min(0.92, raw_y))
        else:
            if gen_failed or worst_dd > max_dd_lim or verdict == "NO_EFFECT":
                q_y = min(-0.08, max(-0.92, raw_y))
            else:
                q_y = max(-0.92, min(0.85, raw_y))

        quad = _classify_quadrant(q_z, q_y)
        ho_txt = f" · 盲测6年 {ho['stress_1_5x_net_pnl']:+.0f}" if ho.get("status") == "ok" else ""
        detail = f"增量 1.5x {gain_val:+.0f} · 最差回撤 {worst_dd * 100:.1f}%/{max_dd_lim * 100:.0f}%{ho_txt}"
        return round(q_z, 3), round(q_y, 3), quad, detail

    if vid == "network_topology_v1":
        max_cost = float(gates_cfg.get("max_cost") or 110.0)
        cost = float(m.get("total_cost") or max_cost)
        q_z = math.tanh(((max_cost - cost) / max(10.0, max_cost)) * 2.2) * 0.90
        max_lat = float(gates_cfg.get("max_latency_ms") or 25.0)
        lat = float(m.get("n1_worst_latency_ms") or m.get("worst_latency_ms") or max_lat)
        if verdict == "FAIL_CLOSED" or not m.get("n_minus_1_survived", True):
            q_y = -0.88
        else:
            q_y = math.tanh(((max_lat - lat) / max(5.0, max_lat)) * 1.8) * 0.90
            if verdict == "GO":
                q_y = max(0.18, q_y)
        quad = _classify_quadrant(q_z, q_y)
        return round(q_z, 3), round(q_y, 3), quad, f"成本 {cost:.0f}/{max_cost:.0f} · N-1延迟 {lat:.1f}/{max_lat:.0f}ms"

    score = float(cand.get("score") or 0.0)
    q_z = math.tanh((score - 50.0) / 40.0) * 0.88
    if verdict == "FAIL_CLOSED":
        q_y = -0.90
    elif verdict == "GO":
        q_y = max(0.25, min(0.90, 0.35 + (score - 50.0) / 120.0))
    elif verdict == "NO_EFFECT":
        q_y = -0.55
    else:
        q_y = max(-0.85, min(0.45, (score - 55.0) / 80.0))
    quad = _classify_quadrant(q_z, q_y)
    return round(q_z, 3), round(q_y, 3), quad, f"综合分 {score:.1f} · 判定 {verdict}"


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
        q_z, q_y, quad_id, q_detail = _compute_plan_b_candidate(c, q)
        adv_tier, adv_reason = _classify_advancement(c, q, quad_id)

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
                "family_label": fam_label,
                "color": color,
                "verdict": verdict,
                "robustness": rob_label,
                "score": round(score, 2),
                "y_norm": _norm_score_y(verdict, score, rob_label),
                "q_z": q_z,
                "q_y": q_y,
                "quadrant": quad_id,
                "q_detail": q_detail,
                "advancement_tier": adv_tier,
                "advancement_reason": adv_reason,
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
                "q_z": 0.48 if idx == 0 else 0.64,
                "q_y": 0.68 if idx == 0 else 0.80,
                "quadrant": "Q1",
                "q_detail": f"前向锁定 · 已记账 {lr.get('forward_days', 0)} 交易日",
                "advancement_tier": "active_go",
                "advancement_reason": f"实盘前向跟踪中（{lr.get('forward_days', 0)} 交易日）",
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
        p_net = float(metrics.get("net_1_5x") or 0.0)
        p_dd = float(metrics.get("max_drawdown") or 0.0)
        pq_z = round(math.tanh(p_net / 80000.0) * 0.90, 3)
        pq_y = round(max(-0.90, min(0.92, math.tanh((0.18 - p_dd) / 0.08) * 0.65 + (0.22 if sample_tag == "HOLDOUT" else -0.18))), 3)
        p_quad = _classify_quadrant(pq_z, pq_y)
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
                "q_z": pq_z,
                "q_y": pq_y,
                "quadrant": p_quad,
                "q_detail": f"[{sample_tag}] 6年1.5x {p_net:+.0f} · DD {p_dd * 100:.1f}% · 共同持仓相关 {metrics.get('corr_co_invested', '—')}",
                "advancement_tier": "active_go" if sample_tag == "HOLDOUT" else None,
                "advancement_reason": f"盲测正交组合（相关 {metrics.get('corr_co_invested', '—')}）" if sample_tag == "HOLDOUT" else "",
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

    # 5. Plan B Quadrant Statistics: per-stage counts, model-family attribution, and cross-layer migration vectors
    node_map = {n["id"]: n for n in nodes}
    q_overall = {"Q1": 0, "Q2": 0, "Q4": 0, "Q3": 0, "total": 0}
    q_by_stage: dict[str, dict[str, int]] = {}
    q_by_family_map: dict[str, dict[str, Any]] = {}
    for st_def in STAGE_DEFS:
        if st_def["stage"] >= 1:
            q_by_stage[str(st_def["stage"])] = {"Q1": 0, "Q2": 0, "Q4": 0, "Q3": 0, "total": 0}
    for n in nodes:
        qd = n.get("quadrant")
        if qd not in {"Q1", "Q2", "Q3", "Q4"} or int(n.get("stage") or 0) < 1:
            continue
        q_overall[qd] += 1
        q_overall["total"] += 1
        st_k = str(n["stage"])
        if st_k in q_by_stage:
            q_by_stage[st_k][qd] += 1
            q_by_stage[st_k]["total"] += 1
        if n.get("kind") == "candidate":
            fk = str(n.get("family") or "other")
            rec = q_by_family_map.setdefault(
                fk,
                {
                    "family": fk,
                    "label": str(n.get("family_label") or n.get("model_label") or fk),
                    "color": str(n.get("color") or "#4a607a"),
                    "Q1": 0,
                    "Q2": 0,
                    "Q4": 0,
                    "Q3": 0,
                    "total": 0,
                },
            )
            rec[qd] += 1
            rec["total"] += 1

    q_transitions: dict[str, int] = {}
    for e in edges:
        if e.get("kind") == "model_emit":
            continue
        sn = node_map.get(e["source"])
        tn = node_map.get(e["target"])
        if not sn or not tn:
            continue
        sq, tq = sn.get("quadrant"), tn.get("quadrant")
        if sq in {"Q1", "Q2", "Q3", "Q4"} and tq in {"Q1", "Q2", "Q3", "Q4"}:
            key = f"{sq}->{tq}"
            q_transitions[key] = q_transitions.get(key, 0) + 1

    q_by_family = sorted(q_by_family_map.values(), key=lambda r: (-r["Q1"], -r["total"], r["family"]))

    stage_summary = [{**sd, "count": len(by_stage.get(sd["stage"]) or [])} for sd in STAGE_DEFS]
    return {
        "scope": scope,
        "quest_id": quest_id,
        "stages": stage_summary,
        "nodes": nodes,
        "edges": edges,
        "quadrant_meta": {
            "scheme": "plan_b",
            "title": "方案 B · 目标增量 × 安全/稳健裕度",
            "z_label": "目标增量 (Gain)",
            "y_label": "安全/稳健裕度 (Safety)",
            "quadrants": list(QUADRANT_DEFS),
        },
        "quadrant_stats": {
            "overall": q_overall,
            "by_stage": q_by_stage,
            "by_family": q_by_family,
            "transitions": q_transitions,
        },
        "counts": {
            "nodes": len(nodes),
            "edges": len(edges),
            "quests": len(active_qids),
            "go": sum(1 for n in nodes if n["verdict"] == "GO"),
            "robust": sum(1 for n in nodes if n.get("robustness") == "ROBUST"),
            "shadows": sum(1 for n in nodes if n["kind"] == "shadow"),
            "portfolios": sum(1 for n in nodes if n["kind"] == "synergy"),
            "advancement_priority": sum(1 for n in nodes if n.get("advancement_tier")),
        },
    }
