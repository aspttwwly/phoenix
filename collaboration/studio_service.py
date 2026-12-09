"""Phoenix Research Studio — multi-model inverse-design, falsification & cross-domain learning engine.

Keeps Phoenix lightweight as an upstream "brain & laboratory":
- Any model/client (GPT 6.2 Astra / Codex, Qwen 4 Max / Qwen Code, DeepSeek V4.1 Flash /
  DeepSeek Harness, Gemini 4 Neon / Antigravity, or any future external platform) can
  lead cross-domain divergence, red-team review, or learning examination.
- Automated bounded multi-round diverge -> definition-check -> verifier falsification ->
  failure-memory feedback -> curated shortlist loop.
- Read-only ingestion of historical memories from D:\\AI_APP\\Inverse_Designed_Platform.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from phoenix_cost import calculate_usage_cost

from .domain import CollaborationError, canonical_json, text as normalize_text
from .quant_tasks import QuantTaskService
from .redaction import redact
from .store import CollaborationStore, _id, _now
from .studio_templates import (
    DEFAULT_INDICATOR_PERIODS,
    DEFAULT_STRATEGY_TEMPLATE_ID,
    INVERSE_FACTORY_DB,
    INVERSE_PLATFORM_ROOT,
    STRATEGY_MONTHLY_WFO_PROTOCOL,
    STUDIO_TEMPLATES,
    get_template,
    load_inverse_platform_memories,
)
from .studio_verifiers import VERIFIER_CATALOG, run_verifier
from .research_exchange import (
    VALID_VERDICT_STATES as EXCHANGE_VERDICT_STATES,
    VERDICT_LABELS as EXCHANGE_VERDICT_LABELS,
    build_exchange_export_packet,
    compute_daily_relay_summary,
    ensure_exchange_schema,
    import_exchange_derivation,
    list_exchange_checkpoints,
    parse_external_derivation,
    update_exchange_verdict,
)
from .document_codec import decode_document, encode_exchange_document
from .math_engine import audit_equations_against_contract, extract_latex_equations

_STUDIO_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_quests(
 quest_id TEXT PRIMARY KEY,
 domain TEXT NOT NULL,
 status TEXT NOT NULL,
 revision INTEGER NOT NULL,
 updated_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS studio_candidates(
 candidate_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL REFERENCES studio_quests(quest_id),
 status TEXT NOT NULL,
 verdict TEXT NOT NULL,
 score REAL NOT NULL,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_candidates_quest ON studio_candidates(quest_id, score DESC);
CREATE TABLE IF NOT EXISTS studio_runs(
 run_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL REFERENCES studio_quests(quest_id),
 kind TEXT NOT NULL,
 status TEXT NOT NULL,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_runs_quest ON studio_runs(quest_id, created_at DESC);
CREATE TABLE IF NOT EXISTS studio_memories(
 memory_id TEXT PRIMARY KEY,
 quest_id TEXT,
 kind TEXT NOT NULL,
 domain TEXT NOT NULL,
 source_record_id TEXT UNIQUE,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_memories_filter ON studio_memories(kind, domain, created_at DESC);
CREATE TABLE IF NOT EXISTS studio_learning_exams(
 exam_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL REFERENCES studio_quests(quest_id),
 status TEXT NOT NULL,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS studio_model_telemetry(
 call_id TEXT PRIMARY KEY,
 quest_id TEXT,
 route_id TEXT NOT NULL,
 requested_model TEXT,
 actual_model TEXT,
 prefix_hash TEXT,
 prefix_chars INTEGER NOT NULL DEFAULT 0,
 suffix_chars INTEGER NOT NULL DEFAULT 0,
 prompt_tokens INTEGER NOT NULL DEFAULT 0,
 cached_tokens INTEGER NOT NULL DEFAULT 0,
 completion_tokens INTEGER NOT NULL DEFAULT 0,
 cache_hit_rate REAL NOT NULL DEFAULT 0.0,
 cost_usd REAL NOT NULL DEFAULT 0.0,
 savings_usd REAL NOT NULL DEFAULT 0.0,
 ttft_ms INTEGER,
 elapsed_ms INTEGER,
 deterministic INTEGER NOT NULL DEFAULT 0,
 seed INTEGER,
 system_fingerprint TEXT,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_telemetry_time ON studio_model_telemetry(created_at DESC);
CREATE TABLE IF NOT EXISTS studio_project_states(
 project_id TEXT PRIMARY KEY,
 lifecycle_state TEXT NOT NULL,
 closure_outcome TEXT NOT NULL DEFAULT '',
 closed_at TEXT,
 closure_reason TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL,
 updated_by TEXT NOT NULL DEFAULT 'local_owner',
 data_json TEXT NOT NULL);
"""

_VERDICT_RANK = {"GO": 4, "RE_ESTIMATE": 3, "NO_EFFECT": 2, "FAIL_CLOSED": 1, "PENDING": 0}
PROJECT_LIFECYCLE_STATES = ("active", "concluded")
PROJECT_CLOSURE_OUTCOMES = ("falsified_terminated", "completed")
PROJECT_CLOSURE_LABELS = {
    "falsified_terminated": "证伪终止",
    "completed": "顺利完成",
}
_ACTIVE_RUN_LOCK = threading.RLock()
_ACTIVE_RUN_CANCEL: dict[str, threading.Event] = {}
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="phoenix-studio")
_PREWARM_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="phoenix-prewarm")
_PREWARM_STATE: dict[str, Any] = {"runs": 0, "last_dataset": None, "last_elapsed_ms": None}


def _build_prefix_affinity_schedule(routes: list[str], total_rounds: int) -> list[str]:
    """Group consecutive rounds onto the same model route to keep server-side KV prefix cache hot.

    Example: routes=[A, B], total_rounds=4 -> [A, A, B, B] instead of [A, B, A, B].
    When total_rounds <= len(routes), each route runs once in declared order.
    """
    clean = [r for r in routes if r]
    if not clean or total_rounds <= 0:
        return []
    if len(clean) == 1 or total_rounds <= len(clean):
        return [clean[i % len(clean)] for i in range(total_rounds)]
    base, rem = divmod(total_rounds, len(clean))
    schedule: list[str] = []
    for idx, route in enumerate(clean):
        count = base + (1 if idx < rem else 0)
        schedule.extend([route] * count)
    return schedule


def _err(code: str, message: str, status: int = 409, details: dict[str, Any] | None = None) -> CollaborationError:
    return CollaborationError(code, message, status, details)


def _ensure_schema(connection: sqlite3.Connection) -> None:
    statement = ""
    for line in _STUDIO_SCHEMA.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""
    ensure_exchange_schema(connection)


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _extract_json_object(raw: str) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw.strip():
        raise _err("empty_proposal_payload", "内容为空，无法解析 JSON。", 422)
    cleaned = raw.strip()
    # Try direct JSON first
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"hypotheses": parsed}
    except ValueError:
        pass
    # Try fenced ```json ... ``` blocks (prefer the last valid one)
    blocks = re.findall(r"```(?:json)?\s*([\[{].*?[\]}])\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    for block in reversed(blocks):
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list):
                return {"hypotheses": parsed}
        except ValueError:
            continue
    # Last resort: find outermost {...}
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    raise _err("invalid_proposal_json", "未能从文本中解析出合法的 JSON 对象（需包含 hypotheses 数组或单个候选对象）。", 422)


def _normalize_str_list(items: Any, *, max_items: int = 20, max_len: int = 500) -> list[str]:
    if isinstance(items, str):
        items = [line.strip() for line in items.splitlines() if line.strip()]
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text:
            out.append(text[:max_len])
        if len(out) >= max_items:
            break
    return out


