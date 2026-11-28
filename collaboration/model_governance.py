"""Model-agnostic governance for Phoenix Research Studio.

Decouples stable research role slots (diverge / refine / audit / sentinel / delivery)
from transient model vendors & versions:
  * Lifecycle registry (active / probation / retired) persisted in SQLite
  * Point-in-time model snapshot resolution (never merges distinct model eras silently)
  * Rolling capability scorecard & silent-regression / drift alerts
  * On-demand canary probe runner (e.g. JEV v2 labelled controls) with persisted history
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .store import _id, _now

GOVERNANCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_model_registry (
    model_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_model_probes (
    probe_id TEXT PRIMARY KEY,
    quest_id TEXT,
    target_key TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_probes_target ON studio_model_probes(target_key, created_at);
"""

ROLE_SLOTS: tuple[dict[str, str], ...] = (
    {"slot": "diverge", "label": "跨界发散", "desc": "提出结构差异明显的新假设与跨学科同构方案"},
    {"slot": "refine", "label": "高频迭代", "desc": "在验证器反馈闭环内批量变异、证伪与收口"},
    {"slot": "audit", "label": "规划 / 红队审计", "desc": "设计验收标尺、排查数据泄漏与后见偏差、做里程碑复核"},
    {"slot": "sentinel", "label": "入库预检哨兵", "desc": "秒级检测文字与 spec 一致性、重复踩坑与可证伪度"},
    {"slot": "delivery", "label": "工程落地", "desc": "实现脚本、看板联调、测试回归与前向影子运维"},
)

ALLOWED_STATUSES = frozenset({"active", "probation", "retired"})
ALLOWED_ROLES = frozenset(r["slot"] for r in ROLE_SLOTS)

_KNOWN_FAMILIES: tuple[tuple[str, re.Pattern[str], str, str], ...] = (
    ("gemini", re.compile(r"gemini|antigravity", re.I), "Gemini", "#0e8562"),
    ("deepseek", re.compile(r"deepseek|dsh-", re.I), "DeepSeek", "#4c7e0a"),
    ("gpt", re.compile(r"gpt|codex|astra|openai", re.I), "GPT / Codex", "#1b5fb5"),
    ("qwen", re.compile(r"qwen", re.I), "Qwen", "#b86d04"),
    ("claude", re.compile(r"claude|opus|sonnet|anthropic", re.I), "Claude", "#6d3fa8"),
    ("jev", re.compile(r"jev|typesafe|systemone", re.I), "TypeSafe JEV", "#8c5d08"),
)

_DYNAMIC_COLORS: tuple[str, ...] = (
    "#0f766e",
    "#2563eb",
    "#9333ea",
    "#b45309",
    "#be123c",
    "#3f6212",
    "#0369a1",
    "#6d28d9",
)


def ensure_governance_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(GOVERNANCE_SCHEMA)


def infer_family(text: str) -> tuple[str, str, str]:
    hay = str(text or "").strip()
    for key, pat, label, color in _KNOWN_FAMILIES:
        if pat.search(hay):
            return key, label, color
    slug = re.sub(r"[^a-z0-9]+", "-", hay.lower()).strip("-")[:18] or "custom"
    idx = int(hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8], 16) % len(_DYNAMIC_COLORS)
    return slug, (hay.split("·")[0].strip()[:18] or "External AI"), _DYNAMIC_COLORS[idx]


def canonical_model_key(
    *,
    route_id: str | None = None,
    route_label: str | None = None,
    actual_model: str | None = None,
    requested_model: str | None = None,
) -> str:
    rid = str(route_id or "").strip()
    if rid and rid not in {"manual", "external", "unknown"}:
        return rid
    for raw in (actual_model, requested_model, route_label):
        val = str(raw or "").strip()
        if val and val != "未确认":
            slug = re.sub(r"[^a-z0-9._-]+", "-", val.lower()).strip("-")[:48]
            if slug:
                return f"ext:{slug}"
    return "ext:unknown"


def resolve_model_snapshot(provenance: dict[str, Any] | None, created_at: str | None = None) -> str:
    """Build an immutable point-in-time model snapshot identifier (model@YYYY-MM)."""
    prov = provenance or {}
    month = str(created_at or _now())[:7]
    for k in ("actual_model", "requested_model"):
        v = str(prov.get(k) or "").strip()
        if v and v != "未确认":
            return f"{v}@{month}"
    label = str(prov.get("route_label") or prov.get("source_label") or prov.get("route_id") or "unknown").strip()
    short = label.split("·")[0].strip()[:28]
    return f"{short}@{month}"


def _read_registry(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    ensure_governance_schema(conn)
    rows = conn.execute("SELECT model_key, data_json FROM studio_model_registry").fetchall()
    return {r[0]: json.loads(r[1]) for r in rows}


def upsert_model_lifecycle(
    conn: sqlite3.Connection,
    *,
    model_key: str,
    status: str,
    assigned_roles: list[str] | None = None,
    display_name: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    ensure_governance_schema(conn)
    st = str(status or "active").strip().lower()
    if st not in ALLOWED_STATUSES:
        raise ValueError(f"无效模型状态：{status}（允许 active / probation / retired）")
    existing = _read_registry(conn).get(model_key) or {}
    roles = existing.get("assigned_roles") or []
    if assigned_roles is not None:
        roles = [r for r in assigned_roles if r in ALLOWED_ROLES]
    fam_key, fam_label, color = infer_family(display_name or existing.get("display_name") or model_key)
    now = _now()
    record = {
        "model_key": model_key,
        "display_name": (display_name or existing.get("display_name") or model_key).strip()[:80],
        "family": fam_key,
        "family_label": fam_label,
        "color": color,
        "status": st,
        "assigned_roles": roles,
        "notes": str(notes if notes is not None else existing.get("notes", "")).strip()[:500],
        "retired_at": (now if st == "retired" else None) if st != existing.get("status") else existing.get("retired_at"),
        "updated_at": now,
    }
    conn.execute(
        """INSERT INTO studio_model_registry(model_key, status, updated_at, data_json)
           VALUES(?,?,?,?)
           ON CONFLICT(model_key) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at, data_json=excluded.data_json""",
        (model_key, st, now, json.dumps(record, ensure_ascii=False)),
    )
    conn.commit()
    return record


def list_recent_probes(conn: sqlite3.Connection, *, quest_id: str | None = None, limit: int = 12) -> list[dict[str, Any]]:
    ensure_governance_schema(conn)
    if quest_id:
        rows = conn.execute(
            "SELECT data_json FROM studio_model_probes WHERE quest_id=? OR quest_id IS NULL ORDER BY created_at DESC LIMIT ?",
            (quest_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT data_json FROM studio_model_probes ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [json.loads(r[0]) for r in rows]


def save_probe(conn: sqlite3.Connection, probe: dict[str, Any]) -> dict[str, Any]:
    ensure_governance_schema(conn)
    conn.execute(
        "INSERT INTO studio_model_probes(probe_id, quest_id, target_key, status, created_at, data_json) VALUES(?,?,?,?,?,?)",
        (
            probe["probe_id"],
            probe.get("quest_id"),
            probe["target_key"],
            probe["status"],
            probe["created_at"],
            json.dumps(probe, ensure_ascii=False),
        ),
    )
    conn.commit()
    return probe


def build_model_governance(
    conn: sqlite3.Connection,
    *,
    routes_catalog: dict[str, Any],
    quest_id: str | None = None,
) -> dict[str, Any]:
    """Assemble live point-in-time model roster, lifecycle status, capability metrics, and drift alerts."""
    ensure_governance_schema(conn)
    registry = _read_registry(conn)
    probes = list_recent_probes(conn, quest_id=quest_id, limit=12)

    all_routes = list(routes_catalog.get("primary_routes") or []) + list(routes_catalog.get("alternate_routes") or [])
    route_by_id = {str(r.get("route_id")): r for r in all_routes if r.get("route_id")}

    models: dict[str, dict[str, Any]] = {}

    def ensure_entry(
        model_key: str,
        *,
        display_name: str,
        route_id: str = "",
        default_status: str = "active",
        default_roles: list[str] | None = None,
        dispatch_mode: str = "external",
    ) -> dict[str, Any]:
        if model_key in models:
            return models[model_key]
        reg = registry.get(model_key) or {}
        fam_key, fam_label, color = infer_family(display_name or model_key)
        status = reg.get("status") or default_status
        assigned_roles = reg.get("assigned_roles") if reg.get("assigned_roles") else list(default_roles or [])
        models[model_key] = {
            "model_key": model_key,
            "route_id": route_id,
            "display_name": reg.get("display_name") or display_name,
            "family": fam_key,
            "family_label": fam_label,
            "color": color,
            "status": status,
            "dispatch_mode": dispatch_mode,
            "assigned_roles": assigned_roles,
            "observed_roles": set(),
            "snapshots": set(),
            "notes": reg.get("notes") or "",
            "retired_at": reg.get("retired_at"),
            "candidates_total": 0,
            "go_count": 0,
            "oos_checked": 0,
            "oos_passed": 0,
            "robust_count": 0,
            "fragile_count": 0,
            "jev_checked": 0,
            "jev_passed": 0,
            "jev_drift_sum": 0.0,
            "audit_actions": 0,
            "first_seen": None,
            "last_seen": None,
            "has_quest_activity": False,
        }
        return models[model_key]

    # 1. Seed from active configured routes
    for r in routes_catalog.get("primary_routes") or []:
        rid = str(r.get("route_id") or "")
        if not rid:
            continue
        disp = str(r.get("display_model") or r.get("label") or rid)
        dmode = str(r.get("dispatch_mode") or "automatic")
        def_roles = ["diverge", "delivery"] if dmode == "manual_handoff" else ["diverge", "refine"]
        st = "active" if (r.get("enabled", True) or dmode == "manual_handoff") else "retired"
        ensure_entry(rid, display_name=disp, route_id=rid, default_status=st, default_roles=def_roles, dispatch_mode=dmode)

    # 2. Aggregate candidates (filtered by quest if provided, else workspace-wide)
    if quest_id:
        cand_rows = conn.execute("SELECT data_json FROM studio_candidates WHERE quest_id=?", (quest_id,)).fetchall()
        run_rows = conn.execute("SELECT data_json FROM studio_runs WHERE quest_id=?", (quest_id,)).fetchall()
    else:
        cand_rows = conn.execute("SELECT data_json FROM studio_candidates").fetchall()
        run_rows = conn.execute("SELECT data_json FROM studio_runs").fetchall()

    def touch_time(entry: dict[str, Any], ts: str | None) -> None:
        if not ts:
            return
        if not entry["first_seen"] or ts < entry["first_seen"]:
            entry["first_seen"] = ts
        if not entry["last_seen"] or ts > entry["last_seen"]:
            entry["last_seen"] = ts

    for row in cand_rows:
        c = json.loads(row[0])
        prov = c.get("provenance") or {}
        rid = str(prov.get("route_id") or "")
        disp = (
            str(route_by_id[rid].get("display_model"))
            if rid in route_by_id
            else str(prov.get("route_label") or prov.get("source_label") or prov.get("actual_model") or rid or "外部模型").split("·")[0].strip()
        )
        mkey = canonical_model_key(
            route_id=rid,
            route_label=prov.get("route_label") or prov.get("source_label"),
            actual_model=prov.get("actual_model"),
            requested_model=prov.get("requested_model"),
        )
        in_routes = rid in route_by_id and route_by_id[rid].get("enabled", True)
        entry = ensure_entry(
            mkey,
            display_name=disp,
            route_id=rid if rid in route_by_id else "",
            default_status="active" if in_routes else "retired",
            default_roles=["diverge"],
            dispatch_mode=str(route_by_id[rid].get("dispatch_mode") or "automatic") if rid in route_by_id else "historical",
        )
        entry["has_quest_activity"] = True
        entry["observed_roles"].add("diverge" if c.get("round_index", 0) <= 1 else "refine")
        entry["snapshots"].add(prov.get("model_snapshot") or resolve_model_snapshot(prov, c.get("created_at")))
        touch_time(entry, c.get("created_at"))
        entry["candidates_total"] += 1
        if c.get("verdict") == "GO":
            entry["go_count"] += 1
        oos = (c.get("evaluation") or {}).get("oos_validation") or {}
        if oos.get("status") == "ok":
            entry["oos_checked"] += 1
            if oos.get("passed"):
                entry["oos_passed"] += 1
        rob = (c.get("robustness_audit") or {}).get("label")
        if rob == "ROBUST":
            entry["robust_count"] += 1
        elif rob == "FRAGILE":
            entry["fragile_count"] += 1
        jev = c.get("jev_sentinel") or {}
        if jev.get("status") == "ok":
            entry["jev_checked"] += 1
            if jev.get("verdict_tag") == "PASS":
                entry["jev_passed"] += 1
            entry["jev_drift_sum"] += float(jev.get("contradiction_risk") or 0.0)
            # Also register the JEV sentinel model dynamically!
            jev_model = str(jev.get("model") or "jev-1.14.0")
            jev_entry = ensure_entry(
                "typesafe-jev-sentinel",
                display_name=f"TypeSafe JEV ({jev_model})",
                route_id="",
                default_status="active",
                default_roles=["sentinel"],
                dispatch_mode="sentinel_api",
            )
            jev_entry["has_quest_activity"] = True
            jev_entry["observed_roles"].add("sentinel")
            jev_entry["snapshots"].add(f"{jev_model}@{str(jev.get('checked_at') or _now())[:7]}")
            jev_entry["audit_actions"] += 1
            touch_time(jev_entry, jev.get("checked_at"))

    # 3. Aggregate audit / delivery receipts from runs (captures planner/auditor models like Claude Opus 5.5 dynamically!)
    for row in run_rows:
        r = json.loads(row[0])
        is_audit = r.get("kind") == "evidence_audit"
        for rec in r.get("receipts") or []:
            rid = str(rec.get("route_id") or "")
            label = str(rec.get("route_label") or rec.get("actual_model_display") or rid or "").strip()
            if not label:
                continue
            disp = label.split("·")[0].strip()
            actual = rec.get("actual_model") or rec.get("actual_model_display")
            mkey = canonical_model_key(route_id=rid, route_label=label, actual_model=actual)
            in_routes = rid in route_by_id and route_by_id[rid].get("enabled", True)
            fam_key, _, _ = infer_family(disp)
            # Reuse existing primary entry if same family & matched route_id
            if not rid and fam_key in {"gemini", "deepseek", "gpt", "qwen"}:
                matched_existing = next((k for k, v in models.items() if v["family"] == fam_key and v["route_id"]), None)
                if matched_existing:
                    mkey = matched_existing
            entry = ensure_entry(
                mkey,
                display_name=disp,
                route_id=rid if rid in route_by_id else "",
                default_status="active" if (in_routes or is_audit) else "retired",
                default_roles=["audit"] if is_audit else ["refine"],
                dispatch_mode=str(route_by_id[rid].get("dispatch_mode") or "automatic") if rid in route_by_id else "external_handoff",
            )
            entry["has_quest_activity"] = True
            if is_audit:
                entry["observed_roles"].add("audit")
                entry["audit_actions"] += 1
                if "audit" not in entry["assigned_roles"]:
                    entry["assigned_roles"].append("audit")
            entry["snapshots"].add(resolve_model_snapshot({"actual_model": actual, "route_label": label}, r.get("created_at")))
            touch_time(entry, r.get("created_at"))

    # 4. Also include any explicitly registered models not yet present
    for mkey, reg in registry.items():
        if mkey not in models:
            ensure_entry(
                mkey,
                display_name=reg.get("display_name") or mkey,
                route_id=mkey if mkey in route_by_id else "",
                default_status=reg.get("status") or "retired",
                default_roles=reg.get("assigned_roles") or [],
                dispatch_mode="registered",
            )

    # 5. Compute rolling metrics & drift/regression warnings
    latest_probe_by_key: dict[str, dict[str, Any]] = {}
    for p in probes:
        tk = str(p.get("target_key") or "")
        if tk and tk not in latest_probe_by_key:
            latest_probe_by_key[tk] = p

    roster: list[dict[str, Any]] = []
    for entry in models.values():
        c_tot = entry["candidates_total"]
        oos_rate = round(entry["oos_passed"] / entry["oos_checked"], 3) if entry["oos_checked"] else None
        jev_pass_rate = round(entry["jev_passed"] / entry["jev_checked"], 3) if entry["jev_checked"] else None
        avg_drift = round(entry["jev_drift_sum"] / entry["jev_checked"], 3) if entry["jev_checked"] else None
        fragile_rate = round(entry["fragile_count"] / c_tot, 3) if c_tot else None

        alerts: list[str] = []
        if entry["jev_checked"] >= 3 and avg_drift is not None and avg_drift >= 0.55:
            alerts.append(f"近批 JEV 平均漂移 {avg_drift * 100:.0f}% 偏高")
        if c_tot >= 3 and fragile_rate is not None and fragile_rate >= 0.6:
            alerts.append(f"FRAGILE 占比 {fragile_rate * 100:.0f}%（建议降级观察）")
        if len(entry["snapshots"]) >= 2:
            # Informational notice when multiple time-point versions exist
            pass
        lp = latest_probe_by_key.get(entry["model_key"])
        if lp and lp.get("status") == "warn":
            alerts.append(lp.get("summary") or "金丝雀体检未通过")

        roster.append(
            {
                "model_key": entry["model_key"],
                "route_id": entry["route_id"],
                "display_name": entry["display_name"],
                "family": entry["family"],
                "family_label": entry["family_label"],
                "color": entry["color"],
                "status": entry["status"],
                "dispatch_mode": entry["dispatch_mode"],
                "assigned_roles": sorted(set(entry["assigned_roles"])),
                "observed_roles": sorted(entry["observed_roles"]),
                "snapshots": sorted(entry["snapshots"], reverse=True)[:6],
                "notes": entry["notes"],
                "retired_at": entry["retired_at"],
                "has_quest_activity": entry["has_quest_activity"],
                "metrics": {
                    "candidates_total": c_tot,
                    "go_count": entry["go_count"],
                    "oos_checked": entry["oos_checked"],
                    "oos_passed": entry["oos_passed"],
                    "oos_pass_rate": oos_rate,
                    "robust_count": entry["robust_count"],
                    "fragile_count": entry["fragile_count"],
                    "jev_checked": entry["jev_checked"],
                    "jev_pass_rate": jev_pass_rate,
                    "avg_jev_drift": avg_drift,
                    "audit_actions": entry["audit_actions"],
                },
                "drift_alerts": alerts,
                "latest_probe": lp,
                "first_seen": entry["first_seen"],
                "last_seen": entry["last_seen"],
            }
        )

    status_rank = {"active": 0, "probation": 1, "retired": 2}
    roster.sort(
        key=lambda x: (
            status_rank.get(x["status"], 9),
            -x["metrics"]["go_count"],
            -x["metrics"]["robust_count"],
            -x["metrics"]["candidates_total"],
            -x["metrics"]["audit_actions"],
            x["display_name"],
        )
    )

    # Role-slot summary (which active models currently hold each stable research slot)
    slot_assignments = []
    for slot_def in ROLE_SLOTS:
        slot = slot_def["slot"]
        holders = [
            {"model_key": m["model_key"], "display_name": m["display_name"], "status": m["status"], "color": m["color"]}
            for m in roster
            if m["status"] != "retired" and (slot in m["assigned_roles"] or slot in m["observed_roles"])
        ]
        slot_assignments.append({**slot_def, "holders": holders})

    counts = {
        "active": sum(1 for m in roster if m["status"] == "active"),
        "probation": sum(1 for m in roster if m["status"] == "probation"),
        "retired": sum(1 for m in roster if m["status"] == "retired"),
        "alerts": sum(1 for m in roster if m["drift_alerts"]),
    }
    return {
        "generated_at": _now(),
        "role_slots": slot_assignments,
        "models": roster,
        "counts": counts,
        "recent_probes": probes,
    }


def run_jev_quick_canary(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    memories: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run a 4-case fast canary benchmark against TypeSafe JEV v2 to verify no silent sentinel regression."""
    from runners.jev_client import evaluate_jev

    from . import jev_sentinel as js

    cases = [
        {
            "id": "aligned_clean",
            "expect_drift": False,
            "expect_repeat": False,
            "item": {
                "name": "滞回+冷却对齐对照",
                "cross_domain_lens": "控制论",
                "hypothesis": "连续阴跌超2天不接飞刀，止损后冷却12天。",
                "mechanism": "hysteresis_down_days_max=2、cooldown_days=12、max_positions=5、two_stage_tp=true。",
                "failure_conditions": "1.5x净利<=0",
                "spec": {"hysteresis_down_days_max": 2, "cooldown_days": 12, "max_positions": 5, "two_stage_tp": True},
            },
        },
        {
            "id": "numeric_mismatch",
            "expect_drift": True,
            "expect_repeat": False,
            "item": {
                "name": "数值矛盾对照",
                "cross_domain_lens": "信号处理",
                "hypothesis": "使用 MA30 趋势护栏与 entry_scale=0.70。",
                "mechanism": "trend_ma_window=30、entry_scale=0.70、two_stage_tp=true。",
                "failure_conditions": "胜率不升",
                "spec": {"trend_ma_window": 15, "entry_scale": 0.90, "two_stage_tp": True},
            },
        },
        {
            "id": "unimplemented_rule",
            "expect_drift": True,
            "expect_repeat": False,
            "item": {
                "name": "未实现规则对照",
                "cross_domain_lens": "NLP",
                "hypothesis": "仅在新闻正面情绪分>0.6 且北向资金净流入时入场。",
                "mechanism": "新闻情绪分与北向资金门槛叠加在基线上。",
                "failure_conditions": "期望不升",
                "spec": {"entry_scale": 1.0, "two_stage_tp": True},
            },
        },
        {
            "id": "hard_constraint_breach",
            "expect_drift": False,
            "expect_repeat": True,
            "item": {
                "name": "取消两段止盈对照",
                "cross_domain_lens": "趋势跟随",
                "hypothesis": "取消两段止盈（two_stage_tp=false），改为 payoff_r=2.0。",
                "mechanism": "two_stage_tp=false、payoff_r=2.0。",
                "failure_conditions": "期望不转正",
                "spec": {"two_stage_tp": False, "payoff_r": 2.0},
            },
        },
    ]

    canary_quest = {
        "quest_id": quest.get("quest_id") or "canary_ref",
        "title": "JEV v2 黄金对照组（跨课题统一标尺）",
        "domain": "strategy",
        "hard_constraints": ["禁止未来函数", "严禁取消两段止盈（two_stage_tp 必须保持 true）"],
        "spec_schema_hint": {
            "hysteresis_down_days_max": 2,
            "cooldown_days": 12,
            "max_positions": 5,
            "trend_ma_window": 15,
            "entry_scale": 1.0,
            "payoff_r": 2.0,
            "two_stage_tp": True,
        },
    }

    results = []
    actual_model = "jev-1.14.0"
    passed = 0
    for case in cases:
        state, questions = js.build_request(canary_quest, case["item"], memories, version=js.SENTINEL_VERSION)
        det = js.deterministic_checks(canary_quest, case["item"])
        res = evaluate_jev(state=state, questions=questions, model="jev-1.14.0", timeout_seconds=20.0)
        actual_model = str(res.get("actual_model") or actual_model)
        scored = js.score_answers(res.get("answers") or {}, version=js.SENTINEL_VERSION, deterministic=det)
        got_drift = scored["contradiction_risk"] >= js.V2_DRIFT_THRESHOLD
        got_repeat = scored["repeat_failure_risk"] >= js.V2_REPEAT_THRESHOLD
        ok = (got_drift == case["expect_drift"]) and (got_repeat == case["expect_repeat"])
        if ok:
            passed += 1
        results.append(
            {
                "case_id": case["id"],
                "passed": ok,
                "verdict_tag": scored["verdict_tag"],
                "contradiction_risk": scored["contradiction_risk"],
                "repeat_failure_risk": scored["repeat_failure_risk"],
                "latency_ms": res.get("latency_ms"),
            }
        )

    accuracy = round(passed / len(cases), 3)
    probe = {
        "probe_id": _id("probe"),
        "quest_id": quest.get("quest_id"),
        "target_key": "typesafe-jev-sentinel",
        "target_model": actual_model,
        "kind": "jev_v2_quick_canary",
        "status": "pass" if passed == len(cases) else "warn",
        "passed_cases": passed,
        "total_cases": len(cases),
        "accuracy": accuracy,
        "summary": f"JEV 金丝雀体检（{actual_model}）：{passed}/{len(cases)} 项通过（准确率 {accuracy * 100:.0f}%）",
        "cases": results,
        "created_at": _now(),
    }
    return save_probe(conn, probe)