class StudioService:
    """Core service for Phoenix Research Studio."""

    def __init__(
        self,
        store: CollaborationStore,
        source_root: str | Path,
        *,
        inverse_db_path: Path | None = None,
        route_invoker: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.source_root = Path(source_root).resolve()
        self.inverse_db_path = inverse_db_path or INVERSE_FACTORY_DB
        self._route_invoker = route_invoker
        self._quant_service = QuantTaskService(store, self.source_root)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            conn.commit()

    # ── Catalogs & Routing ───────────────────────────────────────────

    def routes(self) -> dict[str, Any]:
        return self._quant_service.routes()

    def _find_route(self, route_id: str) -> dict[str, Any]:
        catalog = self.routes()
        all_routes = [*catalog.get("primary_routes", []), *catalog.get("alternate_routes", [])]
        for item in all_routes:
            if item.get("route_id") == route_id:
                return item
        raise _err("unknown_studio_route", f"未找到模型路线：{route_id}", 404)

    def _find_profile(self, route_id: str) -> dict[str, Any]:
        from runners.profiles import load_profiles

        for profile in load_profiles(self.source_root):
            if profile.get("profile_id") == route_id:
                return profile
        raise _err("unknown_studio_profile", f"服务端未配置执行器：{route_id}", 404)

    def bootstrap(self) -> dict[str, Any]:
        """Auto-seed the default 1st quest + 20 Inverse memories if empty, then return workspace overview."""
        with self.store._connection() as conn:
            _ensure_schema(conn)
            count = conn.execute("SELECT COUNT(*) FROM studio_quests").fetchone()[0]
        if count == 0:
            self.seed_default_workspace()
        quests = self.list_quests()
        projects = self.list_projects(quests=quests)
        memories = self.list_memories()
        return {
            "templates": list(STUDIO_TEMPLATES),
            "verifiers": list(VERIFIER_CATALOG),
            "routes": self.routes(),
            "quests": quests,
            "projects": projects,
            "memory_count": len(memories),
            "inverse_db_available": self.inverse_db_path.is_file(),
        }

    def seed_default_workspace(self) -> dict[str, Any]:
        """Create the 1st oscillation quest (e2a2b1c) and read-only import 20 Inverse memories."""
        existing = self.list_quests()
        quest = existing[0] if existing else self.create_quest(template_id="osc_inverse_design", actor="studio_seed")
        imported = self.import_inverse_memories(quest_id=quest["quest_id"])
        return {"quest_id": quest["quest_id"], "imported_memories": imported["imported_count"]}

    # ── Quests & Contracts ───────────────────────────────────────────

    def list_quests(self) -> list[dict[str, Any]]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            rows = conn.execute(
                "SELECT data_json FROM studio_quests ORDER BY updated_at DESC"
            ).fetchall()
            quests = [json.loads(r[0]) for r in rows]
            for q in quests:
                qid = q["quest_id"]
                c_rows = conn.execute(
                    "SELECT verdict, COUNT(*) FROM studio_candidates WHERE quest_id=? GROUP BY verdict", (qid,)
                ).fetchall()
                counts = {row[0]: row[1] for row in c_rows}
                q["candidate_count"] = sum(counts.values())
                q["go_count"] = counts.get("GO", 0)
                q["falsified_count"] = counts.get("NO_EFFECT", 0) + counts.get("FAIL_CLOSED", 0)
                q["shortlist_count"] = counts.get("GO", 0) + counts.get("RE_ESTIMATE", 0)
                ex_row = conn.execute(
                    "SELECT COUNT(*) FROM studio_exchange_checkpoints WHERE quest_id=?",
                    (qid,),
                ).fetchone()
                q["exchange_count"] = int(ex_row[0]) if ex_row else 0
                active_run = conn.execute(
                    "SELECT run_id, status FROM studio_runs WHERE quest_id=? AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
                    (qid,),
                ).fetchone()
                q["active_run_id"] = active_run[0] if active_run else None
                q["project_id"] = str(q.get("project_id") or f"proj_{qid}")
                q["project_title"] = str(q.get("project_title") or q.get("title") or "未命名项目")
                q["stage_index"] = max(1, int(q.get("stage_index") or 1))
                q["stage_milestone"] = str(q.get("stage_milestone") or "")
                q["origin_platform"] = str(q.get("origin_platform") or "")
                q["origin_title"] = str(q.get("origin_title") or "")
                q["origin_summary"] = str(q.get("origin_summary") or "")
            return quests

    def _load_project_states(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = conn.execute(
            "SELECT project_id, lifecycle_state, closure_outcome, closed_at, closure_reason, updated_at, updated_by, data_json "
            "FROM studio_project_states"
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            pid = str(row[0])
            raw_json: dict[str, Any] = {}
            try:
                raw_json = json.loads(row[7]) if row[7] else {}
            except ValueError:
                raw_json = {}
            out[pid] = {
                "project_id": pid,
                "lifecycle_state": str(row[1] or "active"),
                "closure_outcome": str(row[2] or ""),
                "closed_at": row[3] or None,
                "closure_reason": str(row[4] or ""),
                "updated_at": row[5] or None,
                "updated_by": str(row[6] or "local_owner"),
                "history": list(raw_json.get("history") or []),
            }
        return out

    @staticmethod
    def _format_project_lifecycle(state_row: dict[str, Any] | None) -> dict[str, Any]:
        if not state_row or state_row.get("lifecycle_state") != "concluded":
            return {
                "lifecycle_state": "active",
                "is_concluded": False,
                "closure_outcome": "",
                "closure_label": "",
                "closed_at": None,
                "closure_reason": "",
            }
        outcome = str(state_row.get("closure_outcome") or "")
        if outcome not in PROJECT_CLOSURE_LABELS:
            outcome = "falsified_terminated"
        return {
            "lifecycle_state": "concluded",
            "is_concluded": True,
            "closure_outcome": outcome,
            "closure_label": PROJECT_CLOSURE_LABELS[outcome],
            "closed_at": state_row.get("closed_at") or state_row.get("updated_at") or None,
            "closure_reason": str(state_row.get("closure_reason") or ""),
        }

    def list_projects(self, *, quests: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Group studio quests into top-level Research Projects with ordered evolution stages (S1 -> S2 -> SN)."""
        all_quests = quests if quests is not None else self.list_quests()
        with self.store._connection() as conn:
            _ensure_schema(conn)
            project_states = self._load_project_states(conn)
        groups: dict[str, list[dict[str, Any]]] = {}
        for q in all_quests:
            pid = str(q.get("project_id") or f"proj_{q['quest_id']}")
            groups.setdefault(pid, []).append(q)

        projects: list[dict[str, Any]] = []
        for pid, items in groups.items():
            ordered = sorted(items, key=lambda x: (int(x.get("stage_index") or 1), str(x.get("created_at") or "")))
            latest = ordered[-1]
            # Prefer explicit project_title from latest stage (or earliest non-default)
            proj_title = str(latest.get("project_title") or ordered[0].get("project_title") or latest.get("title") or "未命名项目")
            lc = self._format_project_lifecycle(project_states.get(pid))
            stages = [
                {
                    "quest_id": st["quest_id"],
                    "stage_index": int(st.get("stage_index") or (idx + 1)),
                    "title": st.get("title"),
                    "objective": st.get("objective"),
                    "stage_milestone": st.get("stage_milestone") or "",
                    "verifier_id": st.get("verifier_id"),
                    "status": st.get("status"),
                    "candidate_count": int(st.get("candidate_count") or 0),
                    "go_count": int(st.get("go_count") or 0),
                    "falsified_count": int(st.get("falsified_count") or 0),
                    "exchange_count": int(st.get("exchange_count") or 0),
                    "created_at": st.get("created_at"),
                    "updated_at": st.get("updated_at"),
                }
                for idx, st in enumerate(ordered)
            ]
            stage_updated = max((str(s.get("updated_at") or "") for s in stages), default="")
            projects.append(
                {
                    "project_id": pid,
                    "title": proj_title,
                    "domain": latest.get("domain") or "general",
                    "latest_quest_id": latest["quest_id"],
                    "latest_stage_index": stages[-1]["stage_index"],
                    "stage_count": len(stages),
                    "status": "concluded" if lc["is_concluded"] else ("frozen" if latest.get("status") == "frozen" else "active"),
                    "lifecycle_state": lc["lifecycle_state"],
                    "is_concluded": lc["is_concluded"],
                    "closure_outcome": lc["closure_outcome"],
                    "closure_label": lc["closure_label"],
                    "closed_at": lc["closed_at"],
                    "closure_reason": lc["closure_reason"],
                    "objective": latest.get("objective") or "",
                    "verifier_id": latest.get("verifier_id") or "",
                    "total_candidates": sum(s["candidate_count"] for s in stages),
                    "total_go": sum(s["go_count"] for s in stages),
                    "total_falsified": sum(s["falsified_count"] for s in stages),
                    "total_exchange": sum(s["exchange_count"] for s in stages),
                    "updated_at": stage_updated,
                    "stages": stages,
                }
            )
        active_projects = [p for p in projects if not p.get("is_concluded")]
        concluded_projects = [p for p in projects if p.get("is_concluded")]
        active_projects.sort(key=lambda p: str(p.get("updated_at") or ""), reverse=True)
        concluded_projects.sort(key=lambda p: str(p.get("closed_at") or p.get("updated_at") or ""), reverse=True)
        return [*active_projects, *concluded_projects]

    def update_project_lifecycle(
        self,
        project_id: str,
        *,
        lifecycle_state: str,
        closure_outcome: str = "",
        closed_at: str | None = None,
        closure_reason: str = "",
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        pid = str(project_id or "").strip()
        if not pid:
            raise _err("project_not_found", "项目 ID 不能为空。", 404)
        state_val = str(lifecycle_state or "").strip()
        if state_val not in PROJECT_LIFECYCLE_STATES:
            raise _err("invalid_lifecycle_state", f"不支持的项目状态：{state_val}", 422)
        outcome_val = str(closure_outcome or "").strip()
        reason_val = str(closure_reason or "").strip()[:1000]
        actor_val = str(actor or "local_owner").strip()[:80] or "local_owner"
        now = _now()

        if state_val == "concluded":
            if outcome_val not in PROJECT_CLOSURE_OUTCOMES:
                raise _err("invalid_closure_outcome", "完结项目必须选择结案标签：falsified_terminated（证伪终止）或 completed（顺利完成）。", 422)
            raw_closed = str(closed_at or "").strip()
            if raw_closed:
                if not re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?$", raw_closed):
                    raise _err("invalid_closed_at", "结案时间格式无效，请使用 YYYY-MM-DD 或 ISO-8601 时间戳。", 422)
                resolved_closed_at: str | None = raw_closed
            else:
                resolved_closed_at = now
        else:
            outcome_val = ""
            resolved_closed_at = None

        all_quests = self.list_quests()
        matched_quests = [q for q in all_quests if str(q.get("project_id") or f"proj_{q['quest_id']}") == pid]
        if not matched_quests:
            raise _err("project_not_found", f"未找到研究项目：{pid}", 404)

        with self.store._connection() as conn:
            _ensure_schema(conn)
            existing = self._load_project_states(conn).get(pid)
            history = list(existing.get("history") or []) if existing else []
            history.append(
                {
                    "action": "conclude" if state_val == "concluded" else "reopen",
                    "lifecycle_state": state_val,
                    "closure_outcome": outcome_val,
                    "closure_label": PROJECT_CLOSURE_LABELS.get(outcome_val, ""),
                    "closed_at": resolved_closed_at,
                    "closure_reason": reason_val,
                    "actor": actor_val,
                    "recorded_at": now,
                }
            )
            payload = {
                "project_id": pid,
                "lifecycle_state": state_val,
                "closure_outcome": outcome_val,
                "closure_label": PROJECT_CLOSURE_LABELS.get(outcome_val, ""),
                "closed_at": resolved_closed_at,
                "closure_reason": reason_val if state_val == "concluded" else "",
                "updated_at": now,
                "updated_by": actor_val,
                "history": history[-30:],
            }
            conn.execute(
                """INSERT INTO studio_project_states(
                    project_id, lifecycle_state, closure_outcome, closed_at,
                    closure_reason, updated_at, updated_by, data_json
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(project_id) DO UPDATE SET
                    lifecycle_state=excluded.lifecycle_state,
                    closure_outcome=excluded.closure_outcome,
                    closed_at=excluded.closed_at,
                    closure_reason=excluded.closure_reason,
                    updated_at=excluded.updated_at,
                    updated_by=excluded.updated_by,
                    data_json=excluded.data_json""",
                (
                    pid,
                    payload["lifecycle_state"],
                    payload["closure_outcome"],
                    payload["closed_at"],
                    payload["closure_reason"],
                    payload["updated_at"],
                    payload["updated_by"],
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            conn.commit()

        for proj in self.list_projects(quests=all_quests):
            if proj["project_id"] == pid:
                return proj
        raise _err("project_not_found", f"未找到研究项目：{pid}", 404)

    def _read_quest(self, conn: sqlite3.Connection, quest_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT data_json FROM studio_quests WHERE quest_id=?", (quest_id,)).fetchone()
        if not row:
            raise _err("quest_not_found", f"未找到研究课题：{quest_id}", 404)
        return json.loads(row[0])

    def create_quest(
        self,
        *,
        template_id: str | None = None,
        title: str | None = None,
        domain: str | None = None,
        objective: str | None = None,
        acceptance_criteria: list[str] | None = None,
        hard_constraints: list[str] | None = None,
        freedom_space: list[str] | None = None,
        cross_domain_lenses: list[str] | None = None,
        verifier_id: str | None = None,
        verifier_config: dict[str, Any] | None = None,
        gates: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        project_id: str | None = None,
        project_title: str | None = None,
        stage_index: int | None = None,
        stage_milestone: str | None = None,
        origin_platform: str | None = None,
        origin_title: str | None = None,
        origin_summary: str | None = None,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        tpl = get_template(template_id) if template_id else None
        effective_domain = str(domain or (tpl["domain"] if tpl else "general"))
        if tpl is None and effective_domain == "strategy" and not verifier_id:
            # Platform standard: all new strategy quests default to Monthly Rolling Walk-Forward Optimization.
            tpl = get_template(DEFAULT_STRATEGY_TEMPLATE_ID)
        quest_id = _id("qst")
        now = _now()
        chosen_budget = dict(tpl["budget"] if tpl else {"max_rounds": 3, "max_candidates": 8, "max_model_calls": 6, "wall_seconds": 300})
        if isinstance(budget, dict):
            chosen_budget.update(budget)
        chosen_budget["max_rounds"] = max(1, min(6, int(chosen_budget.get("max_rounds", 3))))
        chosen_budget["max_candidates"] = max(1, min(20, int(chosen_budget.get("max_candidates", 8))))
        chosen_budget["max_model_calls"] = max(1, min(20, int(chosen_budget.get("max_model_calls", 6))))
        chosen_budget["wall_seconds"] = max(30, min(900, int(chosen_budget.get("wall_seconds", 300))))

        resolved_title = normalize_text(title or (tpl["title"] if tpl else "新研究课题"), "title", max_length=200)
        resolved_project_id = str(project_id or "").strip()[:80]
        resolved_project_title = str(project_title or "").strip()[:200]
        resolved_stage_index = int(stage_index) if stage_index is not None else 1

        if resolved_project_id:
            siblings = [q for q in self.list_quests() if q.get("project_id") == resolved_project_id]
            if siblings:
                if not resolved_project_title:
                    resolved_project_title = str(siblings[-1].get("project_title") or siblings[0].get("project_title") or resolved_title)
                if stage_index is None:
                    resolved_stage_index = max(int(s.get("stage_index") or 1) for s in siblings) + 1
        else:
            resolved_project_id = _id("proj")
        if not resolved_project_title:
            resolved_project_title = resolved_title

        record = {
            "quest_id": quest_id,
            "project_id": resolved_project_id,
            "project_title": resolved_project_title,
            "stage_index": max(1, resolved_stage_index),
            "stage_milestone": str(stage_milestone or "").strip()[:240],
            "origin_platform": str(origin_platform if origin_platform is not None else (tpl.get("origin_platform", "") if tpl else "")).strip()[:80],
            "origin_title": str(origin_title if origin_title is not None else (tpl.get("origin_title", "") if tpl else "")).strip()[:200],
            "origin_summary": str(origin_summary if origin_summary is not None else (tpl.get("origin_summary", "") if tpl else "")).strip()[:2000],
            "template_id": tpl["template_id"] if tpl else "custom",
            "domain": effective_domain,
            "status": "draft",
            "revision": 1,
            "title": resolved_title,
            "objective": normalize_text(objective or (tpl["objective"] if tpl else "明确研究目标与验收判据"), "objective", max_length=4000),
            "acceptance_criteria": _normalize_str_list(acceptance_criteria if acceptance_criteria is not None else (tpl["acceptance_criteria"] if tpl else [])),
            "hard_constraints": _normalize_str_list(hard_constraints if hard_constraints is not None else (tpl["hard_constraints"] if tpl else [])),
            "freedom_space": _normalize_str_list(freedom_space if freedom_space is not None else (tpl["freedom_space"] if tpl else [])),
            "cross_domain_lenses": _normalize_str_list(cross_domain_lenses if cross_domain_lenses is not None else (tpl["cross_domain_lenses"] if tpl else [])),
            "verifier_id": str(verifier_id or (tpl["verifier_id"] if tpl else "learning_rubric_v1")),
            "verifier_config": dict(verifier_config if verifier_config is not None else (tpl["verifier_config"] if tpl else {})),
            "gates": dict(gates if gates is not None else (tpl["gates"] if tpl else {})),
            "budget": chosen_budget,
            "spec_schema_hint": dict(tpl["spec_schema_hint"]) if tpl and tpl.get("spec_schema_hint") else {},
            "contract_sha256": None,
            "created_by": actor,
            "created_at": now,
            "updated_at": now,
        }
        with self.store._connection() as conn:
            _ensure_schema(conn)
            conn.execute(
                "INSERT INTO studio_quests(quest_id, domain, status, revision, updated_at, data_json) VALUES(?,?,?,?,?,?)",
                (quest_id, record["domain"], record["status"], record["revision"], now, json.dumps(record, ensure_ascii=False)),
            )
            conn.commit()
        return record

    def update_quest(self, quest_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            was_frozen = quest["status"] == "frozen"
            prev_sha = quest.get("contract_sha256")
            prev_rev = int(quest["revision"])
            org_only_keys = {"project_id", "project_title", "stage_index", "stage_milestone", "origin_platform", "origin_title", "origin_summary", "actor"}
            mutated_keys = {k for k, v in updates.items() if v is not None and k not in {"unfreeze", "revision_reason"}}
            is_org_only = bool(mutated_keys) and mutated_keys.issubset(org_only_keys)
            if was_frozen and not updates.get("unfreeze") and not is_org_only:
                raise _err("quest_frozen", "契约已冻结；如需修改约束请先解锁草稿或新建课题版本。", 409)
            reason = str(updates.get("revision_reason") or "").strip()[:500]
            if was_frozen and updates.get("unfreeze") and not reason:
                raise _err("revision_reason_required", "解冻或修订已冻结契约必须填写 revision_reason（审计留痕要求）。", 422)
            for key in ("project_id", "project_title", "stage_milestone", "origin_platform", "origin_title"):
                if key in updates and updates[key] is not None:
                    quest[key] = str(updates[key]).strip()[:240]
            if "origin_summary" in updates and updates["origin_summary"] is not None:
                quest["origin_summary"] = str(updates["origin_summary"]).strip()[:2000]
            if "stage_index" in updates and updates["stage_index"] is not None:
                quest["stage_index"] = max(1, int(updates["stage_index"]))
            for key in ("title", "objective", "domain", "verifier_id"):
                if key in updates and updates[key] is not None:
                    quest[key] = str(updates[key]).strip()[:4000]
            for key in ("acceptance_criteria", "hard_constraints", "freedom_space", "cross_domain_lenses"):
                if key in updates and updates[key] is not None:
                    quest[key] = _normalize_str_list(updates[key])
            for key in ("verifier_config", "gates", "budget", "spec_schema_hint"):
                if key in updates and isinstance(updates[key], dict):
                    quest[key] = {**quest.get(key, {}), **updates[key]}
            if "lineage_stage_default" in updates and updates["lineage_stage_default"] is not None:
                quest["lineage_stage_default"] = max(1, min(4, int(updates["lineage_stage_default"])))
            if updates.get("unfreeze"):
                quest["status"] = "draft"
                quest["contract_sha256"] = None
            quest["revision"] = prev_rev + 1
            quest["updated_at"] = _now()
            if was_frozen or reason:
                revs = list(quest.get("contract_revisions") or [])
                revs.append(
                    {
                        "from_revision": prev_rev,
                        "to_revision": quest["revision"],
                        "action": "unfreeze_amend" if was_frozen else "draft_update",
                        "prev_contract_sha256": prev_sha,
                        "new_contract_sha256": quest.get("contract_sha256"),
                        "reason": reason or "草稿修订",
                        "actor": str(updates.get("actor") or "local_owner")[:80],
                        "updated_keys": sorted(k for k in updates.keys() if k not in {"unfreeze", "revision_reason", "actor"}),
                        "recorded_at": quest["updated_at"],
                    }
                )
                quest["contract_revisions"] = revs[-40:]
            conn.execute(
                "UPDATE studio_quests SET domain=?, status=?, revision=?, updated_at=?, data_json=? WHERE quest_id=?",
                (quest["domain"], quest["status"], quest["revision"], quest["updated_at"], json.dumps(quest, ensure_ascii=False), quest_id),
            )
            conn.commit()
            return quest

    def freeze_quest(self, quest_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            if not quest.get("objective") or not quest.get("hard_constraints"):
                raise _err("incomplete_contract", "冻结契约前请先写明研究目标和至少一条不可违背硬约束。", 422)
            contract_core = {
                "title": quest["title"],
                "objective": quest["objective"],
                "acceptance_criteria": quest["acceptance_criteria"],
                "hard_constraints": quest["hard_constraints"],
                "freedom_space": quest["freedom_space"],
                "verifier_id": quest["verifier_id"],
                "verifier_config": quest["verifier_config"],
                "gates": quest["gates"],
                "budget": quest["budget"],
            }
            quest["contract_sha256"] = _digest(contract_core)
            quest["status"] = "frozen"
            quest["revision"] = int(quest["revision"]) + 1
            quest["frozen_at"] = _now()
            quest["updated_at"] = quest["frozen_at"]
            revs = list(quest.get("contract_revisions") or [])
            if revs and not revs[-1].get("new_contract_sha256"):
                revs[-1]["new_contract_sha256"] = quest["contract_sha256"]
                revs[-1]["refrozen_at"] = quest["frozen_at"]
                quest["contract_revisions"] = revs
            conn.execute(
                "UPDATE studio_quests SET status=?, revision=?, updated_at=?, data_json=? WHERE quest_id=?",
                (quest["status"], quest["revision"], quest["updated_at"], json.dumps(quest, ensure_ascii=False), quest_id),
            )
            conn.commit()
            return quest

    def get_quest_detail(self, quest_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            cand_rows = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? ORDER BY created_at DESC", (quest_id,)
            ).fetchall()
            candidates = [json.loads(r[0]) for r in cand_rows]
            candidates.sort(
                key=lambda c: (
                    1 if c.get("selected_for_delivery") else 0,
                    _VERDICT_RANK.get(c.get("verdict", "PENDING"), 0),
                    float(c.get("score", 0.0)),
                ),
                reverse=True,
            )
            run_rows = conn.execute(
                "SELECT data_json FROM studio_runs WHERE quest_id=? ORDER BY created_at DESC LIMIT 12", (quest_id,)
            ).fetchall()
            runs = [json.loads(r[0]) for r in run_rows]
            mem_rows = conn.execute(
                "SELECT data_json FROM studio_memories WHERE quest_id=? OR domain=? ORDER BY created_at DESC LIMIT 60",
                (quest_id, quest["domain"]),
            ).fetchall()
            memories = [json.loads(r[0]) for r in mem_rows]
            exam_rows = conn.execute(
                "SELECT data_json FROM studio_learning_exams WHERE quest_id=? ORDER BY created_at DESC LIMIT 10",
                (quest_id,),
            ).fetchall()
            exams = [json.loads(r[0]) for r in exam_rows]
            exchange_checkpoints = list_exchange_checkpoints(conn, quest_id, limit=60)
            daily_relay = compute_daily_relay_summary(conn, quest_id, checkpoints=exchange_checkpoints)

            # Build lightweight Project-Level Panoramic Overview (sibling stages + top highlight candidates)
            pid = str(quest.get("project_id") or f"proj_{quest_id}")
            quest["project_id"] = pid
            quest["project_title"] = str(quest.get("project_title") or quest.get("title") or "未命名项目")
            quest["stage_index"] = max(1, int(quest.get("stage_index") or 1))
            quest["stage_milestone"] = str(quest.get("stage_milestone") or "")

            all_q_rows = conn.execute("SELECT data_json FROM studio_quests").fetchall()
            sib_quests = []
            for (qdj,) in all_q_rows:
                qd = json.loads(qdj)
                q_pid = str(qd.get("project_id") or f"proj_{qd['quest_id']}")
                if q_pid == pid:
                    sib_quests.append(qd)
            sib_quests.sort(key=lambda x: (int(x.get("stage_index") or 1), str(x.get("created_at") or "")))

            panoramic_stages: list[dict[str, Any]] = []
            for idx, sq in enumerate(sib_quests):
                sqid = sq["quest_id"]
                sc_rows = conn.execute("SELECT data_json FROM studio_candidates WHERE quest_id=?", (sqid,)).fetchall()
                scands = [json.loads(r[0]) for r in sc_rows]
                go_list = sorted([c for c in scands if c.get("verdict") == "GO"], key=lambda c: float(c.get("score") or 0), reverse=True)
                re_list = sorted([c for c in scands if c.get("verdict") == "RE_ESTIMATE"], key=lambda c: float(c.get("score") or 0), reverse=True)
                bad_list = sorted([c for c in scands if c.get("verdict") in {"NO_EFFECT", "FAIL_CLOSED"}], key=lambda c: float(c.get("score") or 0))
                other_list = [c for c in scands if c.get("verdict") not in {"GO", "RE_ESTIMATE", "NO_EFFECT", "FAIL_CLOSED"}]
                ordered_scands = go_list + re_list + other_list + bad_list
                # Pick up to 3 representative highlight nodes per stage (up to 2 winners/re_est + 1 falsified lesson)
                highlights = (go_list[:2] if go_list else re_list[:1]) + bad_list[:1]
                if not highlights and ordered_scands:
                    highlights = ordered_scands[:2]

                def _compact_cand(c: dict[str, Any]) -> dict[str, Any]:
                    prov = c.get("provenance") or {}
                    return {
                        "candidate_id": c.get("candidate_id"),
                        "name": c.get("name"),
                        "verdict": c.get("verdict"),
                        "score": c.get("score"),
                        "hypothesis": str(c.get("hypothesis") or "")[:240],
                        "summary": str((c.get("evaluation") or {}).get("summary") or "")[:240],
                        "cross_domain_lens": str(c.get("cross_domain_lens") or ""),
                        "parent_candidate_id": str(prov.get("parent_candidate_id") or ""),
                        "reopened_from_falsified": bool(prov.get("reopened_from_falsified")),
                        "trunk_id": str(prov.get("trunk_id") or ""),
                        "trunk_label": str(prov.get("trunk_label") or ""),
                        "round_index": int(prov.get("round_index") or 1),
                        "metrics": {
                            k: v
                            for k, v in ((c.get("evaluation") or {}).get("metrics") or {}).items()
                            if k in {"sharpe", "cagr_pct", "max_drawdown", "net_pnl", "constraints_passed", "constraints_total", "min_margin_pct"}
                        },
                    }

                ex_cnt = conn.execute("SELECT COUNT(*) FROM studio_exchange_checkpoints WHERE quest_id=?", (sqid,)).fetchone()[0]
                panoramic_stages.append(
                    {
                        "quest_id": sqid,
                        "stage_index": int(sq.get("stage_index") or (idx + 1)),
                        "title": sq.get("title"),
                        "objective": sq.get("objective"),
                        "stage_milestone": str(sq.get("stage_milestone") or ""),
                        "verifier_id": sq.get("verifier_id"),
                        "status": sq.get("status"),
                        "candidate_count": len(scands),
                        "go_count": len(go_list),
                        "re_estimate_count": len(re_list),
                        "falsified_count": len(bad_list),
                        "exchange_count": int(ex_cnt or 0),
                        "highlights": [_compact_cand(c) for c in highlights[:3]],
                        "candidates": [_compact_cand(c) for c in ordered_scands[:40]],
                    }
                )
            latest_stage_q = sib_quests[-1] if sib_quests else quest
            first_stage_q = sib_quests[0] if sib_quests else quest
            proj_lc = self._format_project_lifecycle(self._load_project_states(conn).get(pid))
            project_overview = {
                "project_id": pid,
                "title": quest["project_title"],
                "domain": quest.get("domain") or "general",
                "verifier_id": latest_stage_q.get("verifier_id") or quest.get("verifier_id") or "",
                "objective": latest_stage_q.get("objective") or quest.get("objective") or "",
                "hard_constraints": list(latest_stage_q.get("hard_constraints") or quest.get("hard_constraints") or []),
                "acceptance_criteria": list(latest_stage_q.get("acceptance_criteria") or quest.get("acceptance_criteria") or []),
                "origin_platform": str(first_stage_q.get("origin_platform") or quest.get("origin_platform") or ""),
                "origin_title": str(first_stage_q.get("origin_title") or quest.get("origin_title") or first_stage_q.get("title") or ""),
                "origin_summary": str(first_stage_q.get("origin_summary") or quest.get("origin_summary") or first_stage_q.get("objective") or ""),
                "lifecycle_state": proj_lc["lifecycle_state"],
                "is_concluded": proj_lc["is_concluded"],
                "closure_outcome": proj_lc["closure_outcome"],
                "closure_label": proj_lc["closure_label"],
                "closed_at": proj_lc["closed_at"],
                "closure_reason": proj_lc["closure_reason"],
                "stage_count": len(panoramic_stages),
                "total_candidates": sum(s["candidate_count"] for s in panoramic_stages),
                "total_go": sum(s["go_count"] for s in panoramic_stages),
                "total_falsified": sum(s["falsified_count"] for s in panoramic_stages),
                "total_exchange": sum(s["exchange_count"] for s in panoramic_stages),
                "stages": panoramic_stages,
            }

        shortlist = [c for c in candidates if c.get("verdict") in {"GO", "RE_ESTIMATE"} or c.get("selected_for_delivery")]
        return {
            "quest": quest,
            "candidates": candidates,
            "shortlist": shortlist,
            "runs": runs,
            "memories": memories,
            "exams": exams,
            "exchange_checkpoints": exchange_checkpoints,
            "daily_relay": daily_relay,
            "project_overview": project_overview,
            "shadow_tracks": self.shadow_tracks(quest_id),
            "model_governance": self.get_model_governance(quest_id=quest_id),
            "factory": self.get_factory_overview(quest_id),
            "routes": self.routes(),
        }

    # ── Memory & Cross-Domain Knowledge Library ──────────────────────

    def list_memories(self, *, domain: str | None = None, kind: str | None = None, quest_id: str | None = None) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if quest_id:
            clauses.append("(quest_id = ? OR domain = (SELECT domain FROM studio_quests WHERE quest_id = ?))")
            params.extend([quest_id, quest_id])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store._connection() as conn:
            _ensure_schema(conn)
            rows = conn.execute(
                f"SELECT data_json FROM studio_memories {where} ORDER BY created_at DESC LIMIT 120", params
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def create_memory(
        self,
        *,
        kind: str,
        title: str,
        summary: str,
        domain: str = "general",
        quest_id: str | None = None,
        conclusion: str = "",
        scope: str = "",
        reopen_conditions: str = "",
        source_domain: str = "",
        target_domain: str = "",
        isomorphic_mapping: str = "",
        failure_boundary: str = "",
        tags: list[str] | None = None,
        evidence_ref: str = "",
        source_record_id: str | None = None,
    ) -> dict[str, Any]:
        if kind not in {"knowledge_card", "finding", "failure"}:
            raise _err("invalid_memory_kind", "记忆类型必须是 knowledge_card / finding / failure。", 422)
        memory_id = _id("smem")
        now = _now()
        record = {
            "memory_id": memory_id,
            "quest_id": quest_id,
            "kind": kind,
            "domain": str(domain or "general"),
            "title": normalize_text(title, "title", max_length=240),
            "conclusion": str(conclusion or kind)[:120],
            "summary": normalize_text(summary, "summary", max_length=6000),
            "scope": str(scope or "")[:1000],
            "reopen_conditions": str(reopen_conditions or "")[:1500],
            "source_domain": str(source_domain or "")[:120],
            "target_domain": str(target_domain or "")[:120],
            "isomorphic_mapping": str(isomorphic_mapping or "")[:2000],
            "failure_boundary": str(failure_boundary or "")[:1500],
            "tags": _normalize_str_list(tags or [], max_items=12, max_len=40),
            "evidence_ref": str(evidence_ref or "")[:500],
            "source_record_id": source_record_id,
            "created_at": now,
        }
        with self.store._connection() as conn:
            _ensure_schema(conn)
            if source_record_id:
                existing = conn.execute(
                    "SELECT data_json FROM studio_memories WHERE source_record_id=?", (source_record_id,)
                ).fetchone()
                if existing:
                    return json.loads(existing[0])
            conn.execute(
                "INSERT INTO studio_memories(memory_id, quest_id, kind, domain, source_record_id, created_at, data_json) VALUES(?,?,?,?,?,?,?)",
                (memory_id, quest_id, kind, record["domain"], source_record_id, now, json.dumps(record, ensure_ascii=False)),
            )
            conn.commit()
        return record

    def import_inverse_memories(self, *, quest_id: str | None = None) -> dict[str, Any]:
        """Idempotently import all 20 read-only memories from Inverse_Designed_Platform."""
        loaded = load_inverse_platform_memories(self.inverse_db_path)
        imported = 0
        skipped = 0
        with self.store._connection() as conn:
            _ensure_schema(conn)
            for item in loaded:
                src_id = item["source_record_id"]
                exists = conn.execute(
                    "SELECT 1 FROM studio_memories WHERE source_record_id=?", (src_id,)
                ).fetchone()
                if exists:
                    skipped += 1
                    continue
                mem_id = _id("smem")
                now = item.get("origin_updated_at") or _now()
                record = {**item, "memory_id": mem_id, "quest_id": quest_id, "created_at": now}
                conn.execute(
                    "INSERT INTO studio_memories(memory_id, quest_id, kind, domain, source_record_id, created_at, data_json) VALUES(?,?,?,?,?,?,?)",
                    (mem_id, quest_id, record["kind"], record["domain"], src_id, now, json.dumps(record, ensure_ascii=False)),
                )
                imported += 1
            conn.commit()
        return {
            "source_db": str(self.inverse_db_path),
            "total_found": len(loaded),
            "imported_count": imported,
            "skipped_existing": skipped,
        }

    # ── Prompt Packet Builder (Prefix-Cache Split + Equal Guidance) ──

    def build_guidance_messages(
        self,
        quest: dict[str, Any],
        *,
        role: str = "diverge",
        focus_note: str = "",
        candidates: list[dict[str, Any]] | None = None,
        memories: list[dict[str, Any]] | None = None,
        round_index: int = 1,
    ) -> dict[str, Any]:
        """Split guidance context into an immutable byte-identical `system` prefix and a volatile `user` suffix.

        Keeping quest objective, constraints, Monthly WFO rules, default indicator periods,
        verifier schema and JSON output contract inside `messages[0]` (system) ensures
        DeepSeek KV prefix caching hits across rounds 1..N of the same quest.
        """
        cands = candidates or []
        mems = memories or []
        failure_mems = [m for m in mems if m.get("kind") == "failure"][:10]
        finding_mems = [m for m in mems if m.get("kind") != "failure"][:8]

        prior_lines = []
        for c in cands[:12]:
            ev = c.get("evaluation") or {}
            jev = c.get("jev_sentinel") or {}
            jev_note = ""
            if jev.get("status") == "ok":
                jev_note = (
                    f" | JEV:{jev.get('verdict_tag')}("
                    f"漂移{float(jev.get('contradiction_risk') or 0) * 100:.0f}%,"
                    f"踩坑{float(jev.get('repeat_failure_risk') or 0) * 100:.0f}%)"
                )
            prior_lines.append(
                f"- [{c.get('verdict')}] {c.get('name')} (score={c.get('score')}): "
                f"{ev.get('summary') or c.get('mechanism', '')[:120]}{jev_note} | spec={json.dumps(c.get('spec', {}), ensure_ascii=False)}"
            )
        fail_lines = [
            f"- {m.get('title')} ({m.get('conclusion')}): {str(m.get('summary', ''))[:140]} | 重开条件: {str(m.get('reopen_conditions', ''))[:80]}"
            for m in failure_mems
        ]
        find_lines = [
            f"- {m.get('title')}: {str(m.get('summary', ''))[:140]}"
            for m in finding_mems
        ]

        role_instructions = {
            "diverge": (
                "你是「逆向设计与跨界发散」研究员。请严格遵守硬约束，不要重复已证伪方向，在自由空间内提出 "
                "2–3 个结构差异明显、带跨学科同构思路且可被本课题验证器直接检验的新候选方案。"
                "如果认为已无值得探索的新方向，返回 hypotheses: [] 并在 research_notes 说明收敛结论。"
            ),
            "refine": (
                f"你是第 {round_index} 轮「逆向迭代与证伪改进」研究员。请结合上一轮实测结果与失败原因，"
                "针对性改进高潜力方向或提出新切入点，返回 1–2 个可执行新候选；严禁重复已有 spec。"
            ),
            "review": (
                "你是「红队挑刺与定义一致性审查官」。逐项核对候选的机制叙述、跨界类比与可执行 spec 是否矛盾或暗含作弊/前视，"
                "指出脆弱边界并给出 JSON 评审结论。"
            ),
            "examiner": (
                "你是「新型学习模式反诘考官」。不要出教科书背诵题，请围绕课题目标与验收标准，"
                "设计 2 道暴露隐藏假设的边界反例题 + 1 道跨学科同构迁移题。"
            ),
        }

        output_example = {
            "hypotheses": [
                {
                    "name": "简洁方案名（不超过 24 字）",
                    "cross_domain_lens": "来源学科与同构机制（如：控制论阻尼反馈 / 图论最小割 / 信息论熵增）",
                    "hypothesis": "核心假设与可证伪预测",
                    "mechanism": "与下方 spec 逐项对应的精确规则说明",
                    "failure_conditions": "什么实测结果会彻底否定此方案",
                    "spec": quest.get("spec_schema_hint") or {},
                }
            ],
            "research_notes": "本轮跨界思路与相对历史记忆的差异说明",
        }

        if role == "examiner":
            output_example = {
                "exam_title": "反诘验收测试",
                "questions": [
                    {"id": "q1", "kind": "boundary_counterexample", "prompt": "边界反例题 1", "rubric": "判定真正理解的关键点"},
                    {"id": "q2", "kind": "boundary_counterexample", "prompt": "边界反例题 2", "rubric": "判定真正理解的关键点"},
                    {"id": "q3", "kind": "cross_domain_transfer", "prompt": "跨学科迁移题", "rubric": "需要说清结构同构与失效边界"},
                ],
            }

        # ── 1) IMMUTABLE SYSTEM PREFIX (byte-identical across rounds 1..N of this quest) ──
        static_sections = [
            f"# Phoenix 研究工作室 · {quest['title']} ({quest['quest_id']})",
            f"## 研究目标\n{quest['objective']}",
            "## 验收标准\n" + ("\n".join(f"- {x}" for x in quest.get("acceptance_criteria") or []) or "- 见目标"),
            "## 不可违背硬约束（红线）\n" + ("\n".join(f"- {x}" for x in quest.get("hard_constraints") or []) or "- 无"),
        ]
        if quest.get("domain") == "strategy" and quest.get("verifier_id") == "walk_forward_v1":
            ind_lines = "\n".join(f"- {k}: {v}" for k, v in DEFAULT_INDICATOR_PERIODS.items())
            static_sections.append(
                "## 平台固定策略研发协议（Walk-Forward 三窗滚动 · 防泄露 · 中频 10/20/60/90 默认周期）\n"
                + "\n".join(f"- {rule}" for rule in STRATEGY_MONTHLY_WFO_PROTOCOL)
                + "\n\n### 理论论证默认指标周期表（严禁在理论论证阶段随意魔改周期）\n"
                + ind_lines
            )
        static_sections.extend(
            [
                "## 允许探索的自由空间\n" + ("\n".join(f"- {x}" for x in quest.get("freedom_space") or []) or "- 自由探索"),
                "## 推荐跨界视角\n" + ("、".join(quest.get("cross_domain_lenses") or []) or "控制论、信息论、博弈论、数学建模"),
                f"## 绑定验证器与门槛\nverifier_id: {quest['verifier_id']}\ngates: {json.dumps(quest.get('gates', {}), ensure_ascii=False, sort_keys=True)}\nspec 结构提示: {json.dumps(quest.get('spec_schema_hint', {}), ensure_ascii=False, sort_keys=True)}",
                "## 输出格式（严格只输出一个 ```json 代码块，确保可被程序解析）\n```json\n"
                + json.dumps(output_example, ensure_ascii=False, indent=2)
                + "\n```",
            ]
        )
        system_prefix = "\n\n".join(static_sections)

        # ── 2) VOLATILE PER-ROUND USER SUFFIX (changes every round without invalidating system KV cache) ──
        role_sec = f"## 本轮角色任务\n{role_instructions.get(role, role_instructions['diverge'])}"
        dynamic_sections = [role_sec]
        guardrails_chars = 0
        focus_chars = 0
        candidates_chars = 0
        memories_chars = 0
        if quest.get("domain") == "strategy":
            try:
                from .strategy_factory import build_factory_overview, format_factory_prompt_section

                with self.store._connection() as conn:
                    _ensure_schema(conn)
                    factory_ov = build_factory_overview(conn, quest=quest, candidates=cands)
                factory_sec = format_factory_prompt_section(factory_ov)
                if factory_sec:
                    dynamic_sections.append(factory_sec)
                    guardrails_chars = len(factory_sec)
            except Exception:
                pass
        if focus_note.strip():
            focus_sec = f"## 所有者本轮聚焦提示\n{focus_note.strip()}"
            dynamic_sections.append(focus_sec)
            focus_chars = len(focus_sec)
        if prior_lines:
            cand_sec = "## 本课题已有候选实测结果（请勿重复）\n" + "\n".join(prior_lines)
            dynamic_sections.append(cand_sec)
            candidates_chars = len(cand_sec)
        if fail_lines:
            fail_sec = "## 历史已证伪 / 避坑记忆（切勿重踩）\n" + "\n".join(fail_lines)
            dynamic_sections.append(fail_sec)
            memories_chars += len(fail_sec)
        if find_lines:
            find_sec = "## 历史有效发现与知识卡片\n" + "\n".join(find_lines)
            dynamic_sections.append(find_sec)
            memories_chars += len(find_sec)
        user_suffix = "\n\n".join(dynamic_sections)

        prefix_hash = hashlib.sha256(system_prefix.encode("utf-8")).hexdigest()[:16]
        prefix_chars = len(system_prefix)
        suffix_chars = len(user_suffix)
        return {
            "system": system_prefix,
            "user": user_suffix,
            "messages": [
                {"role": "system", "content": system_prefix},
                {"role": "user", "content": user_suffix},
            ],
            "prompt": f"{system_prefix}\n\n{user_suffix}",
            "prefix_hash": prefix_hash,
            "prefix_chars": prefix_chars,
            "suffix_chars": suffix_chars,
            "prefix_ratio": round(prefix_chars / max(1, prefix_chars + suffix_chars), 4),
            "suffix_breakdown": {
                "role_chars": len(role_sec),
                "guardrails_chars": guardrails_chars,
                "focus_chars": focus_chars,
                "candidates_chars": candidates_chars,
                "memories_chars": memories_chars,
                "candidate_count": len(prior_lines),
                "memory_count": len(fail_lines) + len(find_lines),
            },
        }

    def build_guidance_prompt(
        self,
        quest: dict[str, Any],
        *,
        role: str = "diverge",
        focus_note: str = "",
        candidates: list[dict[str, Any]] | None = None,
        memories: list[dict[str, Any]] | None = None,
        round_index: int = 1,
    ) -> str:
        return self.build_guidance_messages(
            quest,
            role=role,
            focus_note=focus_note,
            candidates=candidates,
            memories=memories,
            round_index=round_index,
        )["prompt"]

    def export_guidance_packet(
        self,
        quest_id: str,
        *,
        role: str = "diverge",
        target_route_id: str = "antigravity-gemini-4-neon",
        focus_note: str = "",
    ) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        route = self._find_route(target_route_id)
        built = self.build_guidance_messages(
            quest,
            role=role,
            focus_note=focus_note,
            candidates=detail["candidates"],
            memories=detail["memories"],
        )
        return {
            "quest_id": quest_id,
            "role": role,
            "route_id": route["route_id"],
            "route_label": f"{route['display_model']} · {route['client_name']}",
            "dispatch_mode": route["dispatch_mode"],
            "requested_model": route.get("requested_model"),
            "prompt": built["prompt"],
            "prefix_hash": built["prefix_hash"],
            "prefix_chars": built["prefix_chars"],
            "suffix_chars": built["suffix_chars"],
            "prefix_ratio": built["prefix_ratio"],
            "generated_at": _now(),
        }

    # ── DeepInfer-Inspired Read-Only Async Pre-Warm & Telemetry ──────

    def _prewarm_wfo_async(self, quest: dict[str, Any] | None) -> None:
        """Overlap CPU read-only WFO dataset/feature pre-loading with remote LLM latency."""
        if not isinstance(quest, dict) or quest.get("verifier_id") != "walk_forward_v1":
            return
        vcfg = quest.get("verifier_config") or {}
        ds_path = vcfg.get("dataset_path")

        def _worker() -> None:
            try:
                from .walk_forward_verifier import _precompute_wfo_features, load_wfo_dataset

                t0 = time.monotonic()
                ds, src = load_wfo_dataset(ds_path)
                _precompute_wfo_features(ds, truncate_before=None)
                _PREWARM_STATE["runs"] = int(_PREWARM_STATE.get("runs") or 0) + 1
                _PREWARM_STATE["last_dataset"] = str(src)
                _PREWARM_STATE["last_elapsed_ms"] = max(0, int(round((time.monotonic() - t0) * 1000)))
            except Exception:
                pass

        try:
            _PREWARM_EXECUTOR.submit(_worker)
        except Exception:
            pass

    def _record_model_telemetry(self, entry: dict[str, Any]) -> None:
        try:
            with self.store._connection() as conn:
                _ensure_schema(conn)
                conn.execute(
                    """INSERT OR REPLACE INTO studio_model_telemetry(
                        call_id, quest_id, route_id, requested_model, actual_model,
                        prefix_hash, prefix_chars, suffix_chars,
                        prompt_tokens, cached_tokens, completion_tokens, cache_hit_rate,
                        cost_usd, savings_usd, ttft_ms, elapsed_ms,
                        deterministic, seed, system_fingerprint, created_at, data_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        entry["call_id"],
                        entry.get("quest_id"),
                        entry["route_id"],
                        entry.get("requested_model"),
                        entry.get("actual_model"),
                        entry.get("prefix_hash"),
                        int(entry.get("prefix_chars") or 0),
                        int(entry.get("suffix_chars") or 0),
                        int(entry.get("prompt_tokens") or 0),
                        int(entry.get("cached_tokens") or 0),
                        int(entry.get("completion_tokens") or 0),
                        float(entry.get("cache_hit_rate") or 0.0),
                        float(entry.get("cost_usd") or 0.0),
                        float(entry.get("savings_usd") or 0.0),
                        entry.get("ttft_ms"),
                        entry.get("elapsed_ms"),
                        1 if entry.get("deterministic") else 0,
                        entry.get("seed"),
                        entry.get("system_fingerprint"),
                        entry["created_at"],
                        json.dumps(redact(entry), ensure_ascii=False),
                    ),
                )
                conn.commit()
        except Exception:
            pass

    # ── Model Runner Invocation (Unified across all automatic routes) ─

    def _invoke_route(
        self,
        route_id: str,
        prompt: str,
        *,
        quest_id: str,
        role: str = "planner",
        timeout_seconds: int = 120,
        cancel_event: threading.Event | None = None,
        messages: list[dict[str, Any]] | None = None,
        prefix_meta: dict[str, Any] | None = None,
        deterministic: bool = False,
        seed: int | None = None,
        prewarm_quest: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        route = self._find_route(route_id)
        if route["dispatch_mode"] == "manual_handoff":
            raise _err(
                "manual_route_requires_export",
                f"{route['display_model']} · {route['client_name']} 为人工接手路线，请使用「复制跨界引导包」并导入返回结果。",
                409,
            )
        if prewarm_quest is not None:
            self._prewarm_wfo_async(prewarm_quest)
        pmeta = prefix_meta or {}
        if self._route_invoker is not None:
            call_kwargs: dict[str, Any] = {
                "route_id": route_id,
                "prompt": prompt,
                "quest_id": quest_id,
                "role": role,
                "timeout_seconds": timeout_seconds,
            }
            try:
                sig = inspect.signature(self._route_invoker)
                params = sig.parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                if accepts_var_kw or "messages" in params:
                    call_kwargs["messages"] = messages or [{"role": "user", "content": prompt}]
                if accepts_var_kw or "deterministic" in params:
                    call_kwargs["deterministic"] = deterministic
                if accepts_var_kw or "seed" in params:
                    call_kwargs["seed"] = seed
            except (TypeError, ValueError):
                pass
            receipt = self._route_invoker(**call_kwargs)
            cost_info = calculate_usage_cost(
                str(receipt.get("actual_model") or receipt.get("requested_model") or ""),
                receipt.get("usage"),
            )
            self._record_model_telemetry(
                {
                    "call_id": receipt.get("receipt_id") or _id("stel"),
                    "quest_id": quest_id,
                    "route_id": route_id,
                    "requested_model": receipt.get("requested_model"),
                    "actual_model": receipt.get("actual_model"),
                    "prefix_hash": pmeta.get("prefix_hash"),
                    "prefix_chars": pmeta.get("prefix_chars", 0),
                    "suffix_chars": pmeta.get("suffix_chars", len(prompt)),
                    "prompt_tokens": cost_info["prompt_tokens"],
                    "cached_tokens": cost_info["cached_tokens"],
                    "completion_tokens": cost_info["completion_tokens"],
                    "cache_hit_rate": cost_info["cache_hit_rate"],
                    "cost_usd": cost_info["cost_usd"],
                    "savings_usd": cost_info["savings_usd"],
                    "ttft_ms": receipt.get("ttft_ms"),
                    "elapsed_ms": receipt.get("elapsed_ms")
                    or (int(round(float(receipt.get("elapsed_seconds") or 0) * 1000)) if receipt.get("elapsed_seconds") is not None else None),
                    "deterministic": bool(deterministic),
                    "seed": seed if deterministic else None,
                    "system_fingerprint": receipt.get("system_fingerprint"),
                    "created_at": _now(),
                }
            )
            return receipt

        from runners.base import RunnerRequest
        from runners.factory import create_runner

        profile = self._find_profile(route_id)
        if not profile.get("enabled"):
            reasons = "；".join(profile.get("blocked_reasons") or ["该路线当前未启用"])
            raise _err("route_disabled", f"路线 {route_id} 不可自动派发：{reasons}", 409)
        allowed_roles = profile.get("roles") or ["planner"]
        runner_role = role if role in allowed_roles else allowed_roles[0]
        session_id = _id("stusess")
        run_id = _id("sturun")
        data_root = self.store.project_root.resolve()
        work_dir = data_root / "collaboration_data" / "agent_workspaces" / session_id
        work_dir.mkdir(parents=True, exist_ok=True)
        resolved_messages = messages if (isinstance(messages, list) and messages) else [{"role": "user", "content": prompt}]
        request = RunnerRequest(
            run_id=run_id,
            task_id=quest_id,
            session_id=session_id,
            role=runner_role,
            profile=profile,
            native_session_id=None,
            prompt=prompt,
            messages=resolved_messages,
            work_dir=work_dir,
            timeout_seconds=timeout_seconds,
            data_root=data_root,
            deterministic=bool(deterministic),
            seed=seed if (deterministic or seed is not None) else None,
        )
        runner = create_runner(profile, self.source_root)
        started = time.monotonic()
        result = runner.run(
            request,
            emit=lambda _event: None,
            cancelled=lambda: bool(cancel_event and cancel_event.is_set()),
        )
        elapsed = round(time.monotonic() - started, 2)
        elapsed_ms = result.elapsed_ms if result.elapsed_ms is not None else max(0, int(round(elapsed * 1000)))
        if result.status != "completed" or not (result.text or "").strip():
            raise _err(
                "studio_model_call_failed",
                f"{route['display_model']} ({route['client_name']}) 调用失败：{redact(result.error or result.status)}",
                502,
            )
        actual_model = result.actual_model
        cost_info = calculate_usage_cost(str(actual_model or profile.get("model") or ""), result.usage)
        self._record_model_telemetry(
            {
                "call_id": run_id,
                "quest_id": quest_id,
                "route_id": route_id,
                "requested_model": profile.get("model"),
                "actual_model": actual_model,
                "prefix_hash": pmeta.get("prefix_hash"),
                "prefix_chars": pmeta.get("prefix_chars", 0),
                "suffix_chars": pmeta.get("suffix_chars", len(prompt)),
                "prompt_tokens": cost_info["prompt_tokens"],
                "cached_tokens": cost_info["cached_tokens"],
                "completion_tokens": cost_info["completion_tokens"],
                "cache_hit_rate": cost_info["cache_hit_rate"],
                "cost_usd": cost_info["cost_usd"],
                "savings_usd": cost_info["savings_usd"],
                "ttft_ms": result.ttft_ms,
                "elapsed_ms": elapsed_ms,
                "deterministic": bool(deterministic),
                "seed": (seed if seed is not None else 42) if deterministic else None,
                "system_fingerprint": result.system_fingerprint,
                "created_at": _now(),
            }
        )
        return {
            "receipt_id": run_id,
            "route_id": route_id,
            "route_label": f"{route['display_model']} · {route['client_name']}",
            "requested_model": profile.get("model"),
            "actual_model": actual_model,
            "actual_model_display": actual_model or "未确认",
            "native_session_id": result.native_session_id,
            "elapsed_seconds": elapsed,
            "elapsed_ms": elapsed_ms,
            "ttft_ms": result.ttft_ms,
            "system_fingerprint": result.system_fingerprint,
            "deterministic": bool(deterministic),
            "seed": (seed if seed is not None else 42) if deterministic else None,
            "prefix_hash": pmeta.get("prefix_hash"),
            "prefix_chars": pmeta.get("prefix_chars", 0),
            "suffix_chars": pmeta.get("suffix_chars", 0),
            "usage": result.usage,
            "cached_tokens": cost_info["cached_tokens"],
            "cache_hit_rate": cost_info["cache_hit_rate"],
            "cost_usd": cost_info["cost_usd"],
            "savings_usd": cost_info["savings_usd"],
            "text": redact(result.text),
        }

    # ── Candidate Ingestion, JEV Pre-Flight Sentinel & Verification ──

    def _run_jev_sentinel(
        self,
        quest: dict[str, Any],
        item: dict[str, Any],
        memories: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Fast System One pre-flight sentinel (v2 calibrated: numeric mismatch / unimplemented rule / repeat)."""
        if os.environ.get("PHOENIX_DISABLE_JEV_SENTINEL") == "1":
            return {"status": "disabled"}
        try:
            from runners.jev_client import evaluate_jev, read_jev_api_key

            from . import jev_sentinel as js
        except Exception:
            return {"status": "unavailable"}

        key, _src = read_jev_api_key()
        if not key:
            return {"status": "unconfigured"}

        version = js.SENTINEL_VERSION
        try:
            state, questions = js.build_request(quest, item, memories, version=version)
            det = js.deterministic_checks(quest, item)
            res = evaluate_jev(state=state, questions=questions, model="jev-1.14.0", timeout_seconds=18.0)
            scored = js.score_answers(res.get("answers") or {}, version=version, deterministic=det)
            c_risk = scored["contradiction_risk"]
            r_risk = scored["repeat_failure_risk"]
            parts = scored.get("parts") or {}
            det_notes = []
            if det.get("unknown_fields"):
                det_notes.append(f"未知 spec 字段 {', '.join(det['unknown_fields'])}")
            if det.get("hard_constraint_breaches"):
                det_notes.append("；".join(det["hard_constraint_breaches"]))
            return {
                "status": "ok",
                "sentinel_version": version,
                "model": res.get("actual_model") or "jev-1.14.0",
                "latency_ms": res.get("latency_ms"),
                **scored,
                "summary": (
                    f"JEV ({res.get('actual_model')}) 预检 {scored['verdict_tag']}：数值不一致 "
                    f"{parts.get('numeric_mismatch', 0) * 100:.0f}% · 未实现规则 {parts.get('unimplemented_rule', 0) * 100:.0f}% · "
                    f"重复踩坑 {r_risk * 100:.0f}% · 可证伪 {scored['falsifiability_score']:.2f}/2.00"
                    + (f" · 规则检查：{'；'.join(det_notes)}" if det_notes else "")
                    + "。"
                ),
                "checked_at": _now(),
                "contradiction_risk": c_risk,
                "repeat_failure_risk": r_risk,
            }
        except Exception as exc:
            return {
                "status": "error",
                "sentinel_version": version,
                "error": redact(str(exc))[:240],
                "checked_at": _now(),
            }

    def run_jev_sentinel_for_candidate(self, quest_id: str, candidate_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
        memories = self.list_memories(domain=quest["domain"], quest_id=quest_id)
        sentinel = self._run_jev_sentinel(quest, cand, memories)
        if sentinel.get("status") == "unconfigured":
            raise _err("jev_key_missing", "尚未配置 TYPESAFE_API_KEY，请先点击顶栏「JEV API」设置密钥。", 400)
        cand["jev_sentinel"] = sentinel
        cand["updated_at"] = _now()
        with self.store._connection() as conn:
            conn.execute(
                "UPDATE studio_candidates SET data_json=? WHERE candidate_id=?",
                (json.dumps(cand, ensure_ascii=False), candidate_id),
            )
            conn.commit()
        return cand

    def _verify_spec(self, quest: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
        allowed_roots = [
            self.source_root,
            self.store.project_root.resolve(),
            INVERSE_PLATFORM_ROOT / "engines",
        ]
        return run_verifier(
            quest["verifier_id"],
            spec,
            {
                "verifier_config": quest.get("verifier_config") or {},
                "gates": quest.get("gates") or {},
                "hard_constraints": quest.get("hard_constraints") or [],
            },
            allowed_roots=allowed_roots,
        )

    def _save_candidate(
        self,
        quest: dict[str, Any],
        item: dict[str, Any],
        *,
        provenance: dict[str, Any],
        auto_verify: bool = True,
        round_index: int = 0,
    ) -> dict[str, Any]:
        name = normalize_text(str(item.get("name") or item.get("title") or "未命名候选"), "name", max_length=160)
        hypothesis = str(item.get("hypothesis") or item.get("description") or "").strip()[:2000]
        mechanism = str(item.get("mechanism") or hypothesis or "").strip()[:3000]
        failure_conditions = str(item.get("failure_conditions") or "").strip()[:1000]
        cross_domain_lens = str(item.get("cross_domain_lens") or "").strip()[:300]
        raw_spec = item.get("spec")
        if isinstance(raw_spec, str) and raw_spec.strip().startswith("{"):
            try:
                parsed_spec = json.loads(raw_spec)
                raw_spec = parsed_spec if isinstance(parsed_spec, dict) else {}
            except ValueError:
                raw_spec = {}
        spec = raw_spec if isinstance(raw_spec, dict) else {}
        spec_hash = _digest(spec)

        existing_candidates: list[dict[str, Any]] = []
        with self.store._connection() as conn:
            _ensure_schema(conn)
            existing_rows = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=?", (quest["quest_id"],)
            ).fetchall()
            for row in existing_rows:
                old = json.loads(row[0])
                existing_candidates.append(old)
                if old.get("spec_sha256") == spec_hash and old.get("name") == name:
                    return {**old, "_duplicate": True}

        candidate_id = _id("scnd")
        now = _now()
        evaluation: dict[str, Any] | None = None
        status = "proposed"
        verdict = "PENDING"
        score = 0.0

        # Pre-flight JEV System One sentinel annotation (definition consistency + pitfall dedup)
        prior_memories = self.list_memories(domain=quest["domain"], quest_id=quest["quest_id"])
        jev_sentinel = self._run_jev_sentinel(
            quest,
            {
                "name": name,
                "cross_domain_lens": cross_domain_lens,
                "hypothesis": hypothesis,
                "mechanism": mechanism,
                "failure_conditions": failure_conditions,
                "spec": spec,
            },
            prior_memories,
        )

        if auto_verify:
            if quest.get("verifier_id") == "walk_forward_v1" and not spec:
                evaluation = {
                    "schema": "phoenix-studio-verifier/v1",
                    "verifier_id": quest["verifier_id"],
                    "passed": False,
                    "verdict": "FAIL_CLOSED",
                    "score": -100.0,
                    "summary": "拦截空 spec={}：模型输出缺少可执行月度滚动参数，拒绝静默回退至静态对照基线 WFO-0。",
                    "metrics": {},
                    "baseline_metrics": {},
                    "increment": {},
                    "gates": [{"name": "可执行 spec 非空校验", "passed": False, "actual": "spec={}", "threshold": "非空参数字典"}],
                    "checks": [{"name": "可执行 spec 非空校验", "passed": False, "detail": "模型返回的 spec 为空对象 {}，已拦截以防静默运行静态基线 WFO-0"}],
                    "failure_reasons": ["模型返回的 spec 为空对象 {}，缺少可执行月度滚动参数"],
                }
                verdict = "FAIL_CLOSED"
                score = -100.0
                status = "failed_validation"
            else:
                try:
                    raw_evaluation = self._verify_spec(quest, spec)
                    from .strategy_factory import apply_factory_gates

                    with self.store._connection() as conn:
                        _ensure_schema(conn)
                        evaluation, _ = apply_factory_gates(
                            conn,
                            quest=quest,
                            candidate_id=candidate_id,
                            evaluation=raw_evaluation,
                            existing_candidates=existing_candidates,
                        )
                        conn.commit()
                    verdict = str(evaluation.get("verdict") or "RE_ESTIMATE")
                    score = float(evaluation.get("score") or 0.0)
                    status = "verified" if verdict == "GO" else ("shortlisted" if verdict == "RE_ESTIMATE" else "rejected")
                except Exception as exc:
                    evaluation = {
                        "schema": "phoenix-studio-verifier/v1",
                        "verifier_id": quest["verifier_id"],
                        "passed": False,
                        "verdict": "FAIL_CLOSED",
                        "score": -100.0,
                        "summary": f"验证器执行失败：{exc}",
                        "metrics": {},
                        "baseline_metrics": {},
                        "increment": {},
                        "gates": [],
                        "checks": [{"name": "验证器运行", "passed": False, "detail": str(exc)}],
                        "failure_reasons": [str(exc)],
                    }
                    verdict = "FAIL_CLOSED"
                    score = -100.0
                    status = "failed_validation"

        from .model_governance import resolve_model_snapshot

        stamped_provenance = dict(provenance or {})
        stamped_provenance.setdefault("model_snapshot", resolve_model_snapshot(stamped_provenance, now))
        raw_lineage = item.get("lineage") if isinstance(item.get("lineage"), dict) else None
        lineage_block = None
        if raw_lineage:
            lineage_block = {
                "parent_ids": [str(x).strip() for x in (raw_lineage.get("parent_ids") or []) if str(x).strip()][:8],
                "stage": int(raw_lineage["stage"]) if isinstance(raw_lineage.get("stage"), int) else None,
                "edge_kind": str(raw_lineage.get("edge_kind") or "refine")[:32],
                "edge_label": str(raw_lineage.get("edge_label") or "")[:60],
                "branch_reason": str(raw_lineage.get("branch_reason") or "")[:400],
                "source": str(raw_lineage.get("source") or "recorded")[:24],
            }

        native_rob = evaluation.pop("robustness_audit", None) if isinstance(evaluation, dict) else None
        record = {
            "candidate_id": candidate_id,
            "quest_id": quest["quest_id"],
            "name": name,
            "cross_domain_lens": cross_domain_lens,
            "hypothesis": hypothesis,
            "mechanism": mechanism,
            "failure_conditions": failure_conditions,
            "spec": spec,
            "spec_sha256": spec_hash,
            "status": status,
            "verdict": verdict,
            "score": score,
            "round_index": round_index,
            "selected_for_delivery": False,
            "provenance": stamped_provenance,
            "lineage": lineage_block,
            "jev_sentinel": jev_sentinel if jev_sentinel.get("status") in {"ok", "error"} else None,
            "evaluation": evaluation,
            "robustness_audit": native_rob if isinstance(native_rob, dict) and native_rob.get("label") else None,
            "definition_review": None,
            "created_at": now,
            "updated_at": now,
        }
        with self.store._connection() as conn:
            _ensure_schema(conn)
            conn.execute(
                "INSERT INTO studio_candidates(candidate_id, quest_id, status, verdict, score, created_at, data_json) VALUES(?,?,?,?,?,?,?)",
                (candidate_id, quest["quest_id"], status, verdict, score, now, json.dumps(record, ensure_ascii=False)),
            )
            conn.commit()

        # Auto-record structured failure memory for eliminated candidates so future rounds never repeat dead ends
        if evaluation and verdict in {"FAIL_CLOSED", "NO_EFFECT"}:
            self.create_memory(
                kind="failure",
                domain=quest["domain"],
                quest_id=quest["quest_id"],
                title=f"证伪淘汰：{name}",
                conclusion=verdict,
                summary=f"{evaluation.get('summary', '')}\n失败项：{'；'.join(evaluation.get('failure_reasons') or ['无增量'])}",
                scope=f"课题 {quest['title']} · 验证器 {quest['verifier_id']}",
                reopen_conditions=failure_conditions or "需提出结构不同的新机制再重开",
                source_domain=cross_domain_lens or quest["domain"],
                target_domain=quest["domain"],
                tags=[verdict, provenance.get("route_label") or "external"],
                evidence_ref=f"candidate:{candidate_id}",
                source_record_id=f"cand_fail:{candidate_id}",
            )
        return record

    def import_proposals(
        self,
        quest_id: str,
        *,
        raw_text: str,
        source_label: str = "外部模型导入（如 Antigravity · Gemini 4 Neon）",
        route_id: str | None = None,
        requested_model: str | None = None,
        actual_model: str | None = None,
        auto_verify: bool = True,
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
        parsed = _extract_json_object(raw_text)
        items = parsed.get("hypotheses")
        if items is None and any(k in parsed for k in ("name", "hypothesis", "spec")):
            items = [parsed]
        if not isinstance(items, list):
            raise _err("missing_hypotheses", "导入的 JSON 需要包含 hypotheses 数组或单个候选对象。", 422)

        hay = f"{source_label or ''} {actual_model or ''}".lower()
        eff_route_id = (route_id or "").strip()
        if not eff_route_id:
            eff_route_id = "antigravity-gemini-4-neon" if ("gemini" in hay or "antigravity" in hay) else "external"
        eff_requested = (requested_model or "").strip() or (
            actual_model or ("gemini-4-neon" if eff_route_id == "antigravity-gemini-4-neon" else source_label.split("·")[0].strip())
        )

        provenance = {
            "source_kind": "external_import",
            "route_id": eff_route_id,
            "route_label": source_label,
            "requested_model": eff_requested,
            "actual_model": actual_model,
            "actual_model_display": actual_model or "未确认",
            "imported_at": _now(),
        }
        created: list[dict[str, Any]] = []
        duplicates = 0
        for item in items[:10]:
            if not isinstance(item, dict):
                continue
            saved = self._save_candidate(quest, item, provenance=provenance, auto_verify=auto_verify, round_index=0)
            if saved.get("_duplicate"):
                duplicates += 1
            else:
                created.append(saved)

        notes = str(parsed.get("research_notes") or "").strip()
        if not created and notes:
            self.create_memory(
                kind="finding",
                domain=quest["domain"],
                quest_id=quest_id,
                title=f"导入研究结论（{source_label}）",
                conclusion="external_notes",
                summary=notes,
                scope=quest["title"],
            )
        return {
            "quest_id": quest_id,
            "imported_count": len(created),
            "duplicates_skipped": duplicates,
            "candidates": created,
            "research_notes": notes,
        }

    def run_single_guidance(
        self,
        quest_id: str,
        *,
        route_id: str,
        role: str = "diverge",
        focus_note: str = "",
        auto_verify: bool = True,
        deterministic: bool = False,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Any model can lead/diverge a single round directly (or emit a copyable packet for manual routes)."""
        route = self._find_route(route_id)
        if route["dispatch_mode"] == "manual_handoff":
            return {
                "mode": "manual_packet",
                "packet": self.export_guidance_packet(quest_id, role=role, target_route_id=route_id, focus_note=focus_note),
            }
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        built = self.build_guidance_messages(
            quest,
            role=role,
            focus_note=focus_note,
            candidates=detail["candidates"],
            memories=detail["memories"],
            round_index=1,
        )
        receipt = self._invoke_route(
            route_id,
            built["prompt"],
            quest_id=quest_id,
            role="planner",
            messages=built["messages"],
            prefix_meta=built,
            deterministic=deterministic,
            seed=seed,
            prewarm_quest=quest,
        )
        parsed = _extract_json_object(receipt["text"])
        items = parsed.get("hypotheses")
        if items is None and any(k in parsed for k in ("name", "hypothesis", "spec")):
            items = [parsed]
        items = items if isinstance(items, list) else []

        provenance = {
            "source_kind": "automatic_guidance",
            "route_id": receipt["route_id"],
            "route_label": receipt["route_label"],
            "requested_model": receipt["requested_model"],
            "actual_model": receipt["actual_model"],
            "actual_model_display": receipt["actual_model_display"],
            "receipt_id": receipt["receipt_id"],
            "elapsed_seconds": receipt["elapsed_seconds"],
        }
        created = []
        for item in items[:5]:
            if isinstance(item, dict):
                saved = self._save_candidate(quest, item, provenance=provenance, auto_verify=auto_verify, round_index=1)
                if not saved.get("_duplicate"):
                    created.append(saved)
        return {
            "mode": "automatic",
            "receipt": {k: v for k, v in receipt.items() if k != "text"},
            "candidates": created,
            "research_notes": str(parsed.get("research_notes") or ""),
        }

    def verify_candidate(self, quest_id: str, candidate_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            other_rows = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id!=?",
                (quest_id, candidate_id),
            ).fetchall()
            other_candidates = [json.loads(r[0]) for r in other_rows]

        raw_evaluation = self._verify_spec(quest, cand.get("spec") or {})
        native_rob = raw_evaluation.pop("robustness_audit", None) if isinstance(raw_evaluation, dict) else None
        from .strategy_factory import apply_factory_gates

        with self.store._connection() as conn:
            _ensure_schema(conn)
            evaluation, _ = apply_factory_gates(
                conn,
                quest=quest,
                candidate_id=candidate_id,
                evaluation=raw_evaluation,
                existing_candidates=other_candidates,
            )
            verdict = str(evaluation.get("verdict") or "RE_ESTIMATE")
            score = float(evaluation.get("score") or 0.0)
            cand["evaluation"] = evaluation
            if isinstance(native_rob, dict) and native_rob.get("label"):
                cand["robustness_audit"] = native_rob
            cand["verdict"] = verdict
            cand["score"] = score
            cand["status"] = "verified" if verdict == "GO" else ("shortlisted" if verdict == "RE_ESTIMATE" else "rejected")
            cand["updated_at"] = _now()
            conn.execute(
                "UPDATE studio_candidates SET status=?, verdict=?, score=?, data_json=? WHERE candidate_id=?",
                (cand["status"], verdict, score, json.dumps(cand, ensure_ascii=False), candidate_id),
            )
            conn.commit()
        return cand

    def reject_candidate_definition(
        self, quest_id: str, candidate_id: str, *, reason: str, reviewer: str = "local_owner"
    ) -> dict[str, Any]:
        reason_text = normalize_text(reason, "reason", max_length=2000)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            cand["status"] = "failed_definition"
            cand["verdict"] = "FAIL_CLOSED"
            cand["score"] = -100.0
            cand["definition_review"] = {
                "passed": False,
                "reviewer": reviewer,
                "reason": reason_text,
                "reviewed_at": _now(),
            }
            cand["updated_at"] = _now()
            conn.execute(
                "UPDATE studio_candidates SET status=?, verdict=?, score=?, data_json=? WHERE candidate_id=?",
                (cand["status"], cand["verdict"], cand["score"], json.dumps(cand, ensure_ascii=False), candidate_id),
            )
            conn.commit()
        self.create_memory(
            kind="failure",
            domain=quest["domain"],
            quest_id=quest_id,
            title=f"定义不一致拦截：{cand['name']}",
            conclusion="failed_definition",
            summary=reason_text,
            scope=f"定义审阅 · {reviewer}",
            reopen_conditions="修正机制说明与可执行 spec 一致后作为新候选重新提交",
            evidence_ref=f"candidate:{candidate_id}",
            source_record_id=f"def_reject:{candidate_id}",
        )
        return cand

    def annotate_candidate(self, quest_id: str, candidate_id: str, *, key: str, value: Any) -> dict[str, Any]:
        """Attach an auxiliary audit block (e.g. robustness_audit, lineage) to a candidate record."""
        allowed = {"robustness_audit", "research_note", "lineage"}
        if key not in allowed:
            raise _err("annotation_key_not_allowed", f"不支持的候选注记字段：{key}", 422)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            cand[key] = value
            cand["updated_at"] = _now()
            conn.execute(
                "UPDATE studio_candidates SET data_json=? WHERE candidate_id=?",
                (json.dumps(cand, ensure_ascii=False), candidate_id),
            )
            conn.commit()
        return cand

    # ── Model-Agnostic Governance (Lifecycle, Point-in-Time Scorecard, Canary) ─

    def get_model_governance(self, *, quest_id: str | None = None) -> dict[str, Any]:
        from .model_governance import build_model_governance

        with self.store._connection() as conn:
            _ensure_schema(conn)
            return build_model_governance(conn, routes_catalog=self.routes(), quest_id=quest_id)

    def update_model_lifecycle(
        self,
        model_key: str,
        *,
        status: str,
        assigned_roles: list[str] | None = None,
        display_name: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        from .model_governance import upsert_model_lifecycle

        clean_key = str(model_key or "").strip()[:80]
        if not clean_key:
            raise _err("invalid_model_key", "模型标识不能为空。", 422)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            try:
                record = upsert_model_lifecycle(
                    conn,
                    model_key=clean_key,
                    status=status,
                    assigned_roles=assigned_roles,
                    display_name=display_name,
                    notes="" if notes is None else notes,
                )
            except ValueError as exc:
                raise _err("invalid_model_lifecycle", str(exc), 422) from exc
        return record

    def run_model_canary(self, quest_id: str, *, target_key: str = "typesafe-jev-sentinel") -> dict[str, Any]:
        from .model_governance import run_jev_quick_canary

        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        memories = detail["memories"]
        if target_key != "typesafe-jev-sentinel":
            raise _err("unsupported_canary_target", f"当前支持在线金丝雀探针的目标为 typesafe-jev-sentinel（收到：{target_key}）。", 422)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            probe = run_jev_quick_canary(conn, quest=quest, memories=memories)
        return {"probe": probe, "governance": self.get_model_governance(quest_id=quest_id)}

    def get_lineage_graph(self, *, quest_id: str | None = None, scope: str = "all") -> dict[str, Any]:
        from .lineage_graph import build_lineage_graph

        with self.store._connection() as conn:
            _ensure_schema(conn)
            return build_lineage_graph(conn, quest_id=quest_id, scope=scope)

    def save_portfolio_evaluation(self, record: dict[str, Any]) -> dict[str, Any]:
        from .lineage_graph import save_portfolio_evaluation as _save_peval

        with self.store._connection() as conn:
            _ensure_schema(conn)
            return _save_peval(conn, record)

    # ── Strategy Factory (Orthogonality, Trial Budget, 3-Stage Pipeline) ─

    def get_factory_overview(self, quest_id: str) -> dict[str, Any]:
        from .strategy_factory import build_factory_overview

        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            cand_rows = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? ORDER BY score DESC", (quest_id,)
            ).fetchall()
            candidates = [json.loads(r[0]) for r in cand_rows]
            return build_factory_overview(conn, quest=quest, candidates=candidates)

    def backfill_factory_returns(self, quest_id: str, *, max_candidates: int = 12) -> dict[str, Any]:
        """Re-compute daily return series for historical champions lacking stored curves (read-only on verdicts)."""
        from .strategy_factory import (
            ensure_factory_schema,
            is_strategy_quest,
            load_quest_returns,
            save_candidate_returns,
        )

        with self.store._connection() as conn:
            _ensure_schema(conn)
            ensure_factory_schema(conn)
            quest = self._read_quest(conn, quest_id)
            if not is_strategy_quest(quest):
                raise _err("not_strategy_quest", "当前课题不是策略课题，无需补算日收益相关矩阵。", 422)
            cand_rows = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? ORDER BY score DESC", (quest_id,)
            ).fetchall()
            candidates = [json.loads(r[0]) for r in cand_rows]
            stored = load_quest_returns(conn, quest_id)

        targets = [
            c
            for c in candidates
            if (c.get("verdict") == "GO" or c.get("selected_for_delivery"))
            and (c["candidate_id"] not in stored or stored[c["candidate_id"]].get("points_count", 0) < 20)
        ][: max(1, min(20, int(max_candidates)))]

        indexed: list[str] = []
        errors: list[dict[str, str]] = []
        for cand in targets:
            cid = cand["candidate_id"]
            try:
                ev = self._verify_spec(quest, cand.get("spec") or {})
                dr = ev.get("daily_returns")
                with self.store._connection() as conn:
                    ensure_factory_schema(conn)
                    pts = save_candidate_returns(
                        conn,
                        candidate_id=cid,
                        quest_id=quest_id,
                        verifier_id=str(quest.get("verifier_id") or ""),
                        eval_window=str(ev.get("eval_window") or ""),
                        daily_returns=dr,
                    )
                    conn.commit()
                if pts >= 20:
                    indexed.append(cid)
            except Exception as exc:
                errors.append({"candidate_id": cid, "name": cand.get("name") or cid, "error": redact(str(exc))[:200]})

        return {
            "quest_id": quest_id,
            "indexed_count": len(indexed),
            "indexed_ids": indexed,
            "errors": errors,
            "factory": self.get_factory_overview(quest_id),
        }

    def record_factory_pipeline_stage(
        self,
        quest_id: str,
        candidate_id: str,
        *,
        stage: str,
        payload: dict[str, Any],
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .strategy_factory import record_pipeline_stage

        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            item = record_pipeline_stage(conn, quest=quest, candidate=cand, stage=stage, payload=payload, actor=actor)
            conn.commit()
        return {"item": item, "factory": self.get_factory_overview(quest_id)}

    def promote_factory_candidate(
        self,
        quest_id: str,
        candidate_id: str,
        *,
        promote: bool = True,
        note: str = "",
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .strategy_factory import promote_pipeline_candidate

        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            item = promote_pipeline_candidate(
                conn, quest=quest, candidate=cand, promote=promote, note=note, actor=actor
            )
            conn.commit()
        return {"item": item, "factory": self.get_factory_overview(quest_id)}

    def list_factory_baselines(self) -> list[dict[str, Any]]:
        from .strategy_factory import list_production_baselines

        with self.store._connection() as conn:
            _ensure_schema(conn)
            res = list_production_baselines(conn)
            conn.commit()
            return res

    def upsert_factory_baseline(self, payload: dict[str, Any], *, actor: str = "local_owner") -> dict[str, Any]:
        from .strategy_factory import list_production_baselines, upsert_production_baseline

        with self.store._connection() as conn:
            _ensure_schema(conn)
            item = upsert_production_baseline(conn, payload, actor=actor)
            conn.commit()
            all_items = list_production_baselines(conn)
        return {"baseline": item, "baselines": all_items}

    def delete_factory_baseline(self, baseline_id: str) -> dict[str, Any]:
        from .strategy_factory import delete_production_baseline, list_production_baselines

        with self.store._connection() as conn:
            _ensure_schema(conn)
            deleted = delete_production_baseline(conn, baseline_id)
            if not deleted:
                raise _err("baseline_not_found", f"未找到上线基线：{baseline_id}", 404)
            conn.commit()
            all_items = list_production_baselines(conn)
        return {"deleted": True, "baseline_id": baseline_id, "baselines": all_items}

    def import_factory_baseline_track(
        self,
        baseline_id: str,
        payload: dict[str, Any],
        *,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .strategy_factory import import_production_baseline_track, list_production_baselines

        with self.store._connection() as conn:
            _ensure_schema(conn)
            result = import_production_baseline_track(
                conn,
                baseline_id,
                records=payload.get("records"),
                csv_text=payload.get("csv_text"),
                source_candidate_id=payload.get("source_candidate_id"),
                default_segment=str(payload.get("default_segment") or "STRICT_WFO_OOS"),
                default_release_id=str(payload.get("default_release_id") or ""),
                merge_mode=str(payload.get("merge_mode") or "replace"),
                actor=actor,
            )
            conn.commit()
            all_items = list_production_baselines(conn)
        return {**result, "baselines": all_items}

    def discover_factory_m600_baselines(self, *, quant_stock_root: str | None = None) -> dict[str, Any]:
        from .strategy_factory import DEFAULT_QUANT_STOCK_ROOT, discover_m600_baselines

        with self.store._connection() as conn:
            _ensure_schema(conn)
            res = discover_m600_baselines(conn, quant_stock_root=quant_stock_root or DEFAULT_QUANT_STOCK_ROOT)
            conn.commit()
        return res

    def compare_factory_candidate_baselines(
        self,
        quest_id: str,
        candidate_id: str,
        *,
        baseline_id: str | None = None,
    ) -> dict[str, Any]:
        from .strategy_factory import compare_candidate_against_baselines

        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            res = compare_candidate_against_baselines(conn, quest=quest, candidate=cand, baseline_id=baseline_id)
            conn.commit()
        return res

    def export_candidate_handoff(self, quest_id: str, candidate_id: str) -> dict[str, Any]:
        """Export a single prototype's structured optimizer handoff JSON package (v3 with 6+1 gate & search contract)."""
        from .strategy_factory import (
            build_optimizer_contract,
            evaluate_graduation_gate,
            list_production_baselines,
            load_baseline_tracks,
            load_quest_returns,
        )

        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            baselines = list_production_baselines(conn)
            baseline_tracks = load_baseline_tracks(conn)
            cand_ret = load_quest_returns(conn, quest_id).get(candidate_id)
            conn.commit()

        overview = self.get_factory_overview(quest_id)
        pipe_item = next((x for x in overview["pipeline"]["items"] if x["candidate_id"] == candidate_id), None)
        stage1_raw = (pipe_item or {}).get("stage1_raw") or {}
        graduation = (pipe_item or {}).get("graduation") or evaluate_graduation_gate(
            quest=quest,
            candidate=cand,
            stage1_raw=stage1_raw,
            trial_budget=overview["trial_budget"],
            baselines=baselines,
            cand_returns=cand_ret,
            baseline_tracks=baseline_tracks,
        )
        optimizer_contract = build_optimizer_contract(quest, cand, stage1_raw, graduation)
        vcfg = quest.get("verifier_config") or {}
        return {
            "schema": "phoenix-strategy-handoff/v3",
            "exported_at": _now(),
            "quest_id": quest_id,
            "quest_title": quest.get("title"),
            "verifier_id": quest.get("verifier_id"),
            "graduation_verdict": graduation,
            "active_live_baselines": [b for b in baselines if b.get("enabled")],
            "candidate": {
                "candidate_id": candidate_id,
                "name": cand.get("name"),
                "verdict": cand.get("verdict"),
                "score": cand.get("score"),
                "style_scope": graduation.get("style_scope"),
                "cross_domain_lens": cand.get("cross_domain_lens"),
                "hypothesis": cand.get("hypothesis"),
                "mechanism": cand.get("mechanism"),
                "failure_conditions": cand.get("failure_conditions"),
                "spec": cand.get("spec") or {},
            },
            "parameter_contract": {
                "dof_count": optimizer_contract["dof_count"],
                "total_grid_points": optimizer_contract["total_grid_points"],
                "fixed_invariants": optimizer_contract["fixed_invariants"],
                "fixed_overlay_params": optimizer_contract["fixed_overlay_params"],
                "tunable_search_space": optimizer_contract["tunable_search_space"],
            },
            "recommended_optimizer": optimizer_contract["recommended_optimizer"],
            "wfo_protocol": {
                "data_start": vcfg.get("data_start") or "2023-01-01",
                "eval_start": vcfg.get("eval_start") or "2025-01-01",
                "lookback_windows_months": vcfg.get("lookback_windows_months") or [12, 18, 24],
                "reopt_step_months": int(vcfg.get("reopt_step_months") or 3),
                "allow_partial_tail_step": bool(vcfg.get("allow_partial_tail_step", True)),
                "opt_objective_default": str(vcfg.get("opt_objective") or "sharpe"),
                "opt_objectives_supported": ["sharpe", "return", "drawdown"],
                "medium_freq_indicator_cycles": vcfg.get("cycle_candidates") or [10, 20, 60, 90],
            },
            "stage1_raw_baseline": stage1_raw,
            "factory_guardrails": {
                "trial_budget": overview["trial_budget"],
                "max_champion_corr": overview["orthogonality"]["threshold"],
                "blind_decay_limit": 0.35,
                "sealed_pool_one_shot_rule": "封存池仅允许一次性最终盲测，严禁反哺调参。",
            },
        }

    # ── Forward Shadow Tracking (locked specs, forward-only paper book) ─

    def shadow_tracks(self, quest_id: str) -> list[dict[str, Any]]:
        from .shadow_tracker import ensure_shadow_schema

        with self.store._connection() as conn:
            _ensure_schema(conn)
            ensure_shadow_schema(conn)
            rows = conn.execute(
                "SELECT data_json FROM studio_shadow_tracks WHERE quest_id=? ORDER BY created_at DESC", (quest_id,)
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def shadow_lock(
        self,
        quest_id: str,
        *,
        candidate_ids: list[str],
        start_date: str,
        label: str = "",
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .shadow_tracker import ensure_shadow_schema, spec_sha256

        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(start_date or "")):
            raise _err("invalid_shadow_start", "影子跟踪起始日格式应为 YYYY-MM-DD。", 422)
        if not candidate_ids:
            raise _err("missing_shadow_candidates", "请至少选择一个候选进入影子跟踪。", 422)
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        by_id = {c["candidate_id"]: c for c in detail["candidates"]}
        entries = []
        for idx, cid in enumerate(candidate_ids):
            cand = by_id.get(cid)
            if not cand:
                raise _err("candidate_not_found", f"未找到候选：{cid}", 404)
            if cand.get("verdict") == "FAIL_CLOSED":
                raise _err("shadow_candidate_failed", f"红线淘汰候选不可进入影子跟踪：{cand['name']}", 409)
            spec = dict(cand.get("spec") or {})
            entries.append(
                {
                    "candidate_id": cid,
                    "name": cand["name"],
                    "role": "primary" if idx == 0 else "challenger",
                    "verdict_at_lock": cand.get("verdict"),
                    "score_at_lock": cand.get("score"),
                    "spec": spec,
                    "spec_sha256": spec_sha256(spec),
                }
            )
        now = _now()
        track = {
            "track_id": _id("shadow"),
            "quest_id": quest_id,
            "label": label.strip()[:120] or f"前向影子跟踪 · 自 {start_date}",
            "status": "active",
            "start_date": start_date,
            "locked_at": now,
            "locked_by": actor,
            "engine_version": "v2",
            "contract_sha256": quest.get("contract_sha256"),
            "baseline_spec": dict((quest.get("verifier_config") or {}).get("baseline_spec") or {}),
            "entries": entries,
            "rules": [
                "锁定后 spec 以 SHA-256 固定，每次记账前校验，不允许修改。",
                "账本自起始日前一交易日收盘空仓开始，信号次日开盘成交，只读最新本地行情快照。",
                "影子结果只作前向证据记录，不回流用于参数优化。",
            ],
            "history": [],
            "last_refresh": None,
            "created_at": now,
            "updated_at": now,
        }
        with self.store._connection() as conn:
            _ensure_schema(conn)
            ensure_shadow_schema(conn)
            conn.execute(
                "INSERT INTO studio_shadow_tracks(track_id, quest_id, status, created_at, updated_at, data_json) VALUES(?,?,?,?,?,?)",
                (track["track_id"], quest_id, track["status"], now, now, json.dumps(track, ensure_ascii=False)),
            )
            conn.commit()
        return track

    def shadow_refresh(self, quest_id: str, track_id: str) -> dict[str, Any]:
        from .shadow_tracker import ensure_shadow_schema, refresh_track
        from .studio_templates import EXTENDED_OSC_DATA, INVERSE_OSC_DATA

        with self.store._connection() as conn:
            _ensure_schema(conn)
            ensure_shadow_schema(conn)
            row = conn.execute(
                "SELECT data_json FROM studio_shadow_tracks WHERE quest_id=? AND track_id=?", (quest_id, track_id)
            ).fetchone()
        if not row:
            raise _err("shadow_track_not_found", f"未找到影子跟踪：{track_id}", 404)
        track = json.loads(row[0])
        base_path = EXTENDED_OSC_DATA if EXTENDED_OSC_DATA.is_file() else INVERSE_OSC_DATA
        try:
            result = refresh_track(track, base_path)
        except Exception as exc:
            raise _err("shadow_refresh_failed", f"影子记账失败：{redact(str(exc))[:300]}", 409) from exc
        track["last_refresh"] = result
        track["history"] = (track.get("history") or [])[-199:] + [
            {
                "refreshed_at": result["refreshed_at"],
                "last_data_day": result["last_data_day"],
                "forward_days": result["forward_days"],
                "nets": {e["candidate_id"]: e["net_pnl"] for e in result["entries"]},
                "baseline_net": result["baseline"]["net_pnl"],
            }
        ]
        track["updated_at"] = _now()
        with self.store._connection() as conn:
            conn.execute(
                "UPDATE studio_shadow_tracks SET status=?, updated_at=?, data_json=? WHERE track_id=?",
                (track["status"], track["updated_at"], json.dumps(track, ensure_ascii=False), track_id),
            )
            conn.commit()
        return track

    def shadow_sync_data(self, quest_id: str, track_id: str) -> dict[str, Any]:
        """Pull latest verified Orange Pi 5 Plus daily bars into Phoenix's shadow snapshot dir, then refresh the shadow book."""
        import subprocess
        import sys
        from .shadow_tracker import ensure_shadow_schema

        with self.store._connection() as conn:
            _ensure_schema(conn)
            ensure_shadow_schema(conn)
            row = conn.execute(
                "SELECT 1 FROM studio_shadow_tracks WHERE quest_id=? AND track_id=?", (quest_id, track_id)
            ).fetchone()
        if not row:
            raise _err("shadow_track_not_found", f"未找到影子跟踪：{track_id}", 404)

        script_path = (self.source_root / "scripts" / "pull_orangepi_shadow_snapshot.py").resolve()
        if not script_path.is_file():
            raise _err("shadow_pull_script_missing", "未找到 Orange Pi 拉取脚本 scripts/pull_orangepi_shadow_snapshot.py。", 500)

        conda_py = Path(r"C:\ProgramData\miniconda3\python.exe")
        py_exe = str(conda_py) if conda_py.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [py_exe, "-B", str(script_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                cwd=str(self.source_root),
            )
        except subprocess.TimeoutExpired as exc:
            raise _err("shadow_pull_timeout", "从 Orange Pi 拉取最新行情超时（90s），请检查网络或 Z: 共享盘状态。", 504) from exc
        except OSError as exc:
            raise _err("shadow_pull_failed", f"启动行情拉取进程失败：{redact(str(exc))[:200]}", 500) from exc

        if proc.returncode != 0:
            err_lines = [ln.strip() for ln in (proc.stderr or proc.stdout or "").splitlines() if ln.strip()]
            detail = " ".join(err_lines[-4:]) if err_lines else f"退出码 {proc.returncode}"
            raise _err("shadow_pull_failed", f"更新数据失败：{redact(detail)[:360]}", 409)

        try:
            pull_meta = json.loads((proc.stdout or "").strip())
        except Exception as exc:
            raise _err("shadow_pull_invalid_output", f"行情拉取返回格式异常：{redact((proc.stdout or '')[:160])}", 502) from exc

        refreshed = self.shadow_refresh(quest_id, track_id)
        # Keep sibling active shadow tracks on this quest synchronized and explicitly report every outcome
        sibling_refreshes: list[dict[str, Any]] = []
        for other in self.shadow_tracks(quest_id):
            oid = other.get("track_id")
            if oid and oid != track_id and other.get("status") == "active":
                try:
                    self.shadow_refresh(quest_id, oid)
                    sibling_refreshes.append({"track_id": oid, "label": other.get("label") or oid, "ok": True, "error": ""})
                except Exception as exc:
                    sibling_refreshes.append({"track_id": oid, "label": other.get("label") or oid, "ok": False, "error": redact(str(exc))[:200]})
        return {"pull": pull_meta, "track": refreshed, "sibling_refreshes": sibling_refreshes}

    def toggle_select_candidate(self, quest_id: str, candidate_id: str, *, selected: bool) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到候选：{candidate_id}", 404)
            cand = json.loads(row[0])
            cand["selected_for_delivery"] = bool(selected)
            cand["updated_at"] = _now()
            conn.execute(
                "UPDATE studio_candidates SET data_json=? WHERE candidate_id=?",
                (json.dumps(cand, ensure_ascii=False), candidate_id),
            )
            conn.commit()
        return cand

    # ── Bounded Automated Multi-Round Diverge -> Falsify -> Feedback ─

    def _save_run(self, run: dict[str, Any]) -> None:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            conn.execute(
                """INSERT INTO studio_runs(run_id, quest_id, kind, status, created_at, data_json)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(run_id) DO UPDATE SET status=excluded.status, data_json=excluded.data_json""",
                (run["run_id"], run["quest_id"], run["kind"], run["status"], run["created_at"], json.dumps(run, ensure_ascii=False)),
            )
            conn.commit()

    def start_auto_loop(
        self,
        quest_id: str,
        *,
        diverger_route_ids: list[str],
        reviewer_route_id: str | None = None,
        max_rounds: int | None = None,
        focus_note: str = "",
        synchronous: bool = False,
        deterministic: bool = False,
        seed: int | None = None,
        prefix_affinity: bool = True,
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            active = conn.execute(
                "SELECT run_id FROM studio_runs WHERE quest_id=? AND status IN ('queued','running')", (quest_id,)
            ).fetchone()
            if active:
                raise _err("studio_run_active", f"该课题已有运行中的自动实验（{active[0]}），请等待或先停止。", 409)

        valid_routes = []
        for rid in diverger_route_ids:
            info = self._find_route(rid)
            if info["dispatch_mode"] == "manual_handoff":
                raise _err("manual_route_in_auto_loop", f"{info['display_model']} 为人工接手路线；请先导入其外部发散种子，再选择自动路线执行多轮循环。", 422)
            valid_routes.append(rid)
        if not valid_routes:
            raise _err("missing_diverger_routes", "请至少选择一条自动派发路线用于多轮实验。", 422)
        if reviewer_route_id:
            rev_info = self._find_route(reviewer_route_id)
            if rev_info["dispatch_mode"] == "manual_handoff":
                raise _err("manual_reviewer_in_auto_loop", "自动红队审查需要选择自动路线，或留空使用内置验证器。", 422)

        budget = dict(quest.get("budget") or {})
        rounds_limit = max(1, min(int(budget.get("max_rounds", 3)), int(max_rounds or budget.get("max_rounds", 3))))
        run_id = _id("srun")
        run = {
            "run_id": run_id,
            "quest_id": quest_id,
            "kind": "auto_loop",
            "status": "queued",
            "progress": "准备启动多轮发散-证伪循环",
            "diverger_route_ids": valid_routes,
            "reviewer_route_id": reviewer_route_id,
            "max_rounds": rounds_limit,
            "focus_note": focus_note.strip()[:2000],
            "deterministic": bool(deterministic),
            "seed": (seed if seed is not None else 42) if deterministic else None,
            "prefix_affinity": bool(prefix_affinity),
            "current_round": 0,
            "model_calls": 0,
            "candidates_evaluated": 0,
            "round_logs": [],
            "receipts": [],
            "shortlist_ids": [],
            "stop_reason": "",
            "error": "",
            "created_at": _now(),
            "finished_at": None,
        }
        self._save_run(run)
        cancel_event = threading.Event()
        with _ACTIVE_RUN_LOCK:
            _ACTIVE_RUN_CANCEL[run_id] = cancel_event

        if synchronous:
            self._execute_auto_loop(run_id, cancel_event)
            return self.get_run(run_id)

        _EXECUTOR.submit(self._execute_auto_loop, run_id, cancel_event)
        return run

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        with _ACTIVE_RUN_LOCK:
            ev = _ACTIVE_RUN_CANCEL.get(run_id)
            if ev:
                ev.set()
        run = self.get_run(run_id)
        if run["status"] in {"queued", "running"}:
            run["progress"] = "正在停止本轮实验…"
            self._save_run(run)
        return run

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            row = conn.execute("SELECT data_json FROM studio_runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise _err("run_not_found", f"未找到实验运行记录：{run_id}", 404)
            return json.loads(row[0])

    def _execute_auto_loop(self, run_id: str, cancel_event: threading.Event) -> None:
        started = time.monotonic()
        run = self.get_run(run_id)
        quest_id = run["quest_id"]
        try:
            run["status"] = "running"
            run["progress"] = "检查待验证的外部/种子提案"
            self._save_run(run)

            detail = self.get_quest_detail(quest_id)
            quest = detail["quest"]
            budget = quest.get("budget") or {}
            max_candidates = int(budget.get("max_candidates", 9))
            max_calls = int(budget.get("max_model_calls", 6))
            wall_limit = int(budget.get("wall_seconds", 360))

            # Step 0: verify any pending unverified seeds (e.g., imported from Antigravity Gemini 4 Neon)
            pending_seeds = [c for c in detail["candidates"] if c.get("verdict") == "PENDING"]
            if pending_seeds:
                verified_seed_names = []
                for seed in pending_seeds:
                    if cancel_event.is_set():
                        break
                    updated = self.verify_candidate(quest_id, seed["candidate_id"])
                    run["candidates_evaluated"] += 1
                    verified_seed_names.append(f"{updated['name']}({updated['verdict']})")
                run["round_logs"].append(
                    {"round": 0, "stage": "seed_verification", "summary": f"已先证伪验证 {len(verified_seed_names)} 个导入种子：{'、'.join(verified_seed_names)}"}
                )
                self._save_run(run)

            # Rounds 1..max_rounds: prefix-affinity grouped routes -> parse -> optional red-team -> verify -> feedback
            diverger_routes = run["diverger_route_ids"]
            max_rounds_int = int(run["max_rounds"])
            if run.get("prefix_affinity", True):
                route_schedule = _build_prefix_affinity_schedule(diverger_routes, max_rounds_int)
            else:
                route_schedule = [diverger_routes[i % len(diverger_routes)] for i in range(max_rounds_int)]
            run_det = bool(run.get("deterministic", False))
            run_seed = run.get("seed")
            for round_idx in range(1, max_rounds_int + 1):
                if cancel_event.is_set():
                    run["stop_reason"] = "用户手动停止"
                    break
                elapsed = time.monotonic() - started
                if elapsed >= wall_limit:
                    run["stop_reason"] = f"达到时间预算上限（{wall_limit}s）"
                    break
                detail = self.get_quest_detail(quest_id)
                if len(detail["candidates"]) >= max_candidates:
                    run["stop_reason"] = f"达到候选总数上限（{max_candidates}）"
                    break
                if run["model_calls"] >= max_calls:
                    run["stop_reason"] = f"达到模型调用上限（{max_calls}）"
                    break

                route_id = route_schedule[round_idx - 1]
                run["current_round"] = round_idx
                run["progress"] = f"第 {round_idx}/{run['max_rounds']} 轮：由 {route_id} 发散并提出可证伪候选"
                self._save_run(run)

                built = self.build_guidance_messages(
                    quest,
                    role="diverge" if round_idx == 1 and not detail["candidates"] else "refine",
                    focus_note=run.get("focus_note", ""),
                    candidates=detail["candidates"],
                    memories=detail["memories"],
                    round_index=round_idx,
                )
                remaining_s = max(15, min(120, int(wall_limit - (time.monotonic() - started))))
                receipt = self._invoke_route(
                    route_id,
                    built["prompt"],
                    quest_id=quest_id,
                    role="planner",
                    timeout_seconds=remaining_s,
                    cancel_event=cancel_event,
                    messages=built["messages"],
                    prefix_meta=built,
                    deterministic=run_det,
                    seed=run_seed,
                    prewarm_quest=quest,
                )
                run["model_calls"] += 1
                run["receipts"].append({k: v for k, v in receipt.items() if k != "text"})

                parsed = _extract_json_object(receipt["text"])
                items = parsed.get("hypotheses")
                if items is None and any(k in parsed for k in ("name", "hypothesis", "spec")):
                    items = [parsed]
                items = items if isinstance(items, list) else []
                notes = str(parsed.get("research_notes") or "").strip()

                if not items:
                    if notes:
                        self.create_memory(
                            kind="finding",
                            domain=quest["domain"],
                            quest_id=quest_id,
                            title=f"第 {round_idx} 轮模型收敛结论（{receipt['route_label']}）",
                            conclusion="converged_no_more_candidates",
                            summary=notes,
                            scope=quest["title"],
                        )
                    run["round_logs"].append(
                        {"round": round_idx, "route": receipt["route_label"], "summary": "模型未提出新候选，本轮自然收敛。"}
                    )
                    run["stop_reason"] = "模型判断已无更优新方向（主动收敛）"
                    break

                round_results = []
                novel_count = 0
                prior_parent_ids = [c["candidate_id"] for c in (detail.get("shortlist") or detail.get("candidates") or [])[:3]]
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if len(self.get_quest_detail(quest_id)["candidates"]) >= max_candidates:
                        break
                    item_with_lin = dict(item)
                    if not isinstance(item_with_lin.get("lineage"), dict):
                        item_with_lin["lineage"] = {
                            "parent_ids": prior_parent_ids,
                            "stage": 2 if (round_idx >= 2 or prior_parent_ids) else 1,
                            "edge_kind": "refine" if prior_parent_ids else "diverge",
                            "branch_reason": f"自动迭代第 {round_idx} 轮（基于前代优选候选演化）" if prior_parent_ids else f"自动迭代第 {round_idx} 轮发散",
                            "source": "recorded",
                        }
                    provenance = {
                        "source_kind": "auto_loop",
                        "run_id": run_id,
                        "round_index": round_idx,
                        "route_id": receipt["route_id"],
                        "route_label": receipt["route_label"],
                        "requested_model": receipt["requested_model"],
                        "actual_model": receipt["actual_model"],
                        "actual_model_display": receipt["actual_model_display"],
                        "receipt_id": receipt["receipt_id"],
                        "elapsed_seconds": receipt["elapsed_seconds"],
                    }
                    saved = self._save_candidate(
                        quest, item_with_lin, provenance=provenance, auto_verify=True, round_index=round_idx
                    )
                    if saved.get("_duplicate"):
                        continue
                    novel_count += 1
                    run["candidates_evaluated"] += 1
                    round_results.append(f"{saved['name']} → {saved['verdict']} ({saved['score']})")

                # Optional red-team reviewer check on top candidate of the round
                reviewer_note = ""
                if run.get("reviewer_route_id") and novel_count > 0 and run["model_calls"] < max_calls and not cancel_event.is_set():
                    refreshed = self.get_quest_detail(quest_id)
                    top_round = [c for c in refreshed["candidates"] if c.get("round_index") == round_idx][:1]
                    if top_round:
                        run["progress"] = f"第 {round_idx} 轮：红队模型 {run['reviewer_route_id']} 独立挑刺审查"
                        self._save_run(run)
                        rev_prompt = (
                            f"你是独立红队审查官。请审阅以下候选的机制描述与实际 spec 是否存在矛盾、过拟合或隐含作弊风险，"
                            f"输出简明中文审查意见（不超过 200 字）。\n\n"
                            f"硬约束：{json.dumps(quest['hard_constraints'], ensure_ascii=False)}\n"
                            f"候选：{json.dumps(top_round[0], ensure_ascii=False)[:6000]}"
                        )
                        try:
                            rev_receipt = self._invoke_route(
                                run["reviewer_route_id"], rev_prompt, quest_id=quest_id, role="reviewer", timeout_seconds=60, cancel_event=cancel_event
                            )
                            run["model_calls"] += 1
                            run["receipts"].append({k: v for k, v in rev_receipt.items() if k != "text"})
                            reviewer_note = rev_receipt["text"][:400]
                        except Exception as exc:
                            reviewer_note = f"红队审查跳过：{exc}"

                run["round_logs"].append(
                    {
                        "round": round_idx,
                        "route": receipt["route_label"],
                        "requested_model": receipt["requested_model"],
                        "actual_model": receipt["actual_model_display"],
                        "summary": "；".join(round_results) if round_results else "均为重复提案",
                        "reviewer_note": reviewer_note,
                    }
                )
                self._save_run(run)
                if novel_count == 0:
                    run["stop_reason"] = "本轮未产生不重复的新候选，自动收敛"
                    break

            final_detail = self.get_quest_detail(quest_id)
            run["shortlist_ids"] = [c["candidate_id"] for c in final_detail["shortlist"][:5]]
            run["status"] = "cancelled" if cancel_event.is_set() else "completed"
            run["stop_reason"] = run["stop_reason"] or f"已完成全部 {run['current_round']} 轮发散与证伪"
            run["progress"] = f"已结束（{run['stop_reason']}）· 精选 {len(run['shortlist_ids'])} 项"
            run["finished_at"] = _now()
            self._save_run(run)
        except Exception as exc:
            run["status"] = "failed"
            run["error"] = redact(str(exc))
            run["progress"] = "自动实验异常中断（已保留已完成候选与记忆）"
            run["finished_at"] = _now()
            self._save_run(run)
        finally:
            with _ACTIVE_RUN_LOCK:
                _ACTIVE_RUN_CANCEL.pop(run_id, None)

    # ── New Learning Mode: Adversarial Examiner & Knowledge Cards ────

    def generate_learning_exam(
        self,
        quest_id: str,
        *,
        examiner_route_id: str = "codex-astra-discussion",
        focus_note: str = "",
    ) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        route = self._find_route(examiner_route_id)
        if route["dispatch_mode"] == "manual_handoff":
            return {
                "mode": "manual_packet",
                "packet": self.export_guidance_packet(
                    quest_id, role="examiner", target_route_id=examiner_route_id, focus_note=focus_note
                ),
            }

        built = self.build_guidance_messages(
            quest,
            role="examiner",
            focus_note=focus_note,
            candidates=detail["candidates"],
            memories=detail["memories"],
        )
        receipt = self._invoke_route(
            examiner_route_id,
            built["prompt"],
            quest_id=quest_id,
            role="reviewer",
            timeout_seconds=90,
            messages=built["messages"],
            prefix_meta=built,
        )
        parsed = _extract_json_object(receipt["text"])
        questions = parsed.get("questions") if isinstance(parsed.get("questions"), list) else []
        if not questions:
            questions = [
                {"id": "q1", "kind": "boundary_counterexample", "prompt": receipt["text"][:800], "rubric": "说明核心机制与失效边界"}
            ]
        exam_id = _id("sexm")
        now = _now()
        exam = {
            "exam_id": exam_id,
            "quest_id": quest_id,
            "title": str(parsed.get("exam_title") or f"反诘验收：{quest['title'][:40]}"),
            "status": "awaiting_answer",
            "examiner_route_id": receipt["route_id"],
            "examiner_label": receipt["route_label"],
            "requested_model": receipt["requested_model"],
            "actual_model_display": receipt["actual_model_display"],
            "questions": questions[:5],
            "user_answer": "",
            "grading": None,
            "created_at": now,
            "updated_at": now,
        }
        with self.store._connection() as conn:
            _ensure_schema(conn)
            conn.execute(
                "INSERT INTO studio_learning_exams(exam_id, quest_id, status, created_at, data_json) VALUES(?,?,?,?,?)",
                (exam_id, quest_id, exam["status"], now, json.dumps(exam, ensure_ascii=False)),
            )
            conn.commit()
        return {"mode": "automatic", "exam": exam}

    def submit_learning_answer(
        self,
        quest_id: str,
        exam_id: str,
        *,
        user_answer: str,
        examiner_route_id: str | None = None,
    ) -> dict[str, Any]:
        answer = normalize_text(user_answer, "user_answer", max_length=12000)
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_learning_exams WHERE quest_id=? AND exam_id=?", (quest_id, exam_id)
            ).fetchone()
            if not row:
                raise _err("exam_not_found", f"未找到反诘考题：{exam_id}", 404)
            exam = json.loads(row[0])

        route_id = examiner_route_id or exam.get("examiner_route_id") or "codex-astra-discussion"
        route = self._find_route(route_id)
        if route["dispatch_mode"] == "manual_handoff":
            # Save answer and return prompt for external examiner
            exam["user_answer"] = answer
            exam["updated_at"] = _now()
            with self.store._connection() as conn:
                conn.execute(
                    "UPDATE studio_learning_exams SET data_json=? WHERE exam_id=?",
                    (json.dumps(exam, ensure_ascii=False), exam_id),
                )
                conn.commit()
            return {"mode": "manual_grading_needed", "exam": exam}

        grade_prompt = (
            "你是严格的反诘考官。请对照课题验收标准和考题评分要点，核验作答是否真正掌握机制、失效边界和跨界迁移，"
            "严禁客套放水。只输出一个 ```json 代码块：\n"
            '{"passed": true/false, "score": 0-100, "verdict": "通过|需补强", "strengths": ["..."], '
            '"blind_spots": ["..."], "suggested_knowledge_card": {"title": "...", "source_domain": "...", '
            '"target_domain": "...", "isomorphic_mapping": "...", "failure_boundary": "...", "summary": "..."}}\n\n'
            f"课题：{quest['title']}\n验收标准：{json.dumps(quest['acceptance_criteria'], ensure_ascii=False)}\n"
            f"考题：{json.dumps(exam['questions'], ensure_ascii=False)}\n"
            f"学习者作答：\n{answer}"
        )
        receipt = self._invoke_route(route_id, grade_prompt, quest_id=quest_id, role="reviewer", timeout_seconds=90)
        try:
            grading = _extract_json_object(receipt["text"])
        except CollaborationError:
            grading = {
                "passed": False,
                "score": 60,
                "verdict": "需补强",
                "strengths": [],
                "blind_spots": [receipt["text"][:400]],
            }
        grading["examiner_label"] = receipt["route_label"]
        grading["actual_model_display"] = receipt["actual_model_display"]
        exam["user_answer"] = answer
        exam["grading"] = grading
        exam["status"] = "passed" if grading.get("passed") else "rework"
        exam["updated_at"] = _now()
        with self.store._connection() as conn:
            conn.execute(
                "UPDATE studio_learning_exams SET status=?, data_json=? WHERE exam_id=?",
                (exam["status"], json.dumps(exam, ensure_ascii=False), exam_id),
            )
            conn.commit()
        return {"mode": "automatic", "exam": exam}

    # ── Actionable Delivery Blueprint Export ─────────────────────────

    def export_blueprint(self, quest_id: str) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        selected = [c for c in detail["candidates"] if c.get("selected_for_delivery")]
        winners = selected or detail["shortlist"][:3]
        failures = [m for m in detail["memories"] if m.get("kind") == "failure"][:10]
        cards = [m for m in detail["memories"] if m.get("kind") == "knowledge_card"][:8]

        lines = [
            f"# 可落地交付蓝图 · {quest['title']}",
            f"- 课题编号：`{quest['quest_id']}` · 领域：`{quest['domain']}` · 契约状态：`{quest['status']}`",
            f"- 契约指纹：`{quest.get('contract_sha256') or '未冻结'}` · 验证器：`{quest['verifier_id']}`",
            f"- 导出时间：`{_now()}`",
            "",
            "## 1. 目标与不可违背硬约束",
            quest["objective"],
            "",
            "### 验收标准",
            *[f"- {x}" for x in quest.get("acceptance_criteria") or []],
            "",
            "### 硬约束（红线）",
            *[f"- {x}" for x in quest.get("hard_constraints") or []],
            "",
            "## 2. 精选交付候选",
        ]
        if not winners:
            lines.append("- 暂无通过或入选的候选；请先完成一轮多模型发散与验证。")
        for idx, c in enumerate(winners, 1):
            ev = c.get("evaluation") or {}
            prov = c.get("provenance") or {}
            lines.extend(
                [
                    f"### 候选 {idx}：{c['name']} (`{c['verdict']}` · 评分 {c['score']})",
                    f"- 来源：{prov.get('route_label', '未知')}（请求 `{prov.get('requested_model')}` / 实际 `{prov.get('actual_model_display', '未确认')}`）",
                    f"- 跨界视角：{c.get('cross_domain_lens') or '—'}",
                    f"- 机制：{c.get('mechanism') or '—'}",
                    f"- 证伪摘要：{ev.get('summary') or '未运行验证'}",
                    f"- 失效条件：{c.get('failure_conditions') or '—'}",
                    "```json",
                    json.dumps(c.get("spec") or {}, ensure_ascii=False, indent=2),
                    "```",
                    "",
                ]
            )
        if cards:
            lines.append("## 3. 沉淀的跨界知识卡")
            for k in cards:
                lines.append(
                    f"- **{k['title']}**（{k.get('source_domain')} → {k.get('target_domain')}）：{k.get('isomorphic_mapping') or k.get('summary')}"
                )
            lines.append("")
        if failures:
            lines.append("## 4. 已证伪避坑清单（下游工程切勿重踩）")
            for f in failures:
                lines.append(f"- **{f['title']}**（`{f.get('conclusion')}`）：{str(f.get('summary', ''))[:160]}")

        markdown = "\n".join(lines).strip() + "\n"
        return {
            "quest_id": quest_id,
            "filename": f"PHOENIX_BLUEPRINT_{quest_id}.md",
            "markdown": markdown,
            "winners_count": len(winners),
            "exported_at": _now(),
        }

    # ── DeepSeek / DeepInfer Engine Telemetry & Live Prefix-Cache Probe ──

    def get_deepseek_telemetry(self, *, quest_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        """Return aggregated prefix-cache hit rate, TTFT, cost savings, determinism & WFO engine stats."""
        rows: list[dict[str, Any]] = []
        with self.store._connection() as conn:
            _ensure_schema(conn)
            cur = conn.execute(
                """SELECT call_id, quest_id, route_id, requested_model, actual_model,
                          prefix_hash, prefix_chars, suffix_chars,
                          prompt_tokens, cached_tokens, completion_tokens, cache_hit_rate,
                          cost_usd, savings_usd, ttft_ms, elapsed_ms,
                          deterministic, seed, system_fingerprint, created_at
                   FROM studio_model_telemetry
                   ORDER BY created_at DESC
                   LIMIT ?""",
                (max(1, min(100, int(limit))),),
            )
            for r in cur.fetchall():
                rows.append(
                    {
                        "call_id": r[0],
                        "quest_id": r[1],
                        "route_id": r[2],
                        "requested_model": r[3],
                        "actual_model": r[4],
                        "prefix_hash": r[5],
                        "prefix_chars": int(r[6] or 0),
                        "suffix_chars": int(r[7] or 0),
                        "prompt_tokens": int(r[8] or 0),
                        "cached_tokens": int(r[9] or 0),
                        "completion_tokens": int(r[10] or 0),
                        "cache_hit_rate": round(float(r[11] or 0.0), 4),
                        "cost_usd": round(float(r[12] or 0.0), 6),
                        "savings_usd": round(float(r[13] or 0.0), 6),
                        "ttft_ms": r[14],
                        "elapsed_ms": r[15],
                        "deterministic": bool(r[16]),
                        "seed": r[17],
                        "system_fingerprint": r[18],
                        "created_at": r[19],
                    }
                )
            agg = conn.execute(
                """SELECT COUNT(*),
                          COALESCE(SUM(prompt_tokens), 0),
                          COALESCE(SUM(cached_tokens), 0),
                          COALESCE(SUM(completion_tokens), 0),
                          COALESCE(SUM(cost_usd), 0.0),
                          COALESCE(SUM(savings_usd), 0.0),
                          COALESCE(SUM(deterministic), 0),
                          COALESCE(SUM(prefix_chars), 0),
                          COALESCE(SUM(suffix_chars), 0)
                   FROM studio_model_telemetry"""
            ).fetchone()
            ttft_rows = [
                int(x[0])
                for x in conn.execute(
                    "SELECT ttft_ms FROM studio_model_telemetry WHERE ttft_ms IS NOT NULL ORDER BY ttft_ms ASC"
                ).fetchall()
            ]
        total_calls = int(agg[0] or 0)
        tot_prompt = int(agg[1] or 0)
        tot_cached = int(agg[2] or 0)
        tot_completion = int(agg[3] or 0)
        tot_cost = round(float(agg[4] or 0.0), 6)
        tot_savings = round(float(agg[5] or 0.0), 6)
        det_calls = int(agg[6] or 0)
        tot_prefix_chars = int(agg[7] or 0)
        tot_suffix_chars = int(agg[8] or 0)

        avg_ttft = round(sum(ttft_rows) / len(ttft_rows), 1) if ttft_rows else None
        p50_ttft = ttft_rows[len(ttft_rows) // 2] if ttft_rows else None

        # Check all DeepSeek V4.1 Flash routes (Direct API api_chat + Harness CLI dsh_headless)
        from runners.profiles import load_profiles

        profile_map = {str(p.get("profile_id") or ""): p for p in load_profiles(self.source_root)}
        catalog = self.routes()
        all_routes = [*catalog.get("primary_routes", []), *catalog.get("alternate_routes", [])]
        deepseek_routes: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for r in all_routes:
            rid = str(r.get("route_id") or "")
            if not rid or rid in seen_ids:
                continue
            if "deepseek" not in rid.lower() and "deepseek" not in str(r.get("requested_model", "")).lower():
                continue
            # Keep task-specific EX02/EX03 bounded variants out of the general probe switcher
            if rid.endswith(("-ex02", "-ex03")):
                continue
            seen_ids.add(rid)
            prof = profile_map.get(rid) or {}
            runner_kind = str(prof.get("runner") or "")
            available = bool(r.get("enabled") and r.get("dispatch_mode") != "manual_handoff")
            if not available and runner_kind not in {"api_chat", "dsh_headless"}:
                continue
            deepseek_routes.append(
                {
                    "route_id": rid,
                    "label": r.get("label") or f"{r.get('display_model') or 'DeepSeek V4.1 Flash'} · {r.get('client_name') or runner_kind}",
                    "client_name": r.get("client_name") or ("Direct API" if runner_kind == "api_chat" else "DeepSeek Harness"),
                    "runner": runner_kind,
                    "display_model": r.get("display_model") or "DeepSeek V4.1 Flash",
                    "requested_model": r.get("requested_model") or "deepseek-flash",
                    "available": available,
                    "supports_direct_prefix_split": runner_kind == "api_chat",
                    "supports_determinism": runner_kind == "api_chat",
                    "capability_status": r.get("capability_status") or "unavailable",
                    "blocked_reasons": r.get("blocked_reasons", []),
                }
            )
        # Prefer enabled Direct API (full SSE TTFT + prefix split + determinism) first, then enabled DSH CLI
        deepseek_routes.sort(
            key=lambda item: (
                0 if item["available"] else 1,
                0 if item["runner"] == "api_chat" else (1 if item["runner"] == "dsh_headless" else 2),
                item["route_id"],
            )
        )
        ds_route = deepseek_routes[0] if deepseek_routes else None

        # Current quest prefix-split preview (helps verify byte-identical prefix share before calling)
        quest_prefix_preview = None
        if quest_id:
            try:
                detail = self.get_quest_detail(quest_id)
                built = self.build_guidance_messages(
                    detail["quest"],
                    role="refine",
                    candidates=detail["candidates"],
                    memories=detail["memories"],
                    round_index=1,
                )
                quest_prefix_preview = {
                    "quest_id": quest_id,
                    "prefix_hash": built["prefix_hash"],
                    "prefix_chars": built["prefix_chars"],
                    "suffix_chars": built["suffix_chars"],
                    "prefix_ratio": built["prefix_ratio"],
                    "suffix_breakdown": built.get("suffix_breakdown"),
                }
            except Exception:
                quest_prefix_preview = None

        wfo_stats: dict[str, Any] = {}
        try:
            from .walk_forward_verifier import get_wfo_engine_stats

            wfo_stats = get_wfo_engine_stats()
        except Exception:
            wfo_stats = {}

        return {
            "schema": "phoenix-deepinfer-telemetry/v1",
            "summary": {
                "total_calls": total_calls,
                "total_prompt_tokens": tot_prompt,
                "total_cached_tokens": tot_cached,
                "total_completion_tokens": tot_completion,
                "overall_cache_hit_rate": round(tot_cached / tot_prompt, 4) if tot_prompt > 0 else 0.0,
                "total_cost_usd": tot_cost,
                "total_savings_usd": tot_savings,
                "avg_ttft_ms": avg_ttft,
                "p50_ttft_ms": p50_ttft,
                "deterministic_calls": det_calls,
                "avg_prefix_share": round(tot_prefix_chars / max(1, tot_prefix_chars + tot_suffix_chars), 4)
                if (tot_prefix_chars + tot_suffix_chars) > 0
                else 0.0,
            },
            "deepseek_route": ds_route
            or {
                "route_id": "dsh-deepseek-flash",
                "label": "DeepSeek V4.1 Flash",
                "client_name": "DeepSeek Harness",
                "runner": "dsh_headless",
                "display_model": "DeepSeek V4.1 Flash",
                "requested_model": "deepseek-flash",
                "available": False,
                "supports_direct_prefix_split": False,
                "supports_determinism": False,
                "capability_status": "unavailable",
                "blocked_reasons": ["未检测到 DeepSeek 讨论配置"],
            },
            "deepseek_routes": deepseek_routes,
            "pillars": [
                {"id": "prefix_split", "name": "前缀缓存分家（System 冻结 + User 置尾）", "active": True},
                {"id": "block_eviction", "name": "P2 历史整页翻篇裁剪（4 条对齐）", "active": True},
                {"id": "affinity_prewarm", "name": "前缀亲和排班 + WFO 只读异步预热", "active": True, "prewarm_runs": _PREWARM_STATE.get("runs", 0)},
                {"id": "deterministic", "name": "批次不变复现开关（temp=0 + seed + 指纹）", "active": True},
                {"id": "wfo_causal_cache", "name": "WFO 因果特征向量复用 + 双精度平手锁定", "active": True},
            ],
            "quest_prefix_preview": quest_prefix_preview,
            "wfo_engine": {**wfo_stats, "prewarm": dict(_PREWARM_STATE)},
            "recent_calls": rows,
        }

    def probe_deepseek_prefix_cache(
        self,
        *,
        route_id: str = "dsh-deepseek-flash",
        deterministic: bool = True,
        seed: int = 42,
        quest_id: str | None = None,
    ) -> dict[str, Any]:
        """Explicit user-triggered 2-turn live probe measuring real KV prefix-cache hit, TTFT & determinism."""
        # Build a realistic >= 1,600-token immutable Phoenix WFO rulebook prefix so prefix caching activates cleanly
        ind_lines = "\n".join(f"- {k}: {v}" for k, v in DEFAULT_INDICATOR_PERIODS.items())
        rule_lines = "\n".join(f"- {r}" for r in STRATEGY_MONTHLY_WFO_PROTOCOL)
        stable_system = (
            "# Phoenix Research Studio · DeepInfer 前缀缓存与确定性复现探针基座\n"
            "以下为 Phoenix 量化研发与跨界学习的固定规范文档（跨轮次字节级不变，用于验证服务端 KV Prefix Cache 命中率）：\n\n"
            "## 1. Walk-Forward 滚动回测与防泄露协议\n"
            f"{rule_lines}\n\n"
            "## 2. 中频默认指标周期表\n"
            f"{ind_lines}\n\n"
            "## 3. 6+1 关毕业准出与三通道 G7 裁决说明\n"
            "- G1 防泄露与定义一致：100% 通过 T-1/T+1 中点截断检验，严禁前视。\n"
            "- G2 素颜三窗盈利与风控：12/18/24 月三窗至少 2/3 窗口 1.5x 净利 > 0，校正夏普达标，回撤 <= 18%。\n"
            "- G3 成本抗压与参数高原：1.0x -> 1.5x -> 2.0x 单调平滑，邻域 >= 70% 正收益。\n"
            "- G4 广域扩池泛化：60–120 股三分均衡开发池。\n"
            "- G5 正交性与试验预算：日收益相关系数 r <= 0.60。\n"
            "- G6 低自由度与交接三件套：弹性参数 3–6 轴，齐备 handoff.json + Golden Parity + Hard Invariants。\n"
            "- G7 超越在役基线：通道 A 全面胜出 / 通道 B 痛点期保护 / 通道 C 70-30 正交增厚。\n\n"
            "## 4. 参考对照条款（固定长上下文缓存测试段）\n"
            + "\n".join(
                f"- 条款 P-{i:02d}：在严格 T-1 因果窗口内，所有截面均值、标准差、分位数与选股排名必须采用 float64 双精度并附带固定代码平手键，严禁跨期引入任何未来开盘或收盘信息；同时 1.0x/1.5x/2.0x 成本阶梯与 A 股涨跌停/停牌/整手规则保持全开。"
                for i in range(1, 25)
            )
            + "\n\n请极简回答用户问题（不超过 25 字），不要复述规范。"
        )
        prefix_hash = hashlib.sha256(stable_system.encode("utf-8")).hexdigest()[:16]
        probe_quest_id = quest_id or "probe_deepinfer_cache"
        turns = [
            ("round_1_cold", "请只回答：中频理论论证里，ATR 默认周期和长均线默认替代 120 日的周期分别是多少天？"),
            ("round_2_warm", "请只回答：G7 三通道中，通道 C 的正交合成权重比例是多少？"),
        ]
        results = []
        for tag, question in turns:
            msgs = [
                {"role": "system", "content": stable_system},
                {"role": "user", "content": question},
            ]
            pmeta = {
                "prefix_hash": prefix_hash,
                "prefix_chars": len(stable_system),
                "suffix_chars": len(question),
            }
            rec = self._invoke_route(
                route_id,
                stable_system + "\n\n" + question,
                quest_id=probe_quest_id,
                role="planner",
                timeout_seconds=60,
                messages=msgs,
                prefix_meta=pmeta,
                deterministic=deterministic,
                seed=seed,
            )
            results.append(
                {
                    "turn": tag,
                    "receipt_id": rec.get("receipt_id"),
                    "actual_model": rec.get("actual_model") or rec.get("requested_model"),
                    "prompt_tokens": (rec.get("usage") or {}).get("prompt_tokens") or (rec.get("usage") or {}).get("input_tokens") or 0,
                    "cached_tokens": rec.get("cached_tokens", 0),
                    "cache_hit_rate": rec.get("cache_hit_rate", 0.0),
                    "ttft_ms": rec.get("ttft_ms"),
                    "elapsed_ms": rec.get("elapsed_ms"),
                    "cost_usd": rec.get("cost_usd", 0.0),
                    "savings_usd": rec.get("savings_usd", 0.0),
                    "system_fingerprint": rec.get("system_fingerprint"),
                    "reply_excerpt": str(rec.get("text") or "")[:120],
                }
            )
        runner_kind = ""
        try:
            runner_kind = str(self._find_profile(route_id).get("runner") or "")
        except Exception:
            runner_kind = ""
        r1, r2 = results[0], results[1]
        hit_confirmed = (r2["cached_tokens"] > 0) or (r2["cache_hit_rate"] >= 0.25)
        ttft_speedup = (
            round(r1["ttft_ms"] / r2["ttft_ms"], 2)
            if (r1.get("ttft_ms") and r2.get("ttft_ms") and r2["ttft_ms"] > 0)
            else None
        )
        verdict = "PREFIX_CACHE_CONFIRMED" if hit_confirmed else "CACHE_NOT_REPORTED"
        if hit_confirmed:
            summary = (
                f"[{route_id}] 第 2 轮命中前缀缓存 {r2['cached_tokens']}/{r2['prompt_tokens']} tokens（{r2['cache_hit_rate'] * 100:.1f}%），"
                + (f"TTFT {r1['ttft_ms']}ms → {r2['ttft_ms']}ms（{ttft_speedup}x）；" if ttft_speedup else "")
                + "服务端真实支持 KV 前缀缓存！"
            )
        elif runner_kind == "dsh_headless":
            summary = (
                f"[{route_id}] 通过 Harness CLI 两轮均正常返回（{r2['prompt_tokens']} tokens"
                + (f"，TTFT {r1['ttft_ms']}ms → {r2['ttft_ms']}ms" if r1.get("ttft_ms") and r2.get("ttft_ms") else "")
                + "），但 CLI 事件流未透传缓存命中字段；可切换「Direct API」路线直接验证官方接口前缀缓存。"
            )
        else:
            summary = (
                f"[{route_id}] 两轮均正常返回（{r2['prompt_tokens']} tokens"
                + (f"，TTFT {r1['ttft_ms']}ms → {r2['ttft_ms']}ms" if r1.get("ttft_ms") and r2.get("ttft_ms") else "")
                + "），但接口 usage 未报告缓存命中字段（当前代理或套餐可能未透传 prompt_cache_hit_tokens）。"
            )
        return {
            "schema": "phoenix-deepinfer-probe/v1",
            "route_id": route_id,
            "runner": runner_kind,
            "prefix_hash": prefix_hash,
            "prefix_chars": len(stable_system),
            "deterministic": deterministic,
            "seed": seed if deterministic else None,
            "verdict": verdict,
            "cache_confirmed": hit_confirmed,
            "ttft_speedup": ttft_speedup,
            "summary": summary,
            "rounds": results,
            "probed_at": _now(),
        }

    # ── Bidirectional Research Exchange (`phoenix-research-exchange/v1`) ───

    def list_research_exchange(self, quest_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            self._read_quest(conn, quest_id)
            checkpoints = list_exchange_checkpoints(conn, quest_id, limit=80)
            daily_relay = compute_daily_relay_summary(conn, quest_id, checkpoints=checkpoints)
        return {
            "schema": "phoenix-research-exchange/v1",
            "quest_id": quest_id,
            "verdict_labels": dict(EXCHANGE_VERDICT_LABELS),
            "checkpoints": checkpoints,
            "daily_relay": daily_relay,
        }

    def export_research_exchange(
        self,
        quest_id: str,
        *,
        candidate_id: str | None = None,
        target_platform: str = "alibaba_bermuda_shared",
        include_pitfalls: bool = True,
        include_consensus: bool = True,
        custom_question: str = "",
        stop_directives: str = "",
        day_number: int | None = None,
        persist: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        candidates = detail["candidates"]
        memories = detail["memories"]
        factory = detail.get("factory")
        with self.store._connection() as conn:
            _ensure_schema(conn)
            result = build_exchange_export_packet(
                conn,
                quest=quest,
                candidates=candidates,
                memories=memories,
                factory_overview=factory,
                candidate_id=candidate_id,
                target_platform=target_platform,
                include_pitfalls=include_pitfalls,
                include_consensus=include_consensus,
                custom_question=custom_question,
                stop_directives=stop_directives,
                day_number=day_number,
                persist=persist,
                actor=actor,
            )
            if persist:
                conn.commit()
        return result

    def export_research_exchange_file(
        self,
        quest_id: str,
        *,
        fmt: str = "md",
        candidate_id: str | None = None,
        target_platform: str = "alibaba_bermuda_shared",
        include_pitfalls: bool = True,
        include_consensus: bool = True,
        custom_question: str = "",
        stop_directives: str = "",
        day_number: int | None = None,
        persist: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        import base64

        packet = self.export_research_exchange(
            quest_id,
            candidate_id=candidate_id,
            target_platform=target_platform,
            include_pitfalls=include_pitfalls,
            include_consensus=include_consensus,
            custom_question=custom_question,
            stop_directives=stop_directives,
            day_number=day_number,
            persist=persist,
            actor=actor,
        )
        try:
            encoded = encode_exchange_document(packet, fmt)
        except ValueError as exc:
            raise _err("unsupported_export_format", str(exc), 422) from exc
        return {
            "format": encoded["format"],
            "filename": encoded["filename"],
            "mime_type": encoded["mime_type"],
            "size_bytes": encoded["size_bytes"],
            "sha256": encoded["sha256"],
            "content_base64": base64.b64encode(encoded["content_bytes"]).decode("ascii"),
            "day_number": packet.get("day_number", 1),
            "checkpoint": packet.get("checkpoint"),
            "markdown": packet.get("markdown"),
            "bermuda_short_prompt": packet.get("bermuda_short_prompt"),
            "equations": packet.get("equations") or [],
            "daily_diff": packet.get("daily_diff") or {},
        }

    def preview_research_exchange_import(
        self,
        quest_id: str,
        *,
        raw_text: str,
        source_platform: str = "alibaba_bermuda",
        filename: str = "",
        day_number: int = 1,
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            existing = list_exchange_checkpoints(conn, quest_id, limit=60)
        prev_eqs = [eq for cp in existing if int(cp.get("day_number") or 1) < max(1, int(day_number or 1)) for eq in (cp.get("equations") or [])]
        parsed = parse_external_derivation(
            raw_text,
            source_platform=source_platform,
            filename=filename,
            quest_contract=quest,
            prev_equations=prev_eqs,
        )
        return {"quest_id": quest_id, "day_number": max(1, int(day_number or 1)), "parsed": parsed}

    def _decode_uploaded_batch(
        self,
        files: list[dict[str, Any]],
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        import base64

        text_chunks: list[str] = []
        all_eqs: list[dict[str, Any]] = []
        all_tables: list[dict[str, Any]] = []
        all_props: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []
        decoded_files: list[dict[str, Any]] = []

        for fobj in files or []:
            fname = str(fobj.get("filename") or "upload.md").strip()[:180]
            b64 = str(fobj.get("content_base64") or "").strip()
            if not b64:
                continue
            try:
                raw_bytes = base64.b64decode(b64, validate=False)
            except Exception as exc:
                raise _err("invalid_base64_upload", f"文件 `{fname}` 解码失败：{exc}", 422) from exc
            if len(raw_bytes) > 25 * 1024 * 1024:
                raise _err("upload_too_large", f"文件 `{fname}` 超过 25MB 限制。", 413)
            dec = decode_document(raw_bytes, fname)
            text_chunks.append(dec["raw_text"])
            all_eqs.extend(dec.get("equations") or [])
            all_tables.extend(dec.get("tables") or [])
            all_props.extend(dec.get("extra_proposals") or [])
            decoded_files.append(
                {
                    "filename": dec["filename"],
                    "format": dec["format"],
                    "raw_text": dec["raw_text"],
                    "image_meta": dec.get("image_meta"),
                }
            )
            attachments.append(
                {
                    "filename": dec["filename"],
                    "format": dec["format"],
                    "size_bytes": dec["size_bytes"],
                    "file_sha256": dec["file_sha256"][:16],
                    "stats": dec.get("stats") or {},
                }
            )

        for idx, citem in enumerate(consensus_items or [], 1):
            if isinstance(citem, dict) and str(citem.get("text") or "").strip():
                tag = str(citem.get("tag") or f"#{idx}").strip()
                ctitle = str(citem.get("title") or "").strip()
                header = f"## 共识池 {tag} {ctitle}".strip()
                text_chunks.append(f"{header}\n\n{str(citem.get('text')).strip()}")

        if raw_text and raw_text.strip():
            text_chunks.append(raw_text.strip())
        merged_text = "\n\n---\n\n".join(c for c in text_chunks if c.strip())
        if not merged_text:
            raise _err(
                "empty_exchange_upload",
                "请上传至少一个受支持文档（MD/HTML/DOCX/PDF/JPG/PNG/JSON/XLSX/PPTX/PY）、录入共识条目或粘贴文本。",
                422,
            )
        return merged_text, all_eqs, all_tables, all_props, attachments, decoded_files

    def parse_consensus_files(
        self,
        quest_id: str,
        *,
        files: list[dict[str, Any]],
        day_number: int = 1,
    ) -> dict[str, Any]:
        """Decode & auto-split uploaded Bermuda Consensus Pool files (MD/HTML/DOCX/PDF/JPG/PNG) into editable consensus items."""
        import base64
        from .research_exchange import split_bermuda_consensus_cards

        with self.store._connection() as conn:
            _ensure_schema(conn)
            self._read_quest(conn, quest_id)

        eff_day = max(1, int(day_number or 1))
        split_items: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []

        for fobj in files or []:
            fname = str(fobj.get("filename") or "consensus.md").strip()[:180]
            b64 = str(fobj.get("content_base64") or "").strip()
            if not b64:
                continue
            try:
                raw_bytes = base64.b64decode(b64, validate=False)
            except Exception as exc:
                raise _err("invalid_base64_upload", f"共识文件 `{fname}` 解码失败：{exc}", 422) from exc
            if len(raw_bytes) > 25 * 1024 * 1024:
                raise _err("upload_too_large", f"共识文件 `{fname}` 超过 25MB 限制。", 413)
            dec = decode_document(raw_bytes, fname)
            att = {
                "filename": dec["filename"],
                "format": dec["format"],
                "size_bytes": dec["size_bytes"],
                "file_sha256": dec["file_sha256"][:16],
                "stats": dec.get("stats") or {},
            }
            attachments.append(att)

            cards = split_bermuda_consensus_cards(
                dec["raw_text"],
                filename=dec["filename"],
                default_round=eff_day,
                file_format=dec["format"],
            )
            for card in cards:
                card["file_sha256"] = dec["file_sha256"][:16]
                if dec.get("image_meta"):
                    card["image_meta"] = dec["image_meta"]
                split_items.append(card)

        if not attachments:
            raise _err("empty_consensus_upload", "请至少拖拽或选择一个共识文件（MD / HTML / Word / PDF / JPG / PNG）。", 422)

        return {
            "quest_id": quest_id,
            "day_number": eff_day,
            "total_files": len(attachments),
            "total_items": len(split_items),
            "attachments": attachments,
            "items": split_items,
        }

    def preview_research_exchange_upload(
        self,
        quest_id: str,
        *,
        files: list[dict[str, Any]] | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        source_platform: str = "alibaba_bermuda",
        day_number: int = 1,
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            existing = list_exchange_checkpoints(conn, quest_id, limit=60)
        eff_day = max(1, int(day_number or 1))
        prev_eqs = [eq for cp in existing if int(cp.get("day_number") or 1) < eff_day for eq in (cp.get("equations") or [])]
        merged_text, all_eqs, all_tables, all_props, attachments, decoded_files = self._decode_uploaded_batch(
            files or [],
            raw_text=raw_text,
            consensus_items=consensus_items,
        )
        primary_fname = attachments[0]["filename"] if attachments else ""
        parsed = parse_external_derivation(
            merged_text,
            source_platform=source_platform,
            filename=primary_fname,
            extra_equations=all_eqs,
            tables=all_tables,
            extra_proposals=all_props,
            consensus_items=consensus_items,
            source_files=decoded_files,
            default_round=eff_day,
            quest_contract=quest,
            prev_equations=prev_eqs,
        )
        return {
            "quest_id": quest_id,
            "day_number": eff_day,
            "attachments": attachments,
            "parsed": parsed,
        }

    def import_research_exchange_upload(
        self,
        quest_id: str,
        *,
        files: list[dict[str, Any]] | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        source_platform: str = "alibaba_bermuda",
        day_number: int = 1,
        parent_candidate_id: str = "",
        parent_checkpoint_id: str = "",
        verdict_state: str = "",
        note: str = "",
        auto_create_candidate: bool = True,
        auto_verify: bool = True,
        sync_consensus_memories: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)

        eff_day = max(1, int(day_number or 1))
        merged_text, all_eqs, all_tables, all_props, attachments, decoded_files = self._decode_uploaded_batch(
            files or [],
            raw_text=raw_text,
            consensus_items=consensus_items,
        )
        primary_fname = ", ".join(a["filename"] for a in attachments[:3])
        result = self.import_research_exchange(
            quest_id,
            raw_text=merged_text,
            source_platform=source_platform,
            filename=primary_fname,
            day_number=eff_day,
            attachments=attachments,
            extra_equations=all_eqs,
            tables=all_tables,
            extra_proposals=all_props,
            parent_candidate_id=parent_candidate_id,
            parent_checkpoint_id=parent_checkpoint_id,
            verdict_state=verdict_state,
            note=note,
            auto_create_candidate=auto_create_candidate,
            auto_verify=auto_verify,
            actor=actor,
        )
        # Materialize each split Bermuda Consensus Pool entry into Phoenix Consensus Memories AND Canvas Nodes!
        from .research_exchange import extract_bermuda_consensus_and_signals

        signals = extract_bermuda_consensus_and_signals(
            merged_text,
            consensus_items=consensus_items,
            source_files=decoded_files,
            default_round=eff_day,
        )
        consensus_nodes: list[dict[str, Any]] = []
        consensus_memories: list[dict[str, Any]] = []

        for card in signals["consensus_cards"]:
            card_name = f"{card['tag']} {card['title']}".strip()[:160]
            assump_str = "；".join(card["assumptions"][:4])
            blocker_str = "；".join(card["blockers"][:3])
            hyp = card["summary"]
            if assump_str:
                hyp = f"{hyp}\n[关键假设] {assump_str}"
            mech = f"[百慕大共识 {card['tag']}] {card['summary']}"
            if card.get("reopen_condition"):
                mech = f"[重开条件] {card['reopen_condition']}\n{mech}"

            if sync_consensus_memories:
                is_neg = card.get("verdict_hint") == "NO_EFFECT" or card.get("card_type") in {"否定性结果", "死路"}
                mem_kind = "failure" if is_neg else "finding"
                dedup_hash = hashlib.sha256(f"{quest_id}:{card['tag']}:{card['title']}".encode("utf-8")).hexdigest()[:12]
                src_rec_id = f"bermuda_cons:{quest_id[:16]}:{card['tag']}:{dedup_hash}"
                mem_tags = [t for t in ["bermuda_consensus", card["tag"], card.get("card_type") or "", card.get("node_ref") or "", card.get("source_format") or ""] if t]
                mem_res = self.create_memory(
                    kind=mem_kind,
                    domain=str(quest.get("domain") or "general"),
                    quest_id=quest_id,
                    title=card_name[:120],
                    summary=hyp[:1600],
                    conclusion=f"百慕大共识池拆分入库（{card.get('card_type') or '共识'} · {card.get('node_ref') or source_platform} · Day {eff_day}）"[:120],
                    scope=assump_str[:900],
                    reopen_conditions=(card.get("reopen_condition") or blocker_str)[:1400],
                    failure_boundary=blocker_str[:1400],
                    tags=mem_tags[:10],
                    evidence_ref=card.get("source_filename") or primary_fname,
                    source_record_id=src_rec_id,
                )
                consensus_memories.append(mem_res)

            if auto_create_candidate:
                created_res = self.create_manual_candidate(
                    quest_id,
                    name=card_name,
                    hypothesis=hyp,
                    mechanism=mech,
                    failure_conditions=blocker_str or assump_str,
                    cross_domain_lens=card["trunk_label"],
                    trunk_label=card["trunk_label"],
                    round_index=card["round_index"],
                    parent_candidate_id=card.get("parent_candidate_id") or parent_candidate_id,
                    source_platform=source_platform,
                    verdict_hint=card["verdict_hint"],
                    auto_verify=False,
                    actor=actor,
                )
                c_obj = created_res["candidate"]
                if card.get("is_reopen"):
                    c_obj.setdefault("provenance", {})["reopened_from_falsified"] = True
                    if card.get("reopen_condition"):
                        c_obj["provenance"]["reopen_condition"] = card["reopen_condition"]
                    with self.store._connection() as conn:
                        conn.execute(
                            "UPDATE studio_candidates SET data_json=? WHERE candidate_id=?",
                            (json.dumps(c_obj, ensure_ascii=False), c_obj["candidate_id"]),
                        )
                        conn.commit()
                consensus_nodes.append(c_obj)

        result["consensus_candidates"] = consensus_nodes
        result["consensus_memories"] = consensus_memories
        result["bermuda_signals"] = signals
        return result

    def audit_research_equations(
        self,
        quest_id: str,
        *,
        raw_text: str = "",
        latex_list: list[str] | None = None,
        candidate_id: str = "",
        extra_bounds: dict[str, list[float]] | None = None,
    ) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        cand = next((c for c in detail["candidates"] if c.get("candidate_id") == candidate_id), None) if candidate_id else None
        eqs = extract_latex_equations(raw_text, source="math_audit_api") if raw_text else []
        for tex in latex_list or []:
            if str(tex or "").strip():
                from .math_engine import analyze_equation

                eqs.append(analyze_equation(str(tex), source="math_audit_api"))
        prev_eqs = [eq for cp in (detail.get("exchange_checkpoints") or [])[:12] for eq in (cp.get("equations") or [])]
        audit = audit_equations_against_contract(
            eqs,
            contract=quest,
            candidate_spec=(cand or {}).get("spec"),
            prev_equations=prev_eqs,
            extra_bounds=extra_bounds,
        )
        return {"quest_id": quest_id, **audit}

    def import_research_exchange(
        self,
        quest_id: str,
        *,
        raw_text: str,
        source_platform: str = "alibaba_bermuda",
        filename: str = "",
        day_number: int = 1,
        attachments: list[dict[str, Any]] | None = None,
        extra_equations: list[dict[str, Any]] | None = None,
        tables: list[dict[str, Any]] | None = None,
        extra_proposals: list[dict[str, Any]] | None = None,
        parent_candidate_id: str = "",
        parent_checkpoint_id: str = "",
        verdict_state: str = "",
        note: str = "",
        auto_create_candidate: bool = True,
        auto_verify: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)

        def _materialize_proposals(proposals: list[dict[str, Any]], source_label: str) -> list[dict[str, Any]]:
            created: list[dict[str, Any]] = []
            for idx, prop in enumerate(proposals[:6], 1):
                item = {
                    "name": prop.get("name") or f"{source_platform} 导入方案 #{idx}",
                    "hypothesis": prop.get("hypothesis") or prop.get("description") or "",
                    "mechanism": prop.get("mechanism") or prop.get("hypothesis") or "",
                    "failure_conditions": prop.get("failure_conditions") or "",
                    "cross_domain_lens": prop.get("cross_domain_lens") or f"外部正向推导 ({source_platform})",
                    "spec": prop.get("spec") if isinstance(prop.get("spec"), dict) else {},
                }
                cand = self._save_candidate(
                    quest,
                    item,
                    provenance={
                        "mode": "research_exchange_import",
                        "source_platform": source_platform,
                        "source_label": source_label,
                        "day_number": max(1, int(day_number or 1)),
                        "parent_candidate_id": parent_candidate_id or None,
                        "parent_checkpoint_id": parent_checkpoint_id or None,
                        "actor": actor,
                    },
                    auto_verify=auto_verify,
                )
                created.append(cand)
            return created

        with self.store._connection() as conn:
            _ensure_schema(conn)
            result = import_exchange_derivation(
                conn,
                quest=quest,
                raw_text=raw_text,
                source_platform=source_platform,
                filename=filename,
                day_number=day_number,
                attachments=attachments,
                extra_equations=extra_equations,
                tables=tables,
                extra_proposals=extra_proposals,
                parent_candidate_id=parent_candidate_id,
                parent_checkpoint_id=parent_checkpoint_id,
                verdict_state=verdict_state,
                note=note,
                create_candidates_fn=_materialize_proposals if auto_create_candidate else None,
                auto_create_candidate=auto_create_candidate,
                actor=actor,
            )
            conn.commit()
        return result

    def create_manual_candidate(
        self,
        quest_id: str,
        *,
        name: str,
        hypothesis: str = "",
        mechanism: str = "",
        failure_conditions: str = "",
        cross_domain_lens: str = "",
        trunk_id: str = "",
        trunk_label: str = "",
        round_index: int = 1,
        parent_candidate_id: str = "",
        source_platform: str = "",
        spec: dict[str, Any] | None = None,
        verdict_hint: str = "",
        auto_verify: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        """Create a manual exploration branch node (sprouting a new colored trunk from Origin or extending a branch)."""
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)

        clean_name = normalize_text(name, "name", max_length=160)
        clean_trunk_label = str(trunk_label or cross_domain_lens or clean_name[:28]).strip()[:80]
        clean_trunk_id = str(trunk_id or "").strip()[:64] or f"trunk_{_digest(clean_trunk_label)[:8]}"
        clean_round = max(1, int(round_index or 1))
        has_spec = isinstance(spec, dict) and len(spec) > 0
        should_verify = bool(auto_verify and has_spec)

        item = {
            "name": clean_name,
            "hypothesis": str(hypothesis or clean_name).strip()[:2000],
            "mechanism": str(mechanism or hypothesis or clean_name).strip()[:2000],
            "failure_conditions": str(failure_conditions or "").strip()[:1000],
            "cross_domain_lens": str(cross_domain_lens or clean_trunk_label).strip()[:120],
            "spec": dict(spec) if isinstance(spec, dict) else {},
        }
        provenance = {
            "mode": "manual_branch",
            "trunk_id": clean_trunk_id,
            "trunk_label": clean_trunk_label,
            "round_index": clean_round,
            "parent_candidate_id": str(parent_candidate_id or "").strip()[:80],
            "source_platform": str(source_platform or quest.get("origin_platform") or "manual").strip()[:80],
            "source_label": f"主干「{clean_trunk_label}」· Round {clean_round}",
            "actor": actor,
        }
        created = self._save_candidate(quest, item, provenance=provenance, auto_verify=should_verify)

        clean_hint = str(verdict_hint or "").strip().upper()
        if not should_verify and clean_hint in {"GO", "RE_ESTIMATE", "NO_EFFECT", "FAIL_CLOSED", "PENDING"}:
            created["verdict"] = clean_hint
            if clean_hint in {"NO_EFFECT", "FAIL_CLOSED"}:
                created["evaluation"] = {
                    "verdict": clean_hint,
                    "score": 0.0,
                    "summary": str(failure_conditions or "手工/外部标记为已证伪或剪枝末梢（保留留痕，可随时补条件重激活）"),
                    "metrics": {},
                    "gates": [],
                    "checks": [],
                }
            elif clean_hint == "GO":
                created["evaluation"] = {
                    "verdict": "GO",
                    "score": 80.0,
                    "summary": str(mechanism or hypothesis or "阶段推进有效方向"),
                    "metrics": {},
                    "gates": [],
                    "checks": [],
                }
            with self.store._connection() as conn:
                conn.execute(
                    "UPDATE studio_candidates SET verdict=?, score=?, data_json=? WHERE candidate_id=?",
                    (
                        created["verdict"],
                        float((created.get("evaluation") or {}).get("score") or created.get("score") or 0.0),
                        json.dumps(created, ensure_ascii=False),
                        created["candidate_id"],
                    ),
                )
                conn.commit()
        return {"candidate": created}

    def fork_or_reopen_candidate(
        self,
        quest_id: str,
        parent_candidate_id: str,
        *,
        name: str = "",
        hypothesis_addendum: str = "",
        mechanism_addendum: str = "",
        failure_conditions: str = "",
        reopen_condition: str = "",
        trunk_id: str = "",
        trunk_label: str = "",
        round_index: int | None = None,
        spec: dict[str, Any] | None = None,
        spec_patch: dict[str, Any] | None = None,
        auto_verify: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        """Supplement conditions/spec on a node (or reactivate a falsified node with a mandatory reopen condition).

        Never mutates or erases the parent's historical verdict; spawns a lineage-linked child node
        (`provenance.parent_candidate_id`) and runs deterministic domain verification immediately.
        """
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
            row = conn.execute(
                "SELECT data_json FROM studio_candidates WHERE quest_id=? AND candidate_id=?",
                (quest_id, parent_candidate_id),
            ).fetchone()
            if not row:
                raise _err("candidate_not_found", f"未找到父节点候选：{parent_candidate_id}", 404)
            parent = json.loads(row[0])

        parent_verdict = str(parent.get("verdict") or "PENDING").upper()
        is_falsified_parent = parent_verdict in {"NO_EFFECT", "FAIL_CLOSED"}
        clean_reopen = str(reopen_condition or "").strip()[:800]
        if is_falsified_parent and not clean_reopen:
            raise _err(
                "reopen_condition_required",
                "该节点曾被硬边界证伪：重新激活必须明确填写「重开条件 / 失效解除前提」（Reopen Condition），原证伪记录将保留留痕。",
                422,
            )

        def _deep_merge(base_d: dict[str, Any], patch_d: dict[str, Any]) -> dict[str, Any]:
            out = dict(base_d)
            for k, v in patch_d.items():
                if isinstance(v, dict) and isinstance(out.get(k), dict):
                    out[k] = _deep_merge(out[k], v)
                else:
                    out[k] = v
            return out

        base_spec = json.loads(json.dumps(parent.get("spec") or {}))
        if isinstance(spec, dict):
            final_spec = spec
        elif isinstance(spec_patch, dict):
            final_spec = _deep_merge(base_spec, spec_patch)
        else:
            final_spec = base_spec

        hyp_add = str(hypothesis_addendum or "").strip()
        mech_add = str(mechanism_addendum or "").strip()
        parent_hyp = str(parent.get("hypothesis") or "").strip()
        parent_mech = str(parent.get("mechanism") or "").strip()

        merged_hyp = (
            f"{parent_hyp}\n[重开条件] {clean_reopen}" if (is_falsified_parent and parent_hyp) else (f"[重开条件] {clean_reopen}" if is_falsified_parent else parent_hyp)
        )
        if hyp_add:
            merged_hyp = f"{merged_hyp}\n[补充条件] {hyp_add}".strip()

        merged_mech = f"{parent_mech}\n[补充机理] {mech_add}".strip() if mech_add else parent_mech
        final_name = (
            str(name or "").strip()[:160]
            or (f"{parent.get('name', '候选')} · 重激活" if is_falsified_parent else f"{parent.get('name', '候选')} · 补充演进")
        )

        item = {
            "name": final_name,
            "hypothesis": merged_hyp,
            "mechanism": merged_mech or merged_hyp,
            "failure_conditions": str(failure_conditions or parent.get("failure_conditions") or "").strip(),
            "cross_domain_lens": str(parent.get("cross_domain_lens") or "逆向补充演进"),
            "spec": final_spec,
        }
        parent_prov = parent.get("provenance") or {}
        inherited_trunk_label = str(trunk_label or parent_prov.get("trunk_label") or parent.get("cross_domain_lens") or "主干探索").strip()[:80]
        inherited_trunk_id = str(trunk_id or parent_prov.get("trunk_id") or f"trunk_{_digest(inherited_trunk_label)[:8]}").strip()[:64]
        next_round = max(1, int(round_index)) if round_index is not None else (max(1, int(parent_prov.get("round_index") or 1)) + 1)
        provenance = {
            "mode": "reopen_falsified" if is_falsified_parent else "supplement_fork",
            "parent_candidate_id": parent_candidate_id,
            "parent_name": parent.get("name") or "",
            "parent_verdict": parent_verdict,
            "reopened_from_falsified": is_falsified_parent,
            "reopen_condition": clean_reopen,
            "trunk_id": inherited_trunk_id,
            "trunk_label": inherited_trunk_label,
            "round_index": next_round,
            "source_label": f"画布{'重激活' if is_falsified_parent else '补充条件'} ({parent.get('name', '')[:28]})",
            "actor": actor,
        }
        created = self._save_candidate(quest, item, provenance=provenance, auto_verify=auto_verify)
        return {"candidate": created, "parent_candidate_id": parent_candidate_id, "reopened_from_falsified": is_falsified_parent}

    def update_research_exchange_verdict(
        self,
        quest_id: str,
        checkpoint_id: str,
        *,
        verdict_state: str,
        note: str = "",
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            self._read_quest(conn, quest_id)
            try:
                updated = update_exchange_verdict(
                    conn,
                    checkpoint_id,
                    verdict_state=verdict_state,
                    note=note,
                    actor=actor,
                )
            except ValueError as exc:
                raise _err("invalid_exchange_verdict", str(exc), 422) from exc
            if not updated or updated.get("quest_id") != quest_id:
                raise _err("exchange_checkpoint_not_found", f"未找到互证记录：{checkpoint_id}", 404)
            conn.commit()
        return {"checkpoint": updated}

    @staticmethod
    def _build_exchange_ai_review_prompt(
        *,
        quest: dict[str, Any],
        day_number: int,
        candidates: list[dict[str, Any]],
        memories: list[dict[str, Any]],
        checkpoints: list[dict[str, Any]],
        focus_candidate: dict[str, Any] | None,
        draft_text: str,
        draft_consensus: list[dict[str, Any]],
        draft_filenames: list[str],
        extra_instruction: str,
    ) -> str:
        rev = quest.get("revision") or 1
        title = quest.get("title") or quest.get("project_title") or "未命名课题"
        objective = str(quest.get("objective") or "").strip()
        hard_constraints = [str(x).strip() for x in (quest.get("hard_constraints") or []) if str(x).strip()]
        vcfg = quest.get("verifier_config") or {}
        v_constraints = [c for c in (vcfg.get("constraints") or []) if isinstance(c, dict)]
        min_margin = float((quest.get("gates") or {}).get("min_margin_pct", vcfg.get("min_margin_pct", 5.0)))

        lines: list[str] = [
            "你是 Phoenix Research Studio 的资深跨学科红队审稿与物理/工程第一性原理核验专家。",
            "请深度审阅以下外部科研平台（如阿里百慕大）的阶段性产出、共识条目与数学推导，执行严格红队挑刺与核验，",
            f"并直接起草面向 Day {day_number + 1} 的「STOP 剪枝令」与「TARGET 次日求解靶点」反馈草稿。",
            "",
            "【审核铁律】",
            "1. 零盲信：绝不轻信报告自报结论，优先审查量纲一致、能量/动量/质量守恒、隐含假设、工艺容差裕度与遗漏的硬边界。",
            "2. 紧扣契约：每条质疑尽量指明受影响的契约硬约束字段名（metrics.*）与数量级差距。",
            "3. 节省 Token：STOP 剪枝令必须果断叫停已证伪、低收益或越界方向；TARGET 必须具体、可计算、给出算力分配与必填 JSON spec 指标。",
            "",
            f"## 一、课题目标与冻结契约（Contract v{rev}）",
            f"- 课题：{title}",
            f"- 目标：{objective}",
            f"- 最小工程安全裕度要求：>= {min_margin:.1f}%",
        ]
        if hard_constraints:
            lines.append("- 硬约束条款：")
            for idx, hc in enumerate(hard_constraints[:10], 1):
                lines.append(f"  {idx}. {hc}")
        if v_constraints:
            lines.append("- Phoenix 确定性验真器指标红线：")
            for c in v_constraints[:16]:
                op = c.get("op") or "<="
                lim = c.get("limit", f"[{c.get('low')}, {c.get('high')}]")
                unit = c.get("unit") or ""
                hard_tag = "硬红线" if c.get("hard", True) else "软目标"
                lines.append(f"  - `{c.get('metric')}`（{c.get('label') or c.get('metric')}）：{op} {lim} {unit} [{hard_tag}]".strip())

        if focus_candidate:
            lines.extend([
                "",
                "## 二、当前选定焦点节点",
                f"- 名称：{focus_candidate.get('name')} | 裁决：{focus_candidate.get('verdict')} | 得分：{focus_candidate.get('score')}",
                f"- 摘要：{str(focus_candidate.get('hypothesis') or focus_candidate.get('summary') or '')[:600]}",
            ])

        if candidates:
            lines.extend(["", "## 三、画布最新候选验真快照（Top 8）"])
            for c in candidates[:8]:
                vr = c.get("verifier_result") or {}
                fails = "; ".join((vr.get("failure_reasons") or [])[:2])
                lines.append(
                    f"- [{c.get('verdict') or 'PENDING'} · {c.get('score', 0)}] {str(c.get('name') or '')[:90]}"
                    + (f" | 拦截/问题：{fails[:180]}" if fails else "")
                )

        pitfalls = [m for m in memories if str(m.get("kind") or "").lower() in {"pitfall", "falsified", "dead_end", "anti_pattern"}]
        cons_mems = [m for m in memories if m not in pitfalls]
        if pitfalls:
            lines.extend(["", "## 四、已证伪禁区 / 历史避坑（Top 8）"])
            for m in pitfalls[:8]:
                lines.append(f"- × {str(m.get('title') or m.get('memory_key') or '')[:90]}：{str(m.get('content') or '')[:220]}")
        if cons_mems:
            lines.extend(["", "## 五、已沉淀共识记忆（Top 10）"])
            for m in cons_mems[:10]:
                lines.append(f"- ✓ {str(m.get('title') or m.get('memory_key') or '')[:90]}：{str(m.get('content') or '')[:220]}")

        lines.extend(["", f"## 六、本轮待审阅的外部产出（Day {day_number}）"])
        budget_chars = 16000
        used_chars = 0

        if draft_consensus:
            lines.append(f"### 6.1 暂存共识池条目（{len(draft_consensus)} 条）")
            for idx, item in enumerate(draft_consensus[:20], 1):
                tag = str(item.get("tag") or f"#{idx}").strip()
                ctitle = str(item.get("title") or "").strip()
                ctype = str(item.get("card_type") or "").strip()
                body = str(item.get("text") or "").strip()[:800]
                block = f"- {tag} [{ctype or '共识'}] {ctitle}\n  {body}"
                if used_chars + len(block) > budget_chars:
                    break
                lines.append(block)
                used_chars += len(block)

        if draft_text.strip():
            rem = max(1200, min(6500, budget_chars - used_chars))
            fnames = ", ".join(draft_filenames[:8]) if draft_filenames else "粘贴文本"
            lines.append(f"### 6.2 暂存报告 / 上传文件正文（{fnames}）")
            snippet = draft_text.strip()[:rem]
            lines.append(snippet)
            used_chars += len(snippet)

        if checkpoints:
            lines.append(f"### 6.3 互证台账已入库记录（{len(checkpoints)} 条）")
            for cp in checkpoints[:6]:
                rem = budget_chars - used_chars
                if rem < 400:
                    break
                cp_title = str(cp.get("title") or cp.get("checkpoint_id") or "")
                cp_day = cp.get("day_number") or day_number
                cp_verdict = cp.get("verdict_state") or "PENDING"
                claims = [str(x).strip() for x in (cp.get("claims") or [])[:6] if str(x).strip()]
                eqs = [str(e.get("latex") or "").strip() for e in (cp.get("equations") or [])[:6] if isinstance(e, dict) and str(e.get("latex") or "").strip()]
                raw_excerpt = str(cp.get("content") or cp.get("summary") or "").strip()[: min(2400, rem)]
                chunk_lines = [f"#### [Day {cp_day} · {cp_verdict}] {cp_title}"]
                if claims:
                    chunk_lines.append("核心主张：" + " | ".join(claims))
                if eqs:
                    chunk_lines.append("关键公式：" + " ; ".join(eqs))
                if raw_excerpt:
                    chunk_lines.append("原文摘录：\n" + raw_excerpt)
                block = "\n".join(chunk_lines)
                lines.append(block)
                used_chars += len(block)

        if extra_instruction.strip():
            lines.extend(["", "## 七、科学家特别关注的审核重点", extra_instruction.strip()])

        lines.extend([
            "",
            "## 八、严格输出格式（必须输出单个 ```json ... ``` 代码块）",
            "请只输出严格合法的 JSON（用 ```json ... ``` 包裹），字段定义如下：",
            "```json",
            "{",
            '  "executive_summary": "2-4句精炼总评：本轮核心进展、已证实部分、最致命的红队隐患与整体方向判断",',
            '  "consensus_comprehension": [',
            '    {"tag": "#10", "title": "共识短标题", "meaning": "第一性原理物理/逻辑实质解读", "trust_level": "verified|conditional|disputed|falsified", "evidence_note": "适用条件或边界约束"}',
            "  ],",
            '  "redteam_findings": [',
            '    {"severity": "critical|warning|info", "title": "抓出的具体漏洞/隐藏假设/量纲风险", "detail": "定量推导或工程核验依据", "affected_metric": "对应契约字段名或空串"}',
            "  ],",
            '  "verdict_recommendations": [',
            '    {"target": "方案或报告名", "recommended_verdict": "GO|RE_ESTIMATE|FAIL_CLOSED|NO_EFFECT|CONFIRMED|DISPUTED", "reason": "简明裁决理由"}',
            "  ],",
            '  "stop_directives": [',
            '    "STOP 具体叫停项1（注明为何停以节省明日 Token）",',
            '    "STOP 具体叫停项2"',
            "  ],",
            f'  "target_question": "面向 Day {day_number + 1} 的完整 TARGET 校正与求解指令（分 TARGET 1/2/3、含算力占比、支持 LaTeX 公式并明确要求输出契约全部必填 JSON spec 指标）",',
            '  "suggested_focus_title": "建议明日聚焦的主干方向标题"',
            "}",
            "```",
        ])
        return "\n".join(lines)

    @staticmethod
    def _parse_exchange_ai_review_output(raw_text: str) -> tuple[dict[str, Any], str]:
        cleaned = str(raw_text or "").strip()
        try:
            obj = _extract_json_object(cleaned)
            parse_mode = "json"
        except CollaborationError:
            # Graceful Markdown fallback so model prose still yields usable STOP/TARGET drafts
            parse_mode = "markdown_fallback"
            stop_lines: list[str] = []
            target_chunks: list[str] = []
            mode = ""
            for ln in cleaned.splitlines():
                s = ln.strip()
                if re.search(r"(^#+\s*.*STOP|【STOP|STOP\s*剪枝)", s, flags=re.IGNORECASE):
                    mode = "stop"
                    continue
                if re.search(r"(^#+\s*.*TARGET|【TARGET|TARGET\s*明日|次日靶点)", s, flags=re.IGNORECASE):
                    mode = "target"
                    continue
                if mode == "stop" and s:
                    if s.startswith("#"):
                        mode = ""
                    else:
                        stop_lines.append(re.sub(r"^[-*•\d.)、\s]+", "", s))
                elif mode == "target" and s:
                    target_chunks.append(s)
            obj = {
                "executive_summary": cleaned[:700],
                "consensus_comprehension": [],
                "redteam_findings": [],
                "verdict_recommendations": [],
                "stop_directives": stop_lines[:8],
                "target_question": "\n".join(target_chunks).strip() or cleaned[-1200:],
                "suggested_focus_title": "",
            }

        def _norm_trust(val: Any) -> str:
            s = str(val or "conditional").strip().lower()
            return s if s in {"verified", "conditional", "disputed", "falsified"} else "conditional"

        def _norm_sev(val: Any) -> str:
            s = str(val or "warning").strip().lower()
            if s in {"high", "blocker", "fatal", "error"}:
                return "critical"
            return s if s in {"critical", "warning", "info"} else "warning"

        raw_cons = obj.get("consensus_comprehension")
        cons_list: list[dict[str, Any]] = []
        if isinstance(raw_cons, list):
            for it in raw_cons[:20]:
                if isinstance(it, dict):
                    cons_list.append({
                        "tag": str(it.get("tag") or "").strip()[:32],
                        "title": str(it.get("title") or "").strip()[:160],
                        "meaning": str(it.get("meaning") or it.get("summary") or "").strip()[:1200],
                        "trust_level": _norm_trust(it.get("trust_level")),
                        "evidence_note": str(it.get("evidence_note") or "").strip()[:600],
                    })
                elif isinstance(it, str) and it.strip():
                    cons_list.append({"tag": "", "title": it.strip()[:80], "meaning": it.strip()[:800], "trust_level": "conditional", "evidence_note": ""})

        raw_findings = obj.get("redteam_findings")
        findings_list: list[dict[str, Any]] = []
        if isinstance(raw_findings, list):
            for it in raw_findings[:20]:
                if isinstance(it, dict):
                    findings_list.append({
                        "severity": _norm_sev(it.get("severity")),
                        "title": str(it.get("title") or "").strip()[:180],
                        "detail": str(it.get("detail") or it.get("description") or "").strip()[:1600],
                        "affected_metric": str(it.get("affected_metric") or "").strip()[:80],
                    })
                elif isinstance(it, str) and it.strip():
                    findings_list.append({"severity": "warning", "title": it.strip()[:120], "detail": it.strip()[:1000], "affected_metric": ""})

        raw_verdicts = obj.get("verdict_recommendations")
        verdicts_list: list[dict[str, Any]] = []
        if isinstance(raw_verdicts, list):
            for it in raw_verdicts[:12]:
                if isinstance(it, dict):
                    verdicts_list.append({
                        "target": str(it.get("target") or "").strip()[:160],
                        "recommended_verdict": str(it.get("recommended_verdict") or it.get("verdict") or "RE_ESTIMATE").strip().upper()[:32],
                        "reason": str(it.get("reason") or "").strip()[:600],
                    })

        raw_stops = obj.get("stop_directives")
        stops_list: list[str] = []
        if isinstance(raw_stops, list):
            stops_list = [str(x).strip() for x in raw_stops if str(x).strip()][:12]
        elif isinstance(raw_stops, str) and raw_stops.strip():
            stops_list = [ln.strip() for ln in raw_stops.splitlines() if ln.strip()][:12]

        target_q = obj.get("target_question")
        if isinstance(target_q, list):
            target_q_str = "\n".join(str(x).strip() for x in target_q if str(x).strip())
        else:
            target_q_str = str(target_q or "").strip()

        normalized = {
            "executive_summary": str(obj.get("executive_summary") or "").strip()[:2400],
            "consensus_comprehension": cons_list,
            "redteam_findings": findings_list,
            "verdict_recommendations": verdicts_list,
            "stop_directives": stops_list,
            "stop_directives_text": "\n".join(stops_list),
            "target_question": target_q_str[:6000],
            "suggested_focus_title": str(obj.get("suggested_focus_title") or "").strip()[:160],
            "raw_response": cleaned,
        }
        return normalized, parse_mode

    def review_research_exchange_with_model(
        self,
        quest_id: str,
        *,
        route_id: str,
        day_number: int = 1,
        scope: str = "both",
        checkpoint_ids: list[str] | None = None,
        candidate_id: str | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
        extra_instruction: str = "",
        timeout_seconds: int = 180,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        """Use any configured Studio model route (GPT/DeepSeek/Qwen/manual Gemini) to red-team review
        imported Bermuda logs & consensus points and auto-draft right-column STOP/TARGET feedback."""
        route = self._find_route(route_id)
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        candidates = detail["candidates"]
        memories = detail["memories"]
        eff_day = max(1, int(day_number or 1))
        eff_scope = scope if scope in {"ledger", "draft", "both"} else "both"

        with self.store._connection() as conn:
            _ensure_schema(conn)
            all_checkpoints = list_exchange_checkpoints(conn, quest_id, limit=80)

        selected_checkpoints: list[dict[str, Any]] = []
        if checkpoint_ids:
            wanted = {str(x).strip() for x in checkpoint_ids if str(x).strip()}
            selected_checkpoints = [cp for cp in all_checkpoints if cp.get("checkpoint_id") in wanted]
        elif eff_scope in {"ledger", "both"}:
            inbound = [cp for cp in all_checkpoints if cp.get("direction") == "FORWARD_DERIVATION_IN"]
            day_hits = [cp for cp in inbound if int(cp.get("day_number") or 0) == eff_day]
            selected_checkpoints = day_hits if day_hits else inbound[:3]

        draft_text = ""
        draft_filenames: list[str] = []
        draft_consensus = [it for it in (consensus_items or []) if isinstance(it, dict) and (str(it.get("text") or "").strip() or str(it.get("title") or "").strip())]
        if eff_scope in {"draft", "both"} and (files or str(raw_text or "").strip() or draft_consensus):
            merged_text, _eqs, _tbls, _props, attachments, _decoded = self._decode_uploaded_batch(
                files or [],
                raw_text=str(raw_text or ""),
                consensus_items=draft_consensus,
            )
            draft_text = merged_text
            draft_filenames = [str(a.get("filename") or "") for a in attachments if a.get("filename")]

        if not selected_checkpoints and not draft_text.strip() and not draft_consensus:
            raise _err(
                "empty_review_context",
                "当前没有可供模型审阅的材料：请先在左侧拖入报告/共识文件，或切换至已有入库记录的 Day 轮次。",
                422,
            )

        focus_candidate = next((c for c in candidates if c.get("candidate_id") == candidate_id), None) if candidate_id else None
        prompt = self._build_exchange_ai_review_prompt(
            quest=quest,
            day_number=eff_day,
            candidates=candidates,
            memories=memories,
            checkpoints=selected_checkpoints,
            focus_candidate=focus_candidate,
            draft_text=draft_text,
            draft_consensus=draft_consensus,
            draft_filenames=draft_filenames,
            extra_instruction=str(extra_instruction or ""),
        )
        context_stats = {
            "day_number": eff_day,
            "scope": eff_scope,
            "contract_revision": quest.get("revision") or 1,
            "checkpoints_reviewed": len(selected_checkpoints),
            "checkpoint_titles": [str(cp.get("title") or cp.get("checkpoint_id") or "") for cp in selected_checkpoints[:6]],
            "draft_files_count": len(draft_filenames),
            "draft_filenames": draft_filenames[:8],
            "consensus_items_count": len(draft_consensus),
            "prompt_chars": len(prompt),
        }

        if route["dispatch_mode"] == "manual_handoff":
            return {
                "quest_id": quest_id,
                "mode": "manual_packet",
                "dispatch_mode": "manual_handoff",
                "day_number": eff_day,
                "route": {
                    "route_id": route["route_id"],
                    "route_label": f"{route['display_model']} · {route['client_name']}",
                    "requested_model": route.get("requested_model"),
                    "actual_model_display": "人工接手",
                },
                "context_stats": context_stats,
                "manual_prompt": prompt,
                "review": None,
            }

        receipt = self._invoke_route(
            route_id,
            prompt,
            quest_id=quest_id,
            role="reviewer",
            timeout_seconds=max(30, min(420, int(timeout_seconds or 180))),
        )
        review_obj, parse_mode = self._parse_exchange_ai_review_output(receipt.get("text") or "")
        return {
            "quest_id": quest_id,
            "mode": "automatic_review",
            "dispatch_mode": "automatic",
            "parse_mode": parse_mode,
            "day_number": eff_day,
            "route": {
                "route_id": receipt["route_id"],
                "route_label": receipt["route_label"],
                "requested_model": receipt.get("requested_model"),
                "actual_model": receipt.get("actual_model"),
                "actual_model_display": receipt.get("actual_model_display") or "未确认",
                "elapsed_seconds": receipt.get("elapsed_seconds"),
                "cost_usd": receipt.get("cost_usd"),
                "receipt_id": receipt.get("receipt_id"),
            },
            "context_stats": context_stats,
            "review": review_obj,
        }

    # ── Embedded Project Research Diary (Markdown + KaTeX + Auto-Snapshot) ──

    def _diary_dir(self) -> Path:
        return (self.source_root / "docs" / "research_diaries").resolve()

    def _resolve_diary_path(self, quest: dict[str, Any]) -> Path:
        diary_root = self._diary_dir()
        explicit = str(quest.get("diary_filename") or "").strip()
        if explicit:
            fname = Path(explicit).name
        else:
            title_blob = f"{quest.get('project_title') or ''} {quest.get('title') or ''}"
            if quest.get("quest_id") == "qst_e5e9a8c495b94525b7f39808e460fcc7" or "射流蒙皮" in title_blob:
                fname = "分布式射流蒙皮研发日记.md"
            else:
                pid = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(quest.get("project_id") or quest.get("quest_id") or "project"))[:64]
                fname = f"{pid}_diary.md"
        if not fname.endswith(".md"):
            fname = f"{fname}.md"
        target = (diary_root / fname).resolve()
        if diary_root not in target.parents:
            raise _err("invalid_diary_path", "研发日记路径必须位于受控目录 docs/research_diaries 内。", 422)
        return target

    @staticmethod
    def _parse_diary_sections(markdown: str) -> list[dict[str, Any]]:
        sections: list[dict[str, Any]] = []
        lines = markdown.splitlines()
        cur_start = -1
        cur_heading = ""
        for idx, line in enumerate(lines):
            if line.startswith("## "):
                if cur_start >= 0:
                    body_lines = lines[cur_start + 1 : idx]
                    preview = next((ln.strip() for ln in body_lines if ln.strip() and not ln.strip().startswith("#")), "")[:140]
                    m_day = re.search(r"Day\s*(\d+)", cur_heading, flags=re.IGNORECASE)
                    sections.append(
                        {
                            "id": f"sec_{len(sections) + 1}",
                            "heading": cur_heading,
                            "day_number": int(m_day.group(1)) if m_day else None,
                            "is_placeholder": "待更新" in cur_heading,
                            "line_count": len(body_lines),
                            "preview": preview,
                            "markdown": "\n".join(lines[cur_start:idx]).strip(),
                        }
                    )
                cur_start = idx
                cur_heading = line[3:].strip()
        if cur_start >= 0:
            body_lines = lines[cur_start + 1 :]
            preview = next((ln.strip() for ln in body_lines if ln.strip() and not ln.strip().startswith("#")), "")[:140]
            m_day = re.search(r"Day\s*(\d+)", cur_heading, flags=re.IGNORECASE)
            sections.append(
                {
                    "id": f"sec_{len(sections) + 1}",
                    "heading": cur_heading,
                    "day_number": int(m_day.group(1)) if m_day else None,
                    "is_placeholder": "待更新" in cur_heading,
                    "line_count": len(body_lines),
                    "preview": preview,
                    "markdown": "\n".join(lines[cur_start:]).strip(),
                }
            )
        return sections

    def _build_default_diary_template(self, quest: dict[str, Any]) -> str:
        title = quest.get("project_title") or quest.get("title") or "研究项目"
        obj = quest.get("objective") or "—"
        hcs = quest.get("hard_constraints") or []
        hc_lines = "\n".join(f"- {hc}" for hc in hcs[:6]) if hcs else "- 暂无"
        return (
            f"# {title} · 研发全流程日记\n\n"
            f"> **项目目标**：{obj}\n"
            f"> **契约版本**：`v{quest.get('revision', 1)}` · 验真引擎：`{quest.get('verifier_id') or 'general'}`\n\n"
            f"### 不可妥协硬红线\n{hc_lines}\n\n---\n\n"
            f"## Day 1｜待记录首日进展（待更新）\n"
            f"> 点击右上角「+ 续写当日日记」或「⚡ 一键从画布采集草稿」即可开始记录。\n"
        )

    def get_research_diary(self, quest_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
        path = self._resolve_diary_path(quest)
        exists = path.is_file()
        if exists:
            markdown = path.read_text(encoding="utf-8")
            stat = path.stat()
            updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        else:
            markdown = self._build_default_diary_template(quest)
            updated_at = quest.get("updated_at") or _now()
        sections = self._parse_diary_sections(markdown)
        recorded_days = [s for s in sections if not s["is_placeholder"]]
        eq_count = len(re.findall(r"\$\$[\s\S]+?\$\$|(?<!\\)\$[^$\r\n]{2,200}?(?<!\\)\$", markdown))
        try:
            rel_path = str(path.relative_to(self.source_root)).replace("\\", "/")
        except ValueError:
            rel_path = str(path)
        return {
            "quest_id": quest_id,
            "project_id": quest.get("project_id") or f"proj_{quest_id}",
            "project_title": quest.get("project_title") or quest.get("title"),
            "exists": exists,
            "filename": path.name,
            "rel_path": rel_path,
            "updated_at": updated_at,
            "sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:16],
            "markdown": markdown,
            "sections": sections,
            "stats": {
                "recorded_days": len(recorded_days),
                "total_sections": len(sections),
                "equation_blocks": eq_count,
                "char_count": len(markdown),
            },
        }

    def save_research_diary(
        self,
        quest_id: str,
        *,
        markdown: str,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
        clean = str(markdown or "").replace("\r\n", "\n")
        if not clean.strip():
            raise _err("empty_diary_markdown", "日记内容不能为空。", 422)
        path = self._resolve_diary_path(quest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(clean if clean.endswith("\n") else clean + "\n", encoding="utf-8")
        res = self.get_research_diary(quest_id)
        res["saved_by"] = actor
        return res

    def append_research_diary_entry(
        self,
        quest_id: str,
        *,
        day_label: str = "",
        title: str = "",
        bermuda_done: str = "",
        we_done: str = "",
        data_and_math: str = "",
        ideas_and_conclusions: str = "",
        next_targets: str = "",
        auto_draft: bool = False,
        persist: bool = True,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        current = self.get_research_diary(quest_id)
        recorded = [s for s in current["sections"] if not s["is_placeholder"]]
        next_day_num = max([int(s["day_number"] or 0) for s in recorded] or [0]) + 1
        today_cn = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        eff_day_label = str(day_label or f"Day {next_day_num}｜{today_cn}").strip()

        if auto_draft:
            cands = detail.get("candidates") or []
            cps = detail.get("exchange_checkpoints") or []
            mems = detail.get("memories") or []
            go_cands = [c for c in cands if c.get("verdict") == "GO"]
            bad_cands = [c for c in cands if c.get("verdict") in {"NO_EFFECT", "FAIL_CLOSED"}]
            live_cands = [c for c in cands if c.get("verdict") not in {"GO", "NO_EFFECT", "FAIL_CLOSED"}]
            inbound_cps = [cp for cp in cps if cp.get("direction") == "FORWARD_DERIVATION_IN"][:3]
            outbound_cps = [cp for cp in cps if cp.get("direction") == "REVERSE_DIAGNOSIS_OUT"][:2]

            if not title:
                title = f"画布演进快照（契约 v{quest.get('revision', 1)} · {len(cands)} 节点）"
            if not bermuda_done:
                if inbound_cps:
                    lines_b = []
                    for cp in inbound_cps:
                        att = ", ".join(a.get("filename", "") for a in (cp.get("attachments") or [])[:4])
                        lines_b.append(f"- **Day {cp.get('day_number', 1)} 导回**：{cp.get('title')}（附件：`{att or '文本录入'}`）— {cp.get('summary') or ''}")
                    bermuda_done = "\n".join(lines_b)
                else:
                    bermuda_done = "- 当日暂无新导回的外部推导文件。"
            if not we_done:
                revs = quest.get("contract_revisions") or []
                rev_note = revs[-1].get("reason") if revs else "维持当前硬红线与双端画布结构"
                lines_w = [
                    f"- **契约与红线**：当前版本 `v{quest.get('revision', 1)}`（最近修订：{rev_note}）",
                    f"- **画布现状**：累计 `{len(cands)}` 节点（🟢 鲜活突破 `{len(go_cands)}` · 推进中 `{len(live_cands)}` · × 枯萎灰末梢 `{len(bad_cands)}`），知识/共识库 `{len(mems)}` 条。",
                ]
                if outbound_cps:
                    lines_w.append(f"- **最新导出引导**：{outbound_cps[0].get('title')}")
                we_done = "\n".join(lines_w)
            if not data_and_math:
                eqs = [eq for cp in cps[:5] for eq in (cp.get("equations") or [])][:4]
                lines_m = []
                for idx, eq in enumerate(eqs, 1):
                    tex = str(eq.get("latex") or "").strip()
                    if tex:
                        lines_m.append(f"- **公式 ({idx})**：$${tex}$$")
                for c in go_cands[:4]:
                    m = (c.get("evaluation") or {}).get("metrics") or {}
                    m_str = " · ".join(f"{k}=`{v}`" for k, v in list(m.items())[:5] if isinstance(v, (int, float, str)))
                    lines_m.append(f"- **突破节点 `{c.get('name')}`**：{m_str or (c.get('evaluation') or {}).get('summary') or '已通过'}")
                data_and_math = "\n".join(lines_m) or "- 暂无新增量化指标或公式，可在此直接补充数据表与 `$...$` / `$$...$$` 数学表达式。"
            if not ideas_and_conclusions:
                lines_i = []
                for m in mems[:3]:
                    lines_i.append(f"- **[{m.get('kind')}] {m.get('title')}**：{m.get('summary') or ''}")
                ideas_and_conclusions = "\n".join(lines_i) or "- 在此补充当日新想法、跨界迁移灵感与核心阶段结论。"
            if not next_targets:
                lines_n = [f"- 围绕核心目标持续推进：{quest.get('objective') or ''}"]
                for hc in (quest.get("hard_constraints") or [])[:3]:
                    lines_n.append(f"- 坚守硬红线：{hc}")
                next_targets = "\n".join(lines_n)

        draft_fields = {
            "day_label": eff_day_label,
            "title": str(title or "阶段进展记录").strip(),
            "bermuda_done": str(bermuda_done or "").strip(),
            "we_done": str(we_done or "").strip(),
            "data_and_math": str(data_and_math or "").strip(),
            "ideas_and_conclusions": str(ideas_and_conclusions or "").strip(),
            "next_targets": str(next_targets or "").strip(),
        }
        if not persist:
            return {"draft": draft_fields, "diary": current}

        block_parts = [f"## {draft_fields['day_label']}：{draft_fields['title']}"]
        if draft_fields["bermuda_done"]:
            block_parts.extend(["", "### 1. Bermuda 做了什么", draft_fields["bermuda_done"]])
        if draft_fields["we_done"]:
            block_parts.extend(["", "### 2. 我们（你 + Phoenix）做了什么", draft_fields["we_done"]])
        if draft_fields["data_and_math"]:
            block_parts.extend(["", "### 3. 核心数据与数学表达式", draft_fields["data_and_math"]])
        if draft_fields["ideas_and_conclusions"]:
            block_parts.extend(["", "### 4. 当日想法与核心结论", draft_fields["ideas_and_conclusions"]])
        if draft_fields["next_targets"]:
            block_parts.extend(["", "### 5. 研发进展与次日接力靶点", draft_fields["next_targets"]])
        entry_md = "\n".join(block_parts).strip()

        existing_md = current["markdown"].rstrip()
        # Insert cleanly before any trailing "待更新" placeholder section if present
        placeholder_match = re.search(r"(?:\n+---\s*)?\n+(## [^\n]*待更新[^\n]*[\s\S]*)$", existing_md)
        if placeholder_match:
            before = existing_md[: placeholder_match.start()].rstrip()
            after = placeholder_match.group(1).lstrip("\n")
            merged_md = f"{before}\n\n---\n\n{entry_md}\n\n---\n\n{after}\n"
        else:
            merged_md = f"{existing_md}\n\n---\n\n{entry_md}\n"

        saved = self.save_research_diary(quest_id, markdown=merged_md, actor=actor)
        return {"draft": draft_fields, "diary": saved}
