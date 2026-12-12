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

import base64
import csv
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from phoenix_cost import calculate_usage_cost

from .committee_debate import CommitteeDebateMixin, ensure_debate_schema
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
    CIVIL_AERO_ACADEMIC_FRAMING,
    VALID_VERDICT_STATES as EXCHANGE_VERDICT_STATES,
    VERDICT_LABELS as EXCHANGE_VERDICT_LABELS,
    build_exchange_export_packet,
    compute_daily_relay_summary,
    ensure_exchange_schema,
    import_exchange_derivation,
    list_exchange_checkpoints,
    parse_external_derivation,
    sanitize_civil_aero_obj,
    sanitize_civil_aero_terminology,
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


class StudioService(CommitteeDebateMixin):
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
            ensure_debate_schema(conn)
            conn.commit()

    # ── Catalogs & Routing ───────────────────────────────────────────

    def live_models(self, *, force_refresh: bool = False, allow_network: bool = True) -> dict[str, Any]:
        from runners.discovery import discover_live_catalog, public_live_catalog

        catalog = discover_live_catalog(
            self.source_root,
            force_refresh=force_refresh,
            allow_network=allow_network,
        )
        return public_live_catalog(catalog)

    def routes(self) -> dict[str, Any]:
        from runners.cli import reasoning_capabilities_for_profile
        from runners.discovery import discover_live_catalog, public_live_catalog
        from runners.profiles import load_profiles

        catalog = self._quant_service.routes()
        try:
            profiles_by_id = {p.get("profile_id"): p for p in load_profiles(self.source_root) if isinstance(p, dict)}
        except Exception:
            profiles_by_id = {}

        enriched: dict[str, Any] = dict(catalog)
        for key in ("primary_routes", "alternate_routes"):
            items = []
            for rt in catalog.get(key) or []:
                if not isinstance(rt, dict):
                    continue
                prof = profiles_by_id.get(rt.get("route_id"))
                items.append({
                    **rt,
                    "reasoning_capabilities": reasoning_capabilities_for_profile(prof, route=rt),
                })
            enriched[key] = items
        try:
            # Non-blocking fast local/cached platform discovery for instant bootstrap (0 network wait)
            live = public_live_catalog(discover_live_catalog(self.source_root, force_refresh=False, allow_network=False))
            enriched["platforms"] = live.get("platforms") or []
            enriched["live_catalog_meta"] = {
                "refreshed_at": live.get("refreshed_at"),
                "elapsed_ms": live.get("elapsed_ms"),
                "from_cache": live.get("from_cache"),
                "allow_network": live.get("allow_network"),
                "total_available": live.get("total_available", 0),
                "platform_count": live.get("platform_count", 0),
            }
        except Exception:
            enriched["platforms"] = []
        return enriched

    def _find_route(self, route_id: str) -> dict[str, Any]:
        from runners.discovery import resolve_dynamic_route

        catalog = self.routes()
        all_routes = [*catalog.get("primary_routes", []), *catalog.get("alternate_routes", [])]
        for item in all_routes:
            if item.get("route_id") == route_id:
                return item
        dyn = resolve_dynamic_route(self.source_root, route_id)
        if dyn is not None:
            return dyn
        raise _err("unknown_studio_route", f"未找到模型路线：{route_id}", 404)

    def _find_profile(self, route_id: str) -> dict[str, Any]:
        from runners.discovery import resolve_dynamic_profile
        from runners.profiles import load_profiles

        for profile in load_profiles(self.source_root):
            if profile.get("profile_id") == route_id:
                return profile
        dyn = resolve_dynamic_profile(self.source_root, route_id)
        if dyn is not None:
            return dyn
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
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        from runners.cli import resolve_reasoning_effort_for_profile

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
        try:
            profile_for_cap = self._find_profile(route_id)
        except CollaborationError:
            profile_for_cap = None
        try:
            resolved_effort, effort_meta = resolve_reasoning_effort_for_profile(
                profile_for_cap, reasoning_effort, route=route
            )
        except ValueError as exc:
            raise _err("unsupported_reasoning_effort", str(exc), 422) from exc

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
                if accepts_var_kw or "reasoning_effort" in params:
                    call_kwargs["reasoning_effort"] = resolved_effort
            except (TypeError, ValueError):
                pass
            receipt = self._route_invoker(**call_kwargs)
            receipt = {
                **receipt,
                "reasoning_effort": receipt.get("reasoning_effort") or resolved_effort,
                "reasoning_effort_label": receipt.get("reasoning_effort_label") or effort_meta.get("label") or resolved_effort,
            }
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
            reasoning_effort=resolved_effort,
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
            "reasoning_effort": resolved_effort,
            "reasoning_effort_label": effort_meta.get("label") or resolved_effort,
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

    def _build_exchange_bundle_artifacts(
        self,
        *,
        quest: dict[str, Any],
        candidates: list[dict[str, Any]],
        memories: list[dict[str, Any]],
        packet: dict[str, Any],
        local_bermuda_dir: str = "",
        include_atmosphere_csv: bool = True,
    ) -> tuple[list[dict[str, Any]], Path | None, bool]:
        """Build complete sanitized MD + TXT + JSON + CSV (+ optional local NASA MERRA-2 CSV) evidence bundle
        so Bermuda agents can load structured data directly from shared/ instead of burning tokens on web search."""
        eff_day = int(packet.get("day_number") or 1)
        next_day = eff_day + 1
        rev = int(quest.get("revision") or 1)
        local_dir = self._resolve_local_bermuda_dir(quest, local_bermuda_dir)
        project_root = local_dir.parent if local_dir is not None else None

        # 1) Check optional real NASA MERRA-2 observational atmospheric envelope CSV
        atmo_bytes: bytes | None = None
        if include_atmosphere_csv and project_root is not None:
            for cand_atmo in (
                project_root / "Data" / "atmosphere_envelope_merra2.csv",
                local_dir / "Data" / "atmosphere_envelope_merra2.csv" if local_dir else None,
            ):
                if cand_atmo is not None and cand_atmo.is_file():
                    try:
                        resolved_a = cand_atmo.resolve()
                        if resolved_a.is_relative_to(project_root):
                            atmo_bytes = resolved_a.read_bytes()
                            break
                    except OSError:
                        pass

        # 2) Build structured JSON contract + baseline specs
        vcfg = quest.get("verifier_config") or {}
        go_cands = [c for c in candidates if str(c.get("verdict") or "").upper() == "GO"]
        pending_cands = [c for c in candidates if str(c.get("verdict") or "PENDING").upper() == "PENDING"]
        fail_cands = [c for c in candidates if str(c.get("verdict") or "").upper() in {"NO_EFFECT", "FAIL_CLOSED"}]

        def _cand_brief(c: dict[str, Any]) -> dict[str, Any]:
            ev = c.get("evaluation") or c.get("verifier_result") or {}
            return sanitize_civil_aero_obj({
                "candidate_id": c.get("candidate_id"),
                "name": c.get("name"),
                "round_index": (c.get("provenance") or {}).get("round_index"),
                "trunk_label": (c.get("provenance") or {}).get("trunk_label") or "",
                "verdict": c.get("verdict") or "PENDING",
                "score": c.get("score"),
                "spec": c.get("spec") or {},
                "metrics": ev.get("metrics") or {},
                "failure_reasons": (ev.get("failure_reasons") or [])[:4],
                "hypothesis": str(c.get("hypothesis") or c.get("summary") or "")[:400],
            })

        contract_json_obj = sanitize_civil_aero_obj({
            "schema": "phoenix-bermuda-evidence-bundle/v1",
            "academic_framing": CIVIL_AERO_ACADEMIC_FRAMING,
            "exported_at": _now(),
            "quest_id": quest.get("quest_id"),
            "project_title": quest.get("project_title") or quest.get("title"),
            "day_number": eff_day,
            "target_day_number": next_day,
            "contract_revision": rev,
            "objective": quest.get("objective") or "",
            "hard_constraints": quest.get("hard_constraints") or [],
            "min_margin_pct": float((quest.get("gates") or {}).get("min_margin_pct", vcfg.get("min_margin_pct", 5.0))),
            "verifier_constraints": vcfg.get("constraints") or [],
            "benchmarks": {
                "go_count": len(go_cands),
                "pending_count": len(pending_cands),
                "falsified_count": len(fail_cands),
                "top_go_candidates": [_cand_brief(c) for c in go_cands[:8]],
                "active_pending_branches": [_cand_brief(c) for c in pending_cands[:8]],
                "key_falsified_boundaries": [_cand_brief(c) for c in fail_cands[:8]],
            },
            "stop_directives": (packet.get("json_packet") or {}).get("stop_directives") or [],
            "questions_for_forward_platform": (packet.get("json_packet") or {}).get("questions_for_forward_platform") or [],
            "handoff_manifest_schema": "bermuda-handoff-manifest/v1",
            "companion_files": [
                f"phoenix_day{next_day}_bermuda_steering.md",
                f"phoenix_day{next_day}_bermuda_chat.txt",
                f"phoenix_contract_v{rev}_and_baselines.json",
                "phoenix_candidates_metrics.csv",
                "phoenix_consensus_and_pitfalls.csv",
                *(["atmosphere_envelope_merra2.csv"] if atmo_bytes is not None else []),
            ],
        })
        contract_json_bytes = (json.dumps(contract_json_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

        # 3) Build candidates_metrics.csv (UTF-8-SIG for Excel + pandas direct read)
        metric_keys: list[str] = []
        seen_mk: set[str] = set()
        for c_def in vcfg.get("constraints") or []:
            mk = str(c_def.get("metric") or "").strip()
            if mk and mk not in seen_mk:
                seen_mk.add(mk)
                metric_keys.append(mk)
        for c in candidates:
            ev = c.get("evaluation") or c.get("verifier_result") or {}
            for mk, mv in (ev.get("metrics") or {}).items():
                if mk not in seen_mk and isinstance(mv, (int, float, str, bool)):
                    seen_mk.add(mk)
                    metric_keys.append(mk)
                    if len(metric_keys) >= 16:
                        break

        cand_csv_buf = io.StringIO()
        cand_fields = ["candidate_id", "round_index", "trunk_label", "name", "verdict", "score", *metric_keys, "failure_reasons", "hypothesis"]
        cand_writer = csv.DictWriter(cand_csv_buf, fieldnames=cand_fields)
        cand_writer.writeheader()
        for c in candidates:
            ev = c.get("evaluation") or c.get("verifier_result") or {}
            m_map = ev.get("metrics") or {}
            row = {
                "candidate_id": c.get("candidate_id") or "",
                "round_index": (c.get("provenance") or {}).get("round_index") or "",
                "trunk_label": sanitize_civil_aero_terminology((c.get("provenance") or {}).get("trunk_label") or ""),
                "name": sanitize_civil_aero_terminology(c.get("name") or ""),
                "verdict": c.get("verdict") or "PENDING",
                "score": c.get("score") if c.get("score") is not None else "",
                "failure_reasons": sanitize_civil_aero_terminology(" | ".join((ev.get("failure_reasons") or [])[:3])),
                "hypothesis": sanitize_civil_aero_terminology(" ".join(str(c.get("hypothesis") or c.get("summary") or "").split())[:300]),
            }
            for mk in metric_keys:
                val = m_map.get(mk, "")
                row[mk] = sanitize_civil_aero_terminology(val) if isinstance(val, str) else val
            cand_writer.writerow(row)
        cand_csv_bytes = cand_csv_buf.getvalue().encode("utf-8-sig")

        # 4) Build consensus_and_pitfalls.csv
        mem_csv_buf = io.StringIO()
        mem_fields = ["memory_id", "kind", "title", "tags", "summary"]
        mem_writer = csv.DictWriter(mem_csv_buf, fieldnames=mem_fields)
        mem_writer.writeheader()
        for m in memories:
            mem_writer.writerow({
                "memory_id": m.get("memory_id") or "",
                "kind": m.get("kind") or "finding",
                "title": sanitize_civil_aero_terminology(m.get("title") or ""),
                "tags": ", ".join(sanitize_civil_aero_terminology(str(t)) for t in (m.get("tags") or [])),
                "summary": sanitize_civil_aero_terminology(" ".join(self._memory_body(m).split())[:1200]),
            })
        mem_csv_bytes = mem_csv_buf.getvalue().encode("utf-8-sig")

        # Compute deterministic 6-char alphanumeric bundle ID + local Beijing date (YYYYMMDD)
        # BEFORE injecting the exact ZIP filename into steering.md, chat.txt, and contract JSON.
        base_steering_md = sanitize_civil_aero_terminology(str(packet.get("markdown") or ""))
        base_chat_txt = sanitize_civil_aero_terminology(str(packet.get("bermuda_short_prompt") or ""))
        id_hasher = hashlib.sha256()
        id_hasher.update(base_steering_md.encode("utf-8"))
        id_hasher.update(base_chat_txt.encode("utf-8"))
        id_hasher.update(contract_json_bytes)
        id_hasher.update(cand_csv_bytes)
        id_hasher.update(mem_csv_bytes)
        if atmo_bytes is not None:
            id_hasher.update(atmo_bytes)
        bundle_code = id_hasher.hexdigest()[:6].lower()
        date_cn = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d")
        zip_filename = f"phoenix_day{next_day}_{date_cn}_{bundle_code}.zip"

        # Inject exact ZIP filename & bundle code into contract JSON
        contract_json_obj["bundle_code"] = bundle_code
        contract_json_obj["bundle_date"] = date_cn
        contract_json_obj["bundle_zip_filename"] = zip_filename
        contract_json_bytes = (json.dumps(contract_json_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

        # 5) Enhance Markdown & Short Chat Prompt with explicit complete ZIP filename + companion data manifest
        companion_md_lines = [
            "",
            f"## 配套结构化数据包（`shared/{zip_filename}` · 编号 `{bundle_code}`）",
            f"- **完整交付压缩包**：`shared/{zip_filename}`（已上传至 `shared/`，请 Python 脚本直接解压或读取包内文件，勿再全网搜索消耗 Token）",
            f"- `phoenix_contract_v{rev}_and_baselines.json`：冻结契约 v{rev} 全部硬约束上下界、最小 5% 裕度及最新 GO/PENDING 基准 Spec（`json.load()` 直读）",
            "- `phoenix_candidates_metrics.csv`：全画布历史候选节点指标与裁决总表（`pandas.read_csv()` 直读，避免重算已证伪死路）",
            "- `phoenix_consensus_and_pitfalls.csv`：全部已沉淀共识（#1–#N）与已证伪禁区结构化台账",
        ]
        if atmo_bytes is not None:
            companion_md_lines.append(
                "- `atmosphere_envelope_merra2.csv`：本地 33 份 NASA MERRA-2 实测三维大气包线表（海平面至 24 km + 11 km 插值点：温度 p05/mean/p95、密度、声速、极值风速与 Ma 0.85 动压，请直接读取，严禁联网搜索标准大气表）"
            )
        companion_md_lines.append("")

        steering_md = base_steering_md + "\n" + "\n".join(companion_md_lines)
        # Replace legacy single-md reference in base chat prompt with the actual bundle steering filename inside the dated ZIP
        old_md_name = str(packet.get("filename_md") or "").strip()
        if old_md_name and f"shared/{old_md_name}" in base_chat_txt:
            base_chat_txt = base_chat_txt.replace(
                f"shared/{old_md_name}",
                f"shared/{zip_filename}（内含 phoenix_day{next_day}_bermuda_steering.md）",
            )
        extra_chat = (
            f"\n\n【本次配套交付压缩包（已上传 shared/，请脚本直读省 Token）】\n"
            f"- 完整 ZIP 包名：`shared/{zip_filename}`（日期 `{date_cn}` · 编号 `{bundle_code}`）\n"
            f"- 包内含：`phoenix_day{next_day}_bermuda_steering.md`（完整校正简报）、`phoenix_contract_v{rev}_and_baselines.json`（冻结契约 v{rev} 红线与基准 Spec）、`phoenix_candidates_metrics.csv`、`phoenix_consensus_and_pitfalls.csv`"
            + ("、`atmosphere_envelope_merra2.csv`（NASA MERRA-2 实测大气与极值风场包线表）" if atmo_bytes is not None else "")
            + "\n- 请在任务开头直接读取/解压 `shared/" + zip_filename + "` 中的数据文件开展论证，勿浪费 Token 联网重复搜索。"
        )
        chat_txt = sanitize_civil_aero_terminology(base_chat_txt + extra_chat)

        items: list[dict[str, Any]] = [
            {
                "filename": f"phoenix_day{next_day}_bermuda_steering.md",
                "format": "md",
                "role": "完整次日校正简报",
                "content_bytes": steering_md.encode("utf-8"),
            },
            {
                "filename": f"phoenix_day{next_day}_bermuda_chat.txt",
                "format": "txt",
                "role": "极简主对话引导单",
                "content_bytes": chat_txt.encode("utf-8"),
            },
            {
                "filename": f"phoenix_contract_v{rev}_and_baselines.json",
                "format": "json",
                "role": f"契约 v{rev} 机器红线与基准 Spec",
                "content_bytes": contract_json_bytes,
            },
            {
                "filename": "phoenix_candidates_metrics.csv",
                "format": "csv",
                "role": f"全画布 {len(candidates)} 节点指标对比表",
                "content_bytes": cand_csv_bytes,
            },
            {
                "filename": "phoenix_consensus_and_pitfalls.csv",
                "format": "csv",
                "role": f"共识与禁区结构化台账 ({len(memories)} 条)",
                "content_bytes": mem_csv_bytes,
            },
        ]
        if atmo_bytes is not None:
            items.append({
                "filename": "atmosphere_envelope_merra2.csv",
                "format": "csv",
                "role": "NASA MERRA-2 实测大气与极值风场包线",
                "content_bytes": atmo_bytes,
            })

        bundle_dir: Path | None = None
        if project_root is not None:
            cand_dir = (project_root / "Phoenix_to_Bermuda" / f"Day_{next_day}").resolve()
            if cand_dir.is_relative_to(project_root):
                bundle_dir = cand_dir
        bundle_meta = {
            "zip_filename": zip_filename,
            "bundle_code": bundle_code,
            "bundle_date": date_cn,
            "atmosphere_csv_included": atmo_bytes is not None,
        }
        return items, bundle_dir, bundle_meta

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
        save_to_local_dir: bool = False,
        local_bermuda_dir: str = "",
        include_atmosphere_csv: bool = True,
        include_zip: bool = False,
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
                custom_question=sanitize_civil_aero_terminology(custom_question),
                stop_directives=sanitize_civil_aero_terminology(stop_directives),
                day_number=day_number,
                persist=persist,
                actor=actor,
            )
            if persist:
                conn.commit()

        if save_to_local_dir or include_zip:
            items, bundle_dir, bundle_meta = self._build_exchange_bundle_artifacts(
                quest=quest,
                candidates=candidates,
                memories=memories,
                packet=result,
                local_bermuda_dir=local_bermuda_dir,
                include_atmosphere_csv=include_atmosphere_csv,
            )
            zip_filename = bundle_meta["zip_filename"]
            # Always assemble the dated + 6-char-ID ZIP archive so it lands on disk alongside the files!
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for it in items:
                    zf.writestr(it["filename"], it["content_bytes"])
            zbytes = zbuf.getvalue()

            written_files: list[dict[str, Any]] = []
            saved_dir_str = ""
            zip_local_path = ""
            if save_to_local_dir and bundle_dir is not None:
                bundle_dir.mkdir(parents=True, exist_ok=True)
                saved_dir_str = str(bundle_dir)
                for it in items:
                    fp = (bundle_dir / it["filename"]).resolve()
                    if not fp.is_relative_to(bundle_dir):
                        continue
                    fp.write_bytes(it["content_bytes"])
                    written_files.append({
                        "filename": it["filename"],
                        "format": it["format"],
                        "role": it["role"],
                        "size_bytes": len(it["content_bytes"]),
                        "sha256": hashlib.sha256(it["content_bytes"]).hexdigest()[:12],
                        "local_path": str(fp),
                    })
                zfp = (bundle_dir / zip_filename).resolve()
                if zfp.is_relative_to(bundle_dir):
                    zfp.write_bytes(zbytes)
                    zip_local_path = str(zfp)
            else:
                for it in items:
                    written_files.append({
                        "filename": it["filename"],
                        "format": it["format"],
                        "role": it["role"],
                        "size_bytes": len(it["content_bytes"]),
                        "sha256": hashlib.sha256(it["content_bytes"]).hexdigest()[:12],
                        "local_path": "",
                    })
            result["local_bundle_dir"] = saved_dir_str
            result["bundle_files"] = written_files
            result["atmosphere_csv_included"] = bundle_meta["atmosphere_csv_included"]
            result["bundle_code"] = bundle_meta["bundle_code"]
            result["bundle_date"] = bundle_meta["bundle_date"]
            result["zip_filename"] = zip_filename
            result["zip_size_bytes"] = len(zbytes)
            result["zip_local_path"] = zip_local_path
            # Update markdown & short prompt on response to match the enhanced bundle text (with explicit ZIP name!)
            if items:
                result["markdown"] = items[0]["content_bytes"].decode("utf-8")
                result["bermuda_short_prompt"] = items[1]["content_bytes"].decode("utf-8")
                result["filename_md"] = items[0]["filename"]
            if include_zip:
                result["zip_base64"] = base64.b64encode(zbytes).decode("ascii")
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
    def _memory_body(mem: dict[str, Any]) -> str:
        return str(mem.get("summary") or mem.get("content") or "").strip()

    @staticmethod
    def _extract_bermuda_manifest_and_refs(
        sources: list[tuple[str, str]],
        *,
        default_node: str = "N4",
    ) -> dict[str, Any]:
        """Extract structured HANDOFF_MANIFEST entries, /workspace/... paths, and #N consensus refs."""
        manifest_entries: dict[str, dict[str, Any]] = {}
        manifest_found = False
        manifest_meta: dict[str, Any] = {}
        consensus_refs: set[int] = set()
        status_refs: set[str] = set()

        def _norm_ws_path(raw_path: str, node_hint: str) -> tuple[str, str]:
            p = str(raw_path or "").strip().strip("`'\"),.;:）】》")
            p = p.replace("\\", "/")
            if p.startswith("/workspace/"):
                rel = p[len("/workspace/"):].lstrip("/")
            elif p.startswith("workspace/"):
                rel = p[len("workspace/"):].lstrip("/")
            elif p.startswith("nodes/") or p.startswith("shared/") or p.startswith("reports/"):
                rel = p.lstrip("/")
            elif p.startswith("agents/"):
                rel = f"nodes/{node_hint}/{p.lstrip('/')}"
            else:
                rel = p.lstrip("/")
            return f"/workspace/{rel}", rel

        def _register_file(raw_path: str, *, priority: str, role: str, source_ref: str, change: str = "", node_hint: str = "N4") -> None:
            raw_clean = str(raw_path or "").strip().strip("`'\"),.;:）】》")
            if not raw_clean or len(raw_clean) < 5:
                return
            # Expand Bermuda '+' shorthand like /workspace/nodes/N4/agents/N4.s3/fanno_model.py+results.md+grid_results.csv
            expanded: list[str] = []
            if "+" in raw_clean and "/" in raw_clean:
                parent_dir, tail = raw_clean.rsplit("/", 1)
                parts = [seg.strip() for seg in tail.split("+") if seg.strip()]
                if len(parts) > 1 and all("." in seg for seg in parts):
                    expanded = [f"{parent_dir}/{seg}" for seg in parts]
            if not expanded:
                expanded = [raw_clean]

            for item_p in expanded:
                full_p, rel_p = _norm_ws_path(item_p, node_hint)
                # Infer priority if auto
                eff_prio = priority
                if eff_prio not in {"required", "optional"}:
                    low = rel_p.lower()
                    is_core = (
                        bool(re.search(r"/(stage\d+_report|report|conclusion|phoenix_spec|handoff_manifest)[^/]*\.(md|json)$", "/" + low))
                        and "/agents/" not in ("/" + low)
                    )
                    eff_prio = "required" if is_core else "optional"
                prev = manifest_entries.get(rel_p)
                if prev is None:
                    manifest_entries[rel_p] = {
                        "path": full_p,
                        "rel_path": rel_p,
                        "filename": rel_p.rstrip("/").rsplit("/", 1)[-1] if "/" in rel_p else rel_p,
                        "is_dir": full_p.endswith("/"),
                        "priority": eff_prio,
                        "change": change,
                        "role": role,
                        "source_ref": source_ref,
                    }
                else:
                    if eff_prio == "required":
                        prev["priority"] = "required"
                    if role and not prev.get("role"):
                        prev["role"] = role
                    if change and not prev.get("change"):
                        prev["change"] = change
                    if source_ref and source_ref not in str(prev.get("source_ref") or ""):
                        prev["source_ref"] = f"{prev['source_ref']}, {source_ref}"[:80]

        for src_label, text in sources:
            if not text or not text.strip():
                continue
            # Detect node hint from text (prefer N4 / latest N\d+)
            m_nodes = re.findall(r"\b(N\d+)\b", f"{src_label} {text[:400]}")
            node_hint = m_nodes[-1] if m_nodes else default_node

            # 1) Check for explicit bermuda-handoff-manifest/v1 JSON block
            for block in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE):
                if "bermuda-handoff-manifest" not in block:
                    continue
                try:
                    mobj = json.loads(block)
                except ValueError:
                    continue
                if isinstance(mobj, dict) and "bermuda-handoff-manifest" in str(mobj.get("schema") or ""):
                    manifest_found = True
                    m_node = str(mobj.get("node_id") or node_hint)
                    manifest_meta = {
                        "day": mobj.get("day"),
                        "node_id": m_node,
                        "top_report_updated": mobj.get("top_report_updated"),
                        "new_status_reports": mobj.get("new_status_reports") or [],
                        "new_consensus_ids": mobj.get("new_consensus_ids") or [],
                        "depends_on_consensus": mobj.get("depends_on_consensus") or [],
                    }
                    for cid in list(mobj.get("new_consensus_ids") or []) + list(mobj.get("depends_on_consensus") or []):
                        m_c = re.search(r"(\d{1,2})", str(cid))
                        if m_c:
                            consensus_refs.add(int(m_c.group(1)))
                    for sr in mobj.get("new_status_reports") or []:
                        if str(sr).strip():
                            status_refs.add(str(sr).strip())
                    for fitem in mobj.get("files") or []:
                        if isinstance(fitem, dict) and fitem.get("path"):
                            _register_file(
                                str(fitem["path"]),
                                priority=str(fitem.get("priority") or "optional").lower(),
                                role=str(fitem.get("role") or ""),
                                change=str(fitem.get("change") or ""),
                                source_ref="HANDOFF_MANIFEST",
                                node_hint=m_node,
                            )

            # 2) Extract consensus #N references
            for m_num in re.findall(r"(?<![A-Za-z0-9_])#(\d{1,2})(?!\d)", text):
                n = int(m_num)
                if 1 <= n <= 99:
                    consensus_refs.add(n)

            # 3) Extract status S\d+ references
            for m_st in re.findall(r"(?<![A-Za-z0-9])(S[1-9]\d?)(?![A-Za-z0-9])", text):
                status_refs.add(m_st)

            # 4) Extract /workspace/... and agents/N... paths
            for m_path in re.findall(
                r"(?:/workspace/[A-Za-z0-9_./\-+]+|(?<![A-Za-z0-9_/])nodes/N\d+/[A-Za-z0-9_./\-+]+|(?<![A-Za-z0-9_/])agents/N\d+\.s\d+/[A-Za-z0-9_./\-+]*)",
                text,
            ):
                _register_file(m_path, priority="auto", role="", source_ref=src_label, node_hint=node_hint)

        # Sort files: required first, then missing/directories last, alphabetically
        files_sorted = sorted(
            manifest_entries.values(),
            key=lambda x: (0 if x["priority"] == "required" else 1, 1 if x["is_dir"] else 0, x["rel_path"]),
        )
        return {
            "manifest_found": manifest_found,
            "manifest_meta": manifest_meta,
            "files": files_sorted,
            "consensus_refs": sorted(consensus_refs),
            "status_refs": sorted(status_refs, key=lambda s: int(s[1:]) if s[1:].isdigit() else 999),
        }

    def _resolve_local_bermuda_dir(self, quest: dict[str, Any], explicit_dir: str = "") -> Path | None:
        raw = str(explicit_dir or "").strip()
        if raw:
            p = Path(raw).expanduser()
            if p.exists() and p.is_dir():
                resolved = p.resolve()
                # Guard: if user accidentally pointed the mirror path to Bermuda/temp or Bermuda/workspace,
                # automatically normalize back to the parent Bermuda root so recursive temp/ scanning works!
                if resolved.name.lower() in {"temp", "workspace", "manifests", "共识池"}:
                    parent = resolved.parent
                    if parent != resolved and (
                        parent.name.lower() == "bermuda"
                        or (parent / "workspace").is_dir()
                        or (parent / "共识池").is_dir()
                    ):
                        return parent
                return resolved
            return None
        # Sensible project default for the jet-skin workspace if present locally
        title_blob = f"{quest.get('project_title') or ''} {quest.get('title') or ''}"
        if quest.get("quest_id") == "qst_e5e9a8c495b94525b7f39808e460fcc7" or "射流蒙皮" in title_blob:
            cand = Path(r"D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Bermuda")
            if cand.exists() and cand.is_dir():
                return cand.resolve()
        return None

    @staticmethod
    def _infer_temp_subpath_rel(rel_from_temp: str) -> tuple[str, str] | None:
        """Infer canonical workspace relative path from ANY nesting depth inside temp/."""
        norm = str(rel_from_temp or "").strip().replace("\\", "/").lstrip("/")
        if not norm or "/" not in norm:
            return None
        # 1) Any nested workspace/nodes/... or nodes/... or shared/... or reports/...
        m_ws = re.search(r"(?:^|/)(?:workspace/)?(?P<full>(?:nodes|shared|reports)/.+)$", norm)
        if m_ws:
            return m_ws.group("full").lstrip("/"), "nested_workspace_path"
        # 2) Any nested agent folder like N4.s10/design_A.md or Day5/N4.s12/reuse/valve_flow.py
        m_ag = re.search(r"(?:^|/)(?P<agent>N\d+\.s\d+)/(?P<rest>.+)$", norm)
        if m_ag:
            ag = m_ag.group("agent")
            rest = m_ag.group("rest").lstrip("/")
            node_id = ag.split(".", 1)[0]
            return f"nodes/{node_id}/agents/{ag}/{rest}", f"agent_folder({ag})"
        # 3) Any nested node folder like N2/agents/N2.s20/cmu.md or batch1/N4/stage2_report.md
        m_nd = re.search(r"(?:^|/)(?P<node>N\d+)/(?P<rest>.+)$", norm)
        if m_nd:
            nd = m_nd.group("node")
            rest = m_nd.group("rest").lstrip("/")
            return f"nodes/{nd}/{rest}", f"node_folder({nd})"
        return None

    @staticmethod
    def _build_exchange_ai_review_prompt(
        *,
        quest: dict[str, Any],
        day_number: int,
        candidates: list[dict[str, Any]],
        memories: list[dict[str, Any]],
        checkpoints: list[dict[str, Any]],
        focus_candidate: dict[str, Any] | None,
        pending_branches: list[dict[str, Any]],
        draft_text: str,
        draft_consensus: list[dict[str, Any]],
        draft_filenames: list[str],
        local_workspace_docs: list[dict[str, Any]],
        extra_instruction: str,
    ) -> tuple[str, dict[str, Any]]:
        rev = quest.get("revision") or 1
        title = quest.get("title") or quest.get("project_title") or "未命名课题"
        objective = str(quest.get("objective") or "").strip()
        hard_constraints = [str(x).strip() for x in (quest.get("hard_constraints") or []) if str(x).strip()]
        vcfg = quest.get("verifier_config") or {}
        v_constraints = [c for c in (vcfg.get("constraints") or []) if isinstance(c, dict)]
        min_margin = float((quest.get("gates") or {}).get("min_margin_pct", vcfg.get("min_margin_pct", 5.0)))

        lines: list[str] = [
            "你是 Phoenix Research Studio 的资深跨学科红队审稿与民用航空流体力学/工程首席架构师。",
            CIVIL_AERO_ACADEMIC_FRAMING,
            "请深度审阅以下外部科研平台（如阿里百慕大）的阶段性产出、共识条目、本地镜像报告与数学推导，",
            f"执行严格红队核验，并直接起草面向 Day {day_number + 1} 的高质量「STOP 剪枝令」与「TARGET 次日推进靶点」指导包。",
            "",
            "【审核与推进铁律（必须同时满足严谨性与推进力）】",
            "1. 零盲信红队核验：优先检查量纲一致、能量/动量/质量守恒、隐含假设、工艺容差裕度、面积/半展口径与待机能耗，严格区分「降阶模型数值预测」与「CFD/台架实测」。",
            "2. 禁止“纯审计官瘫痪”：严禁建议“新增仿真 0%、暂停全部构型推进仅做台账核对”！必须清晰区分：① 已通过确定性验真的成果（明确验收）与 ② 真正卡脖子的物理/工程缺口（定向收口），确保次日算力高效向前推进。",
            "3. 必带科学家已立项新分支：若下文第六B节列出了科学家在画布上预先立项的待推进分支（如 G.5a / G.5b），除非已被数学严格证伪，否则必须在 `target_question` 中明确安排其立项或同口径定量 PK！",
            "4. 节省 Token 与标准交付：STOP 剪枝令果断封存已证伪/越界路线；TARGET 按 TARGET 1/2/3 写明算力占比、必填 JSON spec 字段，并提醒百慕大直接读取随包附带的 `shared/*.json` 与 `shared/*.csv` 数据文件（含 NASA MERRA-2 实测大气表）避免联网搜数，且在结尾输出全量 `HANDOFF_MANIFEST` 路径清单。",
            "5. 纯民用气动工程措辞约束：全篇严格使用民用/通用航空流体力学与气动减阻表述，严禁使用或虚构任何非民用/敏感应用描述。",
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
                f"- 摘要：{str(focus_candidate.get('hypothesis') or focus_candidate.get('summary') or '')[:900]}",
            ])

        if candidates:
            lines.extend(["", "## 三、画布最新候选验真快照（Top 10）"])
            for c in candidates[:10]:
                vr = c.get("evaluation") or c.get("verifier_result") or {}
                fails = "; ".join((vr.get("failure_reasons") or [])[:2])
                r_idx = (c.get("provenance") or {}).get("round_index")
                r_tag = f"R{r_idx} · " if r_idx else ""
                lines.append(
                    f"- [{r_tag}{c.get('verdict') or 'PENDING'} · {c.get('score', 0)}] {str(c.get('name') or '')[:100]}"
                    + (f" | 拦截/问题：{fails[:200]}" if fails else "")
                )

        # Fix memory body lookup (summary OR content) and remove brutal 220-char truncation on recent memories!
        pitfall_kinds = {"pitfall", "failure", "falsified", "dead_end", "anti_pattern"}
        pitfalls = [m for m in memories if str(m.get("kind") or "").lower() in pitfall_kinds]
        cons_mems = [m for m in memories if m not in pitfalls]

        consensus_full_count = 0
        truncated_recent = 0

        if pitfalls:
            lines.extend(["", "## 四、已证伪禁区 / 历史避坑（最新 4 条详版 + 历史摘要）"])
            for idx, m in enumerate(pitfalls[:10]):
                body = StudioService._memory_body(m)
                cap = 1400 if idx < 4 else 320
                if idx < 4 and len(body) > cap:
                    truncated_recent += 1
                lines.append(f"- × {str(m.get('title') or m.get('memory_key') or '')[:120]}\n  {body[:cap]}")

        if cons_mems:
            lines.extend(["", "## 五、已沉淀共识与知识卡（最新 6 条完整保留，严禁丢数）"])
            for idx, m in enumerate(cons_mems[:14]):
                body = StudioService._memory_body(m)
                cap = 2600 if idx < 6 else 360
                if idx < 6:
                    if len(body) <= cap:
                        consensus_full_count += 1
                    else:
                        truncated_recent += 1
                lines.append(f"- ✓ {str(m.get('title') or m.get('memory_key') or '')[:140]}\n  {body[:cap]}")

        lines.extend(["", f"## 六、本轮待审阅的外部产出（Day {day_number}）"])
        budget_chars = 24000
        used_chars = 0

        if draft_consensus:
            lines.append(f"### 6.1 暂存共识池条目（{len(draft_consensus)} 条）")
            for idx, item in enumerate(draft_consensus[:20], 1):
                tag = str(item.get("tag") or f"#{idx}").strip()
                ctitle = str(item.get("title") or "").strip()
                ctype = str(item.get("card_type") or "").strip()
                body = str(item.get("text") or "").strip()[:2200]
                block = f"- {tag} [{ctype or '共识'}] {ctitle}\n  {body}"
                if used_chars + len(block) > budget_chars:
                    break
                lines.append(block)
                used_chars += len(block)

        if draft_text.strip():
            rem = max(1600, min(9000, budget_chars - used_chars))
            fnames = ", ".join(draft_filenames[:8]) if draft_filenames else "粘贴文本"
            lines.append(f"### 6.2 暂存报告 / 上传文件正文（{fnames}）")
            snippet = draft_text.strip()[:rem]
            lines.append(snippet)
            used_chars += len(snippet)

        if local_workspace_docs:
            lines.append(f"### 6.3 自动挂载的本地 Bermuda 镜像必下文件（{len(local_workspace_docs)} 份）")
            for doc in local_workspace_docs[:4]:
                rem = budget_chars - used_chars
                if rem < 500:
                    break
                excerpt = str(doc.get("text") or "").strip()[: min(4000, rem)]
                block = f"#### 本地镜像：{doc['rel_path']}\n{excerpt}"
                lines.append(block)
                used_chars += len(block)

        if checkpoints:
            lines.append(f"### 6.4 互证台账已入库记录（{len(checkpoints)} 条）")
            for cp in checkpoints[:6]:
                rem = budget_chars - used_chars
                if rem < 400:
                    break
                cp_title = str(cp.get("title") or cp.get("checkpoint_id") or "")
                cp_day = cp.get("day_number") or day_number
                cp_verdict = cp.get("verdict_state") or "PENDING"
                claims = [str(x).strip() for x in (cp.get("claims") or [])[:6] if str(x).strip()]
                eqs = [str(e.get("latex") or "").strip() for e in (cp.get("equations") or [])[:6] if isinstance(e, dict) and str(e.get("latex") or "").strip()]
                raw_excerpt = str(cp.get("content") or cp.get("summary") or "").strip()[: min(4500, rem)]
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

        if pending_branches:
            lines.extend(["", "## 六B、科学家已立项待推进的新分支（次日 TARGET 必含项）"])
            for pb in pending_branches[:6]:
                pb_hyp = str(pb.get("hypothesis") or pb.get("summary") or "").strip()[:600]
                lines.append(f"- [R{pb.get('round_index', '?')} · PENDING] {pb.get('name')}：{pb_hyp}")

        if extra_instruction.strip():
            lines.extend(["", "## 七、科学家特别关注的审核重点", extra_instruction.strip()])

        lines.extend([
            "",
            "## 八、严格输出格式（必须输出单个 ```json ... ``` 代码块）",
            "请只输出严格合法的 JSON（用 ```json ... ``` 包裹），字段定义如下：",
            "```json",
            "{",
            '  "executive_summary": "2-4句精炼总评：明确区分①已通过契约验收的里程碑、②最核心的红队物理/工程缺口、③明日明确推进主线",',
            '  "consensus_comprehension": [',
            '    {"tag": "#18", "title": "共识短标题", "meaning": "第一性原理物理/逻辑实质解读", "trust_level": "verified|conditional|disputed|falsified", "evidence_note": "适用条件或边界约束"}',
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
            f'  "target_question": "面向 Day {day_number + 1} 的完整清晰 TARGET 推进指令（严格按 TARGET 1 / TARGET 2 / TARGET 3 分配算力占比，既包含遗留缺口收口又包含第六B节待推进新分支，要求交付契约全部必填 JSON spec 与全量 HANDOFF_MANIFEST）",',
            '  "suggested_focus_title": "建议明日聚焦的主干方向标题"',
            "}",
            "```",
        ])
        prompt = sanitize_civil_aero_terminology("\n".join(lines))
        meta = {
            "prompt_chars": len(prompt),
            "consensus_full_count": consensus_full_count,
            "consensus_total": len(cons_mems),
            "truncated_recent_consensus": truncated_recent,
            "local_files_auto_loaded": [d["rel_path"] for d in local_workspace_docs],
        }
        return prompt, meta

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

    def _prepare_exchange_review_bundle(
        self,
        quest_id: str,
        *,
        day_number: int = 1,
        scope: str = "both",
        checkpoint_ids: list[str] | None = None,
        candidate_id: str | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
        extra_instruction: str = "",
        local_bermuda_dir: str = "",
        include_pending_branches: bool = True,
        include_local_workspace_files: bool = True,
        allow_empty: bool = False,
    ) -> dict[str, Any]:
        """Shared Pre-Flight readiness + context bundle builder used by BOTH the Readiness Radar
        and actual multi-model AI red-team invocation (zero divergence between preview and dispatch)."""
        detail = self.get_quest_detail(quest_id)
        quest = detail["quest"]
        candidates = detail["candidates"]
        memories = detail["memories"]
        eff_day = max(1, int(day_number or 1))
        eff_scope = scope if scope in {"ledger", "draft", "both"} else "both"

        with self.store._connection() as conn:
            _ensure_schema(conn)
            all_checkpoints = list_exchange_checkpoints(conn, quest_id, limit=80)

        inbound_all = [cp for cp in all_checkpoints if cp.get("direction") == "FORWARD_DERIVATION_IN"]
        day_hits = [cp for cp in inbound_all if int(cp.get("day_number") or 0) == eff_day]
        day_fallback_used = False
        selected_checkpoints: list[dict[str, Any]] = []
        if checkpoint_ids:
            wanted = {str(x).strip() for x in checkpoint_ids if str(x).strip()}
            selected_checkpoints = [cp for cp in all_checkpoints if cp.get("checkpoint_id") in wanted]
        elif eff_scope in {"ledger", "both"}:
            if day_hits:
                selected_checkpoints = day_hits
            elif inbound_all:
                selected_checkpoints = inbound_all[:3]
                day_fallback_used = True

        draft_text = ""
        draft_filenames: list[str] = []
        draft_file_hashes: list[dict[str, str]] = []
        draft_consensus = [
            it for it in (consensus_items or [])
            if isinstance(it, dict) and (str(it.get("text") or "").strip() or str(it.get("title") or "").strip())
        ]
        if eff_scope in {"draft", "both"} and (files or str(raw_text or "").strip() or draft_consensus):
            merged_text, _eqs, _tbls, _props, attachments, _decoded = self._decode_uploaded_batch(
                files or [],
                raw_text=str(raw_text or ""),
                consensus_items=draft_consensus,
            )
            draft_text = merged_text
            draft_filenames = [str(a.get("filename") or "") for a in attachments if a.get("filename")]
            for a in attachments:
                asha = str(a.get("file_sha256") or a.get("sha256") or "").strip()
                if a.get("filename") and asha:
                    draft_file_hashes.append({"filename": str(a["filename"]), "sha256": asha})

        # ── 1) SHA-256 Duplicate Old-File Detector ──
        prior_sha_map: dict[str, dict[str, Any]] = {}
        for cp in inbound_all:
            cp_sha = str(cp.get("content_sha256") or "").strip()
            cp_day = int(cp.get("day_number") or 0)
            if cp_sha and cp_day < eff_day and cp_sha not in prior_sha_map:
                prior_sha_map[cp_sha] = {"checkpoint_id": cp.get("checkpoint_id"), "day": cp_day, "title": cp.get("title") or ""}
            for att in cp.get("attachments") or []:
                asha = str(att.get("file_sha256") or att.get("sha256") or "").strip()
                if asha and cp_day < eff_day and asha not in prior_sha_map:
                    prior_sha_map[asha] = {"checkpoint_id": cp.get("checkpoint_id"), "day": cp_day, "title": att.get("filename") or cp.get("title") or ""}

        duplicate_alerts: list[dict[str, Any]] = []
        for item in draft_file_hashes:
            hit = prior_sha_map.get(item["sha256"])
            if hit:
                duplicate_alerts.append({
                    "filename": item["filename"],
                    "sha256": item["sha256"][:12],
                    "matches_day": hit["day"],
                    "matches_title": hit["title"],
                    "message": f"上传文件 `{item['filename']}` 与 Day {hit['day']} 已入库的「{hit['title'][:40]}」字节 100% 相同（SHA {item['sha256'][:10]}），可能未从 Bermuda 导出最新文件！",
                })
        # Also detect duplicate between selected checkpoints and earlier checkpoints
        seen_cp_shas: dict[str, dict[str, Any]] = {}
        for cp in sorted(inbound_all, key=lambda x: (int(x.get("day_number") or 0), str(x.get("created_at") or ""))):
            csha = str(cp.get("content_sha256") or "").strip()
            if not csha:
                continue
            if csha in seen_cp_shas and cp in selected_checkpoints:
                prev = seen_cp_shas[csha]
                duplicate_alerts.append({
                    "filename": str(cp.get("title") or cp.get("checkpoint_id")),
                    "sha256": csha[:12],
                    "matches_day": prev["day"],
                    "matches_title": prev["title"],
                    "message": f"台账记录「{str(cp.get('title') or '')[:36]}」与 Day {prev['day']} 记录字节完全一致，已标注防重复审阅。",
                })
            else:
                seen_cp_shas[csha] = {"day": int(cp.get("day_number") or 0), "title": str(cp.get("title") or "")}

        # ── 2) Resolve Local Bermuda Mirror Directory (Read-Only) ──
        local_dir = self._resolve_local_bermuda_dir(quest, local_bermuda_dir)

        # Collect text sources for Bermuda HANDOFF_MANIFEST & /workspace/ path scanning
        scan_sources: list[tuple[str, str]] = []
        if draft_text.strip():
            scan_sources.append(("当前暂存", draft_text))
        for dc in draft_consensus:
            scan_sources.append((str(dc.get("tag") or "暂存共识"), f"{dc.get('title') or ''}\n{dc.get('text') or ''}"))
        for cp in selected_checkpoints:
            scan_sources.append((f"Day {cp.get('day_number') or eff_day} 台账", f"{cp.get('title') or ''}\n{cp.get('content') or cp.get('summary') or ''}"))
        # Also scan latest 12 stored consensus memories, local manifests/*.json, and latest 6 local 共识池/*.md files
        for m in memories[:12]:
            m_title = str(m.get("title") or "")
            m_tag_m = re.match(r"^(#\d{1,2})\b", m_title.strip())
            lbl = m_tag_m.group(1) if m_tag_m else m_title[:18]
            scan_sources.append((lbl, f"{m_title}\n{self._memory_body(m)}"))
        if local_dir is not None:
            mdir = local_dir / "manifests"
            if mdir.exists() and mdir.is_dir():
                for mf in sorted(mdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:2]:
                    try:
                        scan_sources.insert(0, (mf.name, f"```json\n{mf.read_text(encoding='utf-8', errors='replace')}\n```"))
                    except OSError:
                        pass
            pool_dir = local_dir / "共识池"
            if pool_dir.exists() and pool_dir.is_dir():
                pool_files = sorted(
                    [pf for pf in pool_dir.glob("*.md") if pf.is_file()],
                    key=lambda x: int(re.match(r"^#(\d{1,2})\b", x.name.strip()).group(1)) if re.match(r"^#(\d{1,2})\b", x.name.strip()) else 0,
                    reverse=True,
                )[:6]
                for pf in pool_files:
                    try:
                        m_pt = re.match(r"^(#\d{1,2})\b", pf.name.strip())
                        plbl = m_pt.group(1) if m_pt else pf.name[:16]
                        scan_sources.append((plbl, pf.read_text(encoding="utf-8", errors="replace")[:8000]))
                    except OSError:
                        pass

        extracted = self._extract_bermuda_manifest_and_refs(scan_sources)

        # ── 3) Match Manifest / Referenced /workspace/... Files Against Local Mirror & Uploads ──
        uploaded_name_set = {Path(fn).name.lower() for fn in draft_filenames}
        for cp in selected_checkpoints:
            for att in cp.get("attachments") or []:
                if att.get("filename"):
                    uploaded_name_set.add(Path(str(att["filename"])).name.lower())

        # Pre-scan Bermuda/temp recursively across ALL directory levels so readiness-check accurately
        # recognizes files already staged inside temp/ subfolders (status = "staged_temp")!
        temp_files_list: list[Path] = []
        temp_ignored_cache_count = 0
        temp_dir_str = ""
        temp_staged_ws_map: dict[str, str] = {}
        temp_staged_unique_names: dict[str, str] = {}
        if local_dir is not None:
            tdir = (local_dir / "temp").resolve()
            if tdir.is_relative_to(local_dir):
                temp_dir_str = str(tdir)
                if tdir.exists() and tdir.is_dir():
                    temp_files_list, temp_ignored_cache_count = self._list_bermuda_temp_files_with_stats(tdir)
                    for tf in temp_files_list:
                        rel_t = tf.relative_to(tdir).as_posix()
                        inferred = self._infer_temp_subpath_rel(rel_t)
                        if inferred is not None:
                            temp_staged_ws_map[inferred[0]] = rel_t
                        cname_low = self._strip_browser_dup_suffix(tf.name).lower()
                        if cname_low not in temp_staged_unique_names:
                            temp_staged_unique_names[cname_low] = rel_t

        ambiguous_names = {"results.md", "results.json", "summary.md", "notes.md", "output.txt", "run.log"}
        manifest_files: list[dict[str, Any]] = []
        local_workspace_docs: list[dict[str, Any]] = []
        for fentry in extracted["files"]:
            rel_p = fentry["rel_path"]
            fname_low = fentry["filename"].lower()
            status = "missing"
            local_match: Path | None = None
            local_size = 0
            staged_temp_rel = ""

            if local_dir is not None:
                cands = [
                    local_dir / "workspace" / rel_p,
                    local_dir / rel_p,
                ]
                if "manifest" in fname_low:
                    cands.append(local_dir / "manifests" / fentry["filename"])
                for cand_p in cands:
                    try:
                        resolved = cand_p.resolve()
                        if not resolved.is_relative_to(local_dir):
                            continue
                    except (OSError, ValueError):
                        continue
                    if fentry["is_dir"]:
                        if resolved.exists() and resolved.is_dir() and any(resolved.iterdir()):
                            local_match = resolved
                            status = "ready_local"
                            break
                    elif resolved.exists() and resolved.is_file():
                        local_match = resolved
                        local_size = resolved.stat().st_size
                        status = "ready_local"
                        break

            if status == "missing" and not fentry["is_dir"] and fname_low not in ambiguous_names and fname_low in uploaded_name_set:
                status = "ready_uploaded"

            # Check if file/dir is already staged inside Bermuda/temp/ at ANY directory depth!
            if status == "missing" and temp_files_list:
                if fentry["is_dir"]:
                    dir_prefix = rel_p.rstrip("/") + "/"
                    hit_ws = next((k for k in temp_staged_ws_map if k.startswith(dir_prefix)), "")
                    if hit_ws:
                        status = "staged_temp"
                        staged_temp_rel = temp_staged_ws_map[hit_ws]
                else:
                    if rel_p in temp_staged_ws_map:
                        status = "staged_temp"
                        staged_temp_rel = temp_staged_ws_map[rel_p]
                    elif fname_low not in ambiguous_names and fname_low in temp_staged_unique_names:
                        status = "staged_temp"
                        staged_temp_rel = temp_staged_unique_names[fname_low]

            # Auto-load required local text/json files into model context if enabled
            if (
                include_local_workspace_files
                and status == "ready_local"
                and local_match is not None
                and not fentry["is_dir"]
                and fentry["priority"] == "required"
                and local_match.suffix.lower() in {".md", ".json", ".txt", ".csv"}
                and len(local_workspace_docs) < 4
            ):
                try:
                    txt = local_match.read_text(encoding="utf-8", errors="replace")[:5000]
                    if txt.strip():
                        local_workspace_docs.append({"rel_path": rel_p, "text": txt, "size_bytes": local_size})
                except OSError:
                    pass

            manifest_files.append({
                **fentry,
                "status": status,
                "local_path": str(local_match) if local_match is not None else "",
                "staged_temp_path": staged_temp_rel,
                "local_size_bytes": local_size,
            })

        # ── 4) Consensus #N Dependency Chain Completeness Check ──
        phoenix_consensus_nums: set[int] = set()
        for m in memories:
            t_str = str(m.get("title") or "").strip()
            m_head = re.match(r"^#(\d{1,2})\b", t_str)
            if m_head:
                phoenix_consensus_nums.add(int(m_head.group(1)))
            for tg in m.get("tags") or []:
                m_tg = re.match(r"^#?(\d{1,2})$", str(tg).strip())
                if m_tg:
                    phoenix_consensus_nums.add(int(m_tg.group(1)))
        for dc in draft_consensus:
            m_dc = re.search(r"(\d{1,2})", str(dc.get("tag") or ""))
            if m_dc:
                phoenix_consensus_nums.add(int(m_dc.group(1)))

        local_pool_nums: dict[int, str] = {}
        if local_dir is not None:
            pool_dir = local_dir / "共识池"
            if pool_dir.exists() and pool_dir.is_dir():
                for pf in pool_dir.iterdir():
                    if pf.is_file():
                        m_pf = re.match(r"^#(\d{1,2})\b", pf.name.strip())
                        if m_pf:
                            local_pool_nums[int(m_pf.group(1))] = pf.name

        missing_consensus: list[dict[str, Any]] = []
        for n in extracted["consensus_refs"]:
            if n not in phoenix_consensus_nums:
                if n in local_pool_nums:
                    missing_consensus.append({
                        "tag": f"#{n}",
                        "status": "local_only_not_imported",
                        "local_filename": local_pool_nums[n],
                        "hint": f"已在本地 共识池\\{local_pool_nums[n]} 中，尚未导入 Phoenix 共识池",
                    })
                else:
                    missing_consensus.append({
                        "tag": f"#{n}",
                        "status": "missing_from_bermuda",
                        "local_filename": "",
                        "hint": f"被正文引用但未在 Phoenix 与本地 共识池\\ 中找到，请从 Bermuda 共识池下载 #{n}",
                    })

        # ── 5) Focus Node Staleness & Pending Scientist Branches ──
        def _cand_round(c: dict[str, Any]) -> int:
            return max(1, int((c.get("provenance") or {}).get("round_index") or 1))

        max_round = max((_cand_round(c) for c in candidates), default=1)
        focus_candidate = next((c for c in candidates if c.get("candidate_id") == candidate_id), None) if candidate_id else None
        # Recommend latest GO or highest-round living candidate
        living_cands = [c for c in candidates if str(c.get("verdict") or "").upper() not in {"NO_EFFECT", "FAIL_CLOSED"}]
        rec_sorted = sorted(
            living_cands or candidates,
            key=lambda c: (
                1 if str(c.get("verdict") or "").upper() == "GO" and _cand_round(c) >= max_round - 1 else 0,
                _cand_round(c),
                float(c.get("score") or 0.0),
            ),
            reverse=True,
        )
        recommended_focus = None
        if rec_sorted:
            top_c = rec_sorted[0]
            recommended_focus = {
                "candidate_id": top_c.get("candidate_id"),
                "name": top_c.get("name"),
                "verdict": top_c.get("verdict") or "PENDING",
                "round_index": _cand_round(top_c),
            }
        focus_is_stale = bool(
            focus_candidate
            and recommended_focus
            and (_cand_round(focus_candidate) <= max_round - 2)
        )

        # Queued PENDING frontier branches (e.g., G.5a / G.5b)
        pending_branches: list[dict[str, Any]] = []
        if include_pending_branches:
            pending_sorted = sorted(
                [c for c in candidates if str(c.get("verdict") or "PENDING").upper() == "PENDING"],
                key=lambda c: (_cand_round(c), str(c.get("created_at") or "")),
                reverse=True,
            )
            for pc in pending_sorted[:6]:
                if _cand_round(pc) >= max(2, max_round - 1):
                    pending_branches.append({
                        "candidate_id": pc.get("candidate_id"),
                        "name": pc.get("name"),
                        "round_index": _cand_round(pc),
                        "hypothesis": str(pc.get("hypothesis") or pc.get("summary") or "")[:600],
                    })

        has_any_material = bool(selected_checkpoints or draft_text.strip() or draft_consensus or local_workspace_docs)
        if not has_any_material and not allow_empty:
            raise _err(
                "empty_review_context",
                "当前没有可供模型审阅的材料：请先在左侧拖入报告/共识文件，或切换至已有入库记录的 Day 轮次。",
                422,
            )

        prompt, prompt_meta = self._build_exchange_ai_review_prompt(
            quest=quest,
            day_number=eff_day,
            candidates=candidates,
            memories=memories,
            checkpoints=selected_checkpoints,
            focus_candidate=focus_candidate,
            pending_branches=pending_branches,
            draft_text=draft_text,
            draft_consensus=draft_consensus,
            draft_filenames=draft_filenames,
            local_workspace_docs=local_workspace_docs,
            extra_instruction=str(extra_instruction or ""),
        )

        # ── 6) Synthesize 5-Check Pre-Flight Traffic Light ──
        ready_statuses = {"ready_local", "ready_uploaded"}
        req_files = [f for f in manifest_files if f["priority"] == "required"]
        req_missing = [f for f in req_files if f["status"] not in ready_statuses]
        req_staged = [f for f in req_files if f["status"] == "staged_temp"]
        opt_files = [f for f in manifest_files if f["priority"] != "required"]
        opt_ready = [f for f in opt_files if f["status"] in ready_statuses]
        opt_staged = [f for f in opt_files if f["status"] == "staged_temp"]
        staged_in_temp_count = len(req_staged) + len(opt_staged)

        checks: list[dict[str, Any]] = []
        # Check A: Duplicate SHA-256
        if duplicate_alerts:
            checks.append({
                "id": "duplicate_sha",
                "severity": "blocker",
                "title": f"重复旧文档拦截（{len(duplicate_alerts)} 处）",
                "detail": duplicate_alerts[0]["message"],
            })
        else:
            checks.append({
                "id": "duplicate_sha",
                "severity": "ok",
                "title": "无重复旧版文档",
                "detail": "SHA-256 校验通过，未混入前几日相同旧报告。",
            })

        # Check B: Consensus Chain
        if missing_consensus:
            tags_txt = ", ".join(m["tag"] for m in missing_consensus[:8])
            checks.append({
                "id": "consensus_refs",
                "severity": "blocker",
                "title": f"前置共识断链（缺 {len(missing_consensus)} 条：{tags_txt}）",
                "detail": missing_consensus[0]["hint"],
            })
        else:
            checks.append({
                "id": "consensus_refs",
                "severity": "ok",
                "title": f"共识依赖链完整（{len(extracted['consensus_refs'])} 条引用全齐）",
                "detail": f"最新 {prompt_meta['consensus_full_count']} 条共识已全文无截断纳入上下文。",
            })

        # Check C: Workspace Required & Optional File Radar
        # Green-radar contract: ALL required files must be ready; optional files are NEVER mandatory for green.
        if req_missing:
            miss_names = ", ".join(f["rel_path"] for f in req_missing[:3])
            staged_hint = f"（其中 {len(req_staged)} 份已在 temp/ 子目录待移出）" if req_staged else ""
            checks.append({
                "id": "workspace_files",
                "severity": "warning",
                "title": f"必下文件缺 {len(req_missing)}/{len(req_files)} 份{staged_hint}",
                "detail": f"请确认放进 temp/ 后点「扫描 temp」→「确认分发归位」移出：{miss_names}",
            })
        elif manifest_files:
            staged_note = f" · temp 待移出 {len(opt_staged)}" if opt_staged else ""
            checks.append({
                "id": "workspace_files",
                "severity": "ok",
                "title": f"必下文件已齐（{len(req_files)}/{len(req_files)} · 可选 {len(opt_ready)}/{len(opt_files)}{staged_note}）",
                "detail": f"本地镜像：{str(local_dir) if local_dir else '按上传匹配'}；提交 AI 前会自动将 temp/ 归位清空。",
            })
        else:
            checks.append({
                "id": "workspace_files",
                "severity": "ok",
                "title": "无待补必下文件",
                "detail": "等待 Bermuda 输出 HANDOFF_MANIFEST 或 /workspace/ 路径引用。",
            })

        # Check D: Day Alignment
        if not has_any_material:
            checks.append({
                "id": "day_alignment",
                "severity": "blocker",
                "title": f"Day {eff_day} 暂无可审阅材料",
                "detail": "请先在左侧拖入报告/共识，或切换至已有入库记录的 Day 轮次。",
            })
        elif day_fallback_used:
            checks.append({
                "id": "day_alignment",
                "severity": "warning",
                "title": f"Day {eff_day} 尚无新入库（已回退旧日台账）",
                "detail": f"当前 Day {eff_day} 无入库报告，审阅将读取前几日台账；若新文件导错了 Day 轮次请核对。",
            })
        else:
            checks.append({
                "id": "day_alignment",
                "severity": "ok",
                "title": f"Day {eff_day} 轮次对齐（台账 {len(selected_checkpoints)} 条 + 暂存 {len(draft_filenames)} 文件）",
                "detail": f"共组装 {prompt_meta['prompt_chars']:,} 字符完整上下文。",
            })

        # Check E: Focus Node & Pending New Branches
        if focus_is_stale:
            checks.append({
                "id": "focus_and_pending",
                "severity": "warning",
                "title": f"焦点节点滞后（当前 R{_cand_round(focus_candidate)} vs 最新 R{max_round}）",
                "detail": f"建议切换焦点至最新节点「{recommended_focus['name'][:44]}」；已自动附带 {len(pending_branches)} 个待推进新分支。",
            })
        else:
            pb_note = f"已自动挂载 {len(pending_branches)} 个待推进新分支（" + "、".join(p["name"][:18] for p in pending_branches[:3]) + "）" if pending_branches else "无额外待立项分支"
            checks.append({
                "id": "focus_and_pending",
                "severity": "ok",
                "title": f"焦点对齐 · {len(pending_branches)} 个待立项新分支已挂入",
                "detail": pb_note,
            })

        has_blocker = any(c["severity"] == "blocker" for c in checks)
        has_warning = any(c["severity"] == "warning" for c in checks)
        if has_blocker:
            overall_status = "blocked"
            status_label = "阻断 · 缺前置共识或旧档重复"
        elif has_warning:
            overall_status = "warning"
            status_label = "缺必下文件 · 补齐后变绿" if req_missing else "存在提示 · 建议确认"
        else:
            overall_status = "ready"
            status_label = "就绪 · 可直接开审"

        context_stats = {
            "day_number": eff_day,
            "scope": eff_scope,
            "contract_revision": quest.get("revision") or 1,
            "checkpoints_reviewed": len(selected_checkpoints),
            "checkpoint_titles": [str(cp.get("title") or cp.get("checkpoint_id") or "") for cp in selected_checkpoints[:6]],
            "draft_files_count": len(draft_filenames),
            "draft_filenames": draft_filenames[:8],
            "consensus_items_count": len(draft_consensus),
            **prompt_meta,
        }
        readiness = {
            "quest_id": quest_id,
            "status": overall_status,
            "status_label": status_label,
            "local_bermuda_dir": str(local_dir) if local_dir else "",
            "temp_dir": temp_dir_str,
            "temp_file_count": len(temp_files_list),
            "temp_ignored_cache_count": temp_ignored_cache_count,
            "staged_in_temp_count": staged_in_temp_count,
            "temp_filenames": [p.name for p in temp_files_list[:20]],
            "required_ready_count": len(req_files) - len(req_missing),
            "required_total_count": len(req_files),
            "optional_ready_count": len(opt_ready),
            "optional_total_count": len(opt_files),
            "optional_staged_count": len(opt_staged),
            "required_staged_count": len(req_staged),
            "manifest_found": extracted["manifest_found"],
            "manifest_meta": extracted["manifest_meta"],
            "checks": checks,
            "missing_consensus": missing_consensus,
            "manifest_files": manifest_files,
            "duplicate_alerts": duplicate_alerts,
            "recommended_focus": recommended_focus,
            "focus_is_stale": focus_is_stale,
            "pending_branches": pending_branches,
            "context_stats": context_stats,
            "preview_prompt": prompt,
        }
        return {"prompt": prompt, "context_stats": context_stats, "readiness": readiness, "eff_day": eff_day}

    @staticmethod
    def _is_ignored_temp_dir(name: str) -> bool:
        low = str(name or "").strip().lower()
        return not low or low.startswith(".") or low in {"__pycache__", ".pytest_cache", ".ipynb_checkpoints"}

    @staticmethod
    def _is_ignored_temp_file(path: Path) -> bool:
        name = path.name
        low = name.lower()
        if not name or name.startswith(".") or name.startswith("~$"):
            return True
        if low in {"desktop.ini", "thumbs.db", ".ds_store"}:
            return True
        if low.endswith((".crdownload", ".part", ".tmp", ".download", ".pyc", ".pyo", ".nbc", ".nbi")):
            return True
        return False

    @classmethod
    def _list_bermuda_temp_files_with_stats(cls, temp_dir: Path) -> tuple[list[Path], int]:
        found: list[Path] = []
        ignored_count = 0
        try:
            for item in sorted(temp_dir.rglob("*"), key=lambda p: p.as_posix().lower()):
                if item.is_symlink() or not item.is_file():
                    continue
                rel_parts = item.relative_to(temp_dir).parts
                if any(cls._is_ignored_temp_dir(part) for part in rel_parts[:-1]) or cls._is_ignored_temp_file(item):
                    ignored_count += 1
                    continue
                found.append(item)
        except OSError:
            pass
        return found, ignored_count

    @classmethod
    def _list_bermuda_temp_files(cls, temp_dir: Path) -> list[Path]:
        found, _ = cls._list_bermuda_temp_files_with_stats(temp_dir)
        return found

    @staticmethod
    def _strip_browser_dup_suffix(filename: str) -> str:
        return re.sub(r"\s*\(\d+\)(?=\.[^.]+$)", "", str(filename or "").strip())

    def organize_bermuda_temp_files(
        self,
        quest_id: str,
        *,
        day_number: int = 1,
        scope: str = "both",
        checkpoint_ids: list[str] | None = None,
        candidate_id: str | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
        extra_instruction: str = "",
        local_bermuda_dir: str = "",
        include_pending_branches: bool = True,
        include_local_workspace_files: bool = True,
        manual_assignments: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Auto-archive downloaded Bermuda files from Bermuda/temp/ into their 1:1 mirror paths,
        then immediately refresh and return the Pre-Flight completeness radar."""
        with self.store._connection() as conn:
            _ensure_schema(conn)
            quest = self._read_quest(conn, quest_id)
        local_dir = self._resolve_local_bermuda_dir(quest, local_bermuda_dir)
        if local_dir is None:
            raise _err(
                "local_bermuda_dir_not_found",
                "未找到本地 Bermuda 镜像目录，请在体检抽屉中确认镜像目录路径。",
                422,
            )
        temp_dir = (local_dir / "temp").resolve()
        if not temp_dir.is_relative_to(local_dir):
            raise _err("invalid_temp_dir", "temp 目录必须位于本地 Bermuda 镜像目录之内。", 422)
        if not dry_run:
            temp_dir.mkdir(parents=True, exist_ok=True)

        manual_map = {str(k).strip(): str(v).strip() for k, v in (manual_assignments or {}).items() if str(k).strip() and str(v).strip()}
        moved: list[dict[str, Any]] = []
        updated: list[dict[str, Any]] = []
        deduped: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []

        def _safe_target_from_rel(raw_rel: str) -> tuple[Path, str] | None:
            rel_norm = str(raw_rel or "").strip().replace("\\", "/").lstrip("/")
            if not rel_norm or ".." in Path(rel_norm).parts:
                return None
            if rel_norm.startswith("workspace/"):
                dest = (local_dir / rel_norm).resolve()
                disp = rel_norm
            elif rel_norm.startswith(("共识池/", "manifests/")):
                dest = (local_dir / rel_norm).resolve()
                disp = rel_norm
            elif rel_norm.startswith(("nodes/", "shared/", "reports/")):
                dest = (local_dir / "workspace" / rel_norm).resolve()
                disp = f"workspace/{rel_norm}"
            else:
                dest = (local_dir / rel_norm).resolve()
                disp = rel_norm
            if not dest.is_relative_to(local_dir) or dest == local_dir or dest.is_relative_to(temp_dir):
                return None
            return dest, disp

        def _execute_move(src: Path, dest: Path, display_rel: str, reason: str) -> None:
            src_bytes = src.read_bytes()
            src_sha = hashlib.sha256(src_bytes).hexdigest()
            size_bytes = len(src_bytes)
            if dest.exists() and dest.is_file():
                dest_sha = hashlib.sha256(dest.read_bytes()).hexdigest()
                if dest_sha == src_sha:
                    if not dry_run:
                        src.unlink(missing_ok=True)
                    deduped.append({
                        "filename": src.name,
                        "target_rel_path": display_rel,
                        "sha256": src_sha[:12],
                        "reason": reason,
                        "size_bytes": size_bytes,
                    })
                    return
                if not dry_run:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dest))
                updated.append({
                    "filename": src.name,
                    "target_rel_path": display_rel,
                    "sha256": src_sha[:12],
                    "reason": reason,
                    "size_bytes": size_bytes,
                })
                return
            if not dry_run:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
            moved.append({
                "filename": src.name,
                "target_rel_path": display_rel,
                "sha256": src_sha[:12],
                "reason": reason,
                "size_bytes": size_bytes,
            })

        def _try_pass1_route(src: Path) -> tuple[Path, str, str] | None:
            orig_name = src.name
            rel_from_temp = src.relative_to(temp_dir).as_posix()
            clean_name = self._strip_browser_dup_suffix(orig_name)
            low = clean_name.lower()

            # 1) Manual assignment pointing to manifests / 共识池 / root
            if orig_name in manual_map or rel_from_temp in manual_map:
                m_target = manual_map.get(orig_name) or manual_map.get(rel_from_temp) or ""
                if m_target.startswith(("manifests/", "共识池/")) or "/" not in m_target:
                    resolved = _safe_target_from_rel(m_target)
                    if resolved:
                        return resolved[0], resolved[1], "manual_assignment"

            # 2) HANDOFF_MANIFEST JSON -> manifests/
            if low.endswith(".json"):
                is_manifest = "handoff_manifest" in low or ("manifest" in low and "bermuda" in low)
                if not is_manifest:
                    try:
                        head = src.read_text(encoding="utf-8", errors="replace")[:1200]
                        if "bermuda-handoff-manifest" in head:
                            is_manifest = True
                    except OSError:
                        pass
                if is_manifest:
                    dest = (local_dir / "manifests" / clean_name).resolve()
                    if dest.is_relative_to(local_dir):
                        return dest, f"manifests/{clean_name}", "handoff_manifest"

            # 3) Consensus Pool card (#19 · N4 · ...) -> 共识池/
            if re.match(r"^#\d{1,2}\b", clean_name):
                dest = (local_dir / "共识池" / clean_name).resolve()
                if dest.is_relative_to(local_dir):
                    return dest, f"共识池/{clean_name}", "consensus_pool_card"

            # 4) Status report or Top-level conclusion report -> Bermuda root
            if re.search(r"(状态\s*S\d+|结论报告)", clean_name):
                dest = (local_dir / clean_name).resolve()
                if dest.is_relative_to(local_dir):
                    return dest, clean_name, "status_or_conclusion_report"

            return None

        # ── Pass 1: Manifests, Consensus cards & Status/Conclusion reports first ──
        initial_files, ignored_cache_count = (
            self._list_bermuda_temp_files_with_stats(temp_dir) if temp_dir.exists() else ([], 0)
        )
        pass1_handled: set[Path] = set()
        for src in initial_files:
            routed = _try_pass1_route(src)
            if routed is not None:
                _execute_move(src, routed[0], routed[1], routed[2])
                pass1_handled.add(src)

        # Refresh readiness between Pass 1 and Pass 2 so newly archived manifests/#N immediately populate target paths!
        mid_readiness = self.inspect_research_exchange_readiness(
            quest_id,
            day_number=day_number,
            scope=scope,
            checkpoint_ids=checkpoint_ids,
            candidate_id=candidate_id,
            raw_text=raw_text,
            consensus_items=consensus_items,
            files=files,
            extra_instruction=extra_instruction,
            local_bermuda_dir=str(local_dir),
            include_pending_branches=include_pending_branches,
            include_local_workspace_files=include_local_workspace_files,
        )
        non_dir_manifest = [f for f in (mid_readiness.get("manifest_files") or []) if not f.get("is_dir")]

        # Build sibling stems per agent directory to strengthen content fingerprinting for duplicate names like results.md
        agent_siblings: dict[str, set[str]] = {}
        for mf in non_dir_manifest:
            rel_p = str(mf.get("rel_path") or "")
            m_ag = re.search(r"/agents/(N\d+\.s\d+)/([^/]+)$", "/" + rel_p)
            if m_ag:
                ag_id, fname = m_ag.group(1), m_ag.group(2)
                stem = Path(fname).stem.lower()
                if stem not in {"results", "summary", "notes", "output", "readme"}:
                    agent_siblings.setdefault(ag_id, set()).add(stem)

        domain_agent_hints: dict[str, tuple[str, ...]] = {
            "N4.s3": ("fanno", "grid_results", "摩擦", "摩阻", "内流道", "马赫"),
            "N4.s4": ("structure_propulsion", "承压", "屈曲", "动量阻力", "推进惩罚", "r1"),
            "N4.s6": ("unified_design", "unified_results", "统一设计点", "u1", "可行域扫描"),
            "N4.s7": ("forster", "polonsky", "迟滞", "hysteresis", "低端连续", "coanda", "滞环"),
            "N4.s10": ("全高通气", "中心排泄", "比例分流阀", "g.3"),
            "N4.s11": ("design_b", "微阀", "g.4", "30.32"),
            "N2.s20": ("cmu", "c_mu", "动量系数", "尾翼等效"),
        }

        def _score_ambiguous_candidate(src: Path, candidates_mf: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
            try:
                head_full = src.read_text(encoding="utf-8", errors="replace")[:6000]
            except OSError:
                return None, ""
            head_top = head_full[:600].lower()
            head_low = head_full.lower()
            scored: list[tuple[int, dict[str, Any], str]] = []
            for mf in candidates_mf:
                rel_p = str(mf.get("rel_path") or "")
                m_ag = re.search(r"\b(N\d+\.s\d+)\b", rel_p)
                ag_id = m_ag.group(1) if m_ag else ""
                score = 0
                if ag_id:
                    ag_low = ag_id.lower()
                    if re.search(rf"(?<![a-z0-9]){re.escape(ag_low)}(?![a-z0-9])", head_top):
                        score += 12
                    elif re.search(rf"(?<![a-z0-9]){re.escape(ag_low)}(?![a-z0-9])", head_low):
                        score += 6
                    for sib in agent_siblings.get(ag_id, set()):
                        if sib in head_low:
                            score += 5
                    for kw in domain_agent_hints.get(ag_id, ()):
                        if kw in head_low:
                            score += 2
                role_txt = str(mf.get("role") or "").lower()
                for tok in re.findall(r"[a-z0-9_]{4,}|[\u4e00-\u9fff]{2,}", role_txt):
                    if tok in head_low:
                        score += 2
                scored.append((score, mf, ag_id or rel_p))
            scored.sort(key=lambda x: x[0], reverse=True)
            if not scored:
                return None, ""
            top_score, top_mf, top_tag = scored[0]
            second_score = scored[1][0] if len(scored) > 1 else 0
            if top_score >= 6 and top_score >= second_score + 4:
                return top_mf, f"content_fingerprint({top_tag}, score={top_score})"
            return None, ""

        # ── Pass 2: Route workspace deliverables & ambiguous/prefixed files ──
        remaining_files = [p for p in (self._list_bermuda_temp_files(temp_dir) if temp_dir.exists() else []) if p not in pass1_handled]
        for src in remaining_files:
            orig_name = src.name
            rel_from_temp = src.relative_to(temp_dir).as_posix()
            clean_name = self._strip_browser_dup_suffix(orig_name)

            # 2a) Manual override assignment
            if orig_name in manual_map or rel_from_temp in manual_map:
                m_target = manual_map.get(orig_name) or manual_map.get(rel_from_temp) or ""
                resolved = _safe_target_from_rel(m_target)
                if resolved:
                    _execute_move(src, resolved[0], resolved[1], "manual_assignment")
                    continue

            # 2b) Recursive ANY-DEPTH workspace/agent/node subpath inside temp/
            # Handles 1..N nested folders like temp/N4.s10/design_A.md, temp/Day5下载/N4.s12/results.md, temp/batch/N2/agents/N2.s20/cmu.md
            inferred_sub = self._infer_temp_subpath_rel(rel_from_temp)
            if inferred_sub is not None:
                resolved = _safe_target_from_rel(inferred_sub[0])
                if resolved:
                    _execute_move(src, resolved[0], resolved[1], inferred_sub[1])
                    continue

            # 2c) Explicit agent/node filename prefix: N4.s3__results.md or N4__stage2_report.md
            m_ag_pref = re.match(r"^(?P<agent>N\d+\.s\d+)(?:__|--|@)(?P<rest>.+)$", clean_name)
            if m_ag_pref:
                ag = m_ag_pref.group("agent")
                rest = m_ag_pref.group("rest").strip()
                node_id = ag.split(".", 1)[0]
                resolved = _safe_target_from_rel(f"nodes/{node_id}/agents/{ag}/{rest}")
                if resolved:
                    _execute_move(src, resolved[0], resolved[1], f"agent_prefix({ag})")
                    continue
            m_nd_pref = re.match(r"^(?P<node>N\d+)(?:__|--|@)(?P<rest>.+)$", clean_name)
            if m_nd_pref:
                nd = m_nd_pref.group("node")
                rest = m_nd_pref.group("rest").strip()
                resolved = _safe_target_from_rel(f"nodes/{nd}/{rest}")
                if resolved:
                    _execute_move(src, resolved[0], resolved[1], f"node_prefix({nd})")
                    continue

            # 2d) Exact unique match in active manifest / radar list
            exact_matches = [mf for mf in non_dir_manifest if str(mf.get("filename") or "").lower() == clean_name.lower()]
            if len(exact_matches) == 1:
                rel_t = str(exact_matches[0]["rel_path"])
                resolved = _safe_target_from_rel(rel_t)
                if resolved:
                    _execute_move(src, resolved[0], resolved[1], "manifest_exact")
                    continue

            # 2e) Ambiguous multi-match (e.g. results.md) -> content fingerprint scoring
            if len(exact_matches) > 1:
                best_mf, fp_reason = _score_ambiguous_candidate(src, exact_matches)
                if best_mf is not None:
                    resolved = _safe_target_from_rel(str(best_mf["rel_path"]))
                    if resolved:
                        _execute_move(src, resolved[0], resolved[1], fp_reason)
                        continue
                unresolved.append({
                    "filename": orig_name,
                    "clean_filename": clean_name,
                    "reason": "ambiguous_filename",
                    "candidate_targets": [str(m["rel_path"]) for m in exact_matches],
                    "hint": f"存在 {len(exact_matches)} 个同名目标路径，请选择归属或加前缀（如 N4.s3__{clean_name}）。",
                })
                continue

            # 2f) Self-declared /workspace/... path inside file header
            header_routed = False
            if src.suffix.lower() in {".md", ".txt", ".py", ".json", ".csv", ".yaml", ".yml"}:
                try:
                    head_txt = src.read_text(encoding="utf-8", errors="replace")[:1500]
                    m_self = re.search(
                        rf"(?:/workspace/)?(nodes/N\d+/[A-Za-z0-9_./\-]+?/{re.escape(clean_name)})(?![A-Za-z0-9_.\-])",
                        head_txt,
                    )
                    if m_self:
                        resolved = _safe_target_from_rel(m_self.group(1))
                        if resolved:
                            _execute_move(src, resolved[0], resolved[1], "header_self_path")
                            header_routed = True
                except OSError:
                    pass
            if header_routed:
                continue

            # 2g) Unmatched — keep safely in temp/ and surface missing manifest targets for 1-click pick
            missing_targets = [str(m["rel_path"]) for m in non_dir_manifest if m.get("status") == "missing"][:12]
            if not missing_targets:
                missing_targets = [str(m["rel_path"]) for m in non_dir_manifest][:12]
            unresolved.append({
                "filename": orig_name,
                "clean_filename": clean_name,
                "reason": "unmatched_filename",
                "candidate_targets": missing_targets,
                "hint": "未在当前清单匹配到同名路径，请点选目标路径归位，或先放进当日共识/#N 与 HANDOFF_MANIFEST 后重试。",
            })

        # Clean up sandbox cache folders (__pycache__, .jobs), loose cache files, and ALL empty subdirectories inside temp/ on real distribute
        if not dry_run and temp_dir.exists():
            # Remove ignored cache files (e.g. .pyc, .nbc, .nbi, .DS_Store, desktop.ini) anywhere inside temp/
            for item in sorted([p for p in temp_dir.rglob("*") if p.is_file() and not p.is_symlink()], key=lambda p: len(p.parts), reverse=True):
                try:
                    rel_parts = item.relative_to(temp_dir).parts
                    if any(self._is_ignored_temp_dir(part) for part in rel_parts[:-1]) or self._is_ignored_temp_file(item):
                        item.unlink(missing_ok=True)
                except OSError:
                    pass
            # Remove ignored cache dirs and recursively prune all empty subdirectories bottom-up
            for _pass in range(3):
                for sub in sorted([p for p in temp_dir.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
                    try:
                        if self._is_ignored_temp_dir(sub.name):
                            shutil.rmtree(sub, ignore_errors=True)
                        elif not any(sub.iterdir()):
                            sub.rmdir()
                    except OSError:
                        pass

        # Immediately refresh Pre-Flight completeness radar after organizing!
        fresh_readiness = self.inspect_research_exchange_readiness(
            quest_id,
            day_number=day_number,
            scope=scope,
            checkpoint_ids=checkpoint_ids,
            candidate_id=candidate_id,
            raw_text=raw_text,
            consensus_items=consensus_items,
            files=files,
            extra_instruction=extra_instruction,
            local_bermuda_dir=str(local_dir),
            include_pending_branches=include_pending_branches,
            include_local_workspace_files=include_local_workspace_files,
        )

        # Group planned/completed target routes concisely by destination directory/agent
        group_map: dict[str, dict[str, Any]] = {}
        all_handled = (
            [(x, "new") for x in moved]
            + [(x, "update") for x in updated]
            + [(x, "dedup") for x in deduped]
        )
        planned_ws_paths: set[str] = set()
        for entry, kind in all_handled:
            tgt = str(entry.get("target_rel_path") or "").replace("\\", "/")
            ws_rel = tgt[len("workspace/"):] if tgt.startswith("workspace/") else tgt
            planned_ws_paths.add(ws_rel)
            m_ag = re.search(r"nodes/(N\d+)/agents/(N\d+\.s\d+)(?:/|$)", ws_rel)
            if m_ag:
                g_key = f"nodes/{m_ag.group(1)}/agents/{m_ag.group(2)}"
                g_label = m_ag.group(2)
            elif ws_rel.startswith("nodes/"):
                parts = ws_rel.split("/")
                g_key = "/".join(parts[:2])
                g_label = parts[1]
            elif "/" in tgt:
                g_key = tgt.split("/", 1)[0]
                g_label = g_key
            else:
                g_key = "Bermuda/"
                g_label = "Bermuda 根目录"
            grp = group_map.setdefault(
                g_key,
                {"group": g_key, "label": g_label, "count": 0, "new_count": 0, "update_count": 0, "dedup_count": 0},
            )
            grp["count"] += 1
            if kind == "new":
                grp["new_count"] += 1
            elif kind == "update":
                grp["update_count"] += 1
            else:
                grp["dedup_count"] += 1
        target_groups = sorted(group_map.values(), key=lambda g: (-g["count"], g["label"]))

        # Project post-distribution readiness (crucial for dry_run=True preview -> refresh -> confirm flow!)
        proj_req_ready = 0
        proj_req_total = 0
        proj_opt_ready = 0
        proj_opt_total = 0
        proj_missing_required: list[str] = []
        proj_missing_optional: list[str] = []
        for mf in fresh_readiness.get("manifest_files") or []:
            rel_p = str(mf.get("rel_path") or "")
            is_req = mf.get("priority") == "required"
            already_ok = mf.get("status") in {"ready_local", "ready_uploaded"}
            will_ok = already_ok
            if not will_ok:
                if mf.get("is_dir"):
                    prefix = rel_p.rstrip("/") + "/"
                    will_ok = any(p.startswith(prefix) for p in planned_ws_paths)
                else:
                    will_ok = rel_p in planned_ws_paths
            if is_req:
                proj_req_total += 1
                if will_ok:
                    proj_req_ready += 1
                else:
                    proj_missing_required.append(rel_p)
            else:
                proj_opt_total += 1
                if will_ok:
                    proj_opt_ready += 1
                else:
                    proj_missing_optional.append(rel_p)

        base_status = fresh_readiness.get("status") or "ready"
        if base_status == "blocked":
            proj_status = "blocked"
            proj_label = "阻断 · 缺前置共识或旧档重复"
        elif proj_missing_required:
            proj_status = "warning"
            proj_label = f"仍缺必下文件 ({len(proj_missing_required)}) · 补齐后点刷新核对"
        else:
            proj_status = "ready"
            proj_label = "必下全齐 · 确认分发即可开审"

        projected_readiness = {
            "status": proj_status,
            "status_label": proj_label,
            "required_ready_count": proj_req_ready,
            "required_total_count": proj_req_total,
            "optional_ready_count": proj_opt_ready,
            "optional_total_count": proj_opt_total,
            "missing_required": proj_missing_required,
            "missing_optional": proj_missing_optional,
        }

        processed_total = len(moved) + len(updated) + len(deduped)
        status_icon = {"ready": "🟢", "warning": "🟡", "blocked": "🔴"}.get(
            proj_status if dry_run else fresh_readiness.get("status"),
            "⚪",
        )
        status_txt = f"{status_icon} {proj_label if dry_run else (fresh_readiness.get('status_label') or '')}".strip()
        cache_note = f" · 忽略缓存 {ignored_cache_count}" if ignored_cache_count else ""
        if dry_run:
            if processed_total > 0:
                parts = []
                if moved:
                    parts.append(f"拟新增 {len(moved)}")
                if updated:
                    parts.append(f"拟更新 {len(updated)}")
                if deduped:
                    parts.append(f"拟去重 {len(deduped)}")
                if unresolved:
                    parts.append(f"待确认 {len(unresolved)}")
                summary = (
                    f"预检识别 {processed_total} 份有效文件（{' · '.join(parts)}{cache_note}）｜"
                    f"预计分发后：必下 {proj_req_ready}/{proj_req_total} · 可选 {proj_opt_ready}/{proj_opt_total} → {status_txt}"
                )
            elif unresolved:
                summary = f"预检发现 {len(unresolved)} 份待确认归属文件{cache_note}；预计状态 → {status_txt}"
            else:
                summary = f"temp/ 当前无待分发文件{cache_note}｜当前雷达 → {status_txt}"
        else:
            if processed_total > 0:
                parts = []
                if moved:
                    parts.append(f"新增 {len(moved)}")
                if updated:
                    parts.append(f"更新 {len(updated)}")
                if deduped:
                    parts.append(f"去重 {len(deduped)}")
                if unresolved:
                    parts.append(f"待确认 {len(unresolved)}")
                summary = f"已分发归位 {processed_total} 份（{' · '.join(parts)}{cache_note}），雷达已刷新 → {status_txt}"
            elif unresolved:
                summary = f"temp/ 有 {len(unresolved)} 份重名/未匹配文件待确认归属；雷达状态 → {status_txt}"
            else:
                summary = f"temp/ 当前为空，雷达已刷新 → {status_txt}"

        return {
            "quest_id": quest_id,
            "dry_run": dry_run,
            "local_bermuda_dir": str(local_dir),
            "temp_dir": str(temp_dir),
            "moved": moved,
            "updated": updated,
            "deduped": deduped,
            "unresolved": unresolved,
            "ignored_cache_count": ignored_cache_count,
            "target_groups": target_groups,
            "projected_readiness": projected_readiness,
            "processed_count": processed_total,
            "summary": summary,
            "readiness": fresh_readiness,
        }

    def inspect_research_exchange_readiness(
        self,
        quest_id: str,
        *,
        day_number: int = 1,
        scope: str = "both",
        checkpoint_ids: list[str] | None = None,
        candidate_id: str | None = None,
        raw_text: str = "",
        consensus_items: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
        extra_instruction: str = "",
        local_bermuda_dir: str = "",
        include_pending_branches: bool = True,
        include_local_workspace_files: bool = True,
    ) -> dict[str, Any]:
        """Pre-Flight completeness radar: scans HANDOFF_MANIFEST, /workspace/ paths, #N consensus chain,
        SHA-256 duplicates, stale focus, and exact prompt preview before invoking any LLM."""
        bundle = self._prepare_exchange_review_bundle(
            quest_id,
            day_number=day_number,
            scope=scope,
            checkpoint_ids=checkpoint_ids,
            candidate_id=candidate_id,
            raw_text=raw_text,
            consensus_items=consensus_items,
            files=files,
            extra_instruction=extra_instruction,
            local_bermuda_dir=local_bermuda_dir,
            include_pending_branches=include_pending_branches,
            include_local_workspace_files=include_local_workspace_files,
            allow_empty=True,
        )
        return bundle["readiness"]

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
        local_bermuda_dir: str = "",
        include_pending_branches: bool = True,
        include_local_workspace_files: bool = True,
        reasoning_effort: str | None = None,
        timeout_seconds: int | None = None,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        """Use any configured Studio model route (GPT/DeepSeek/Qwen/manual Gemini) to red-team review
        imported Bermuda logs & consensus points and auto-draft right-column STOP/TARGET feedback."""
        from runners.cli import resolve_reasoning_effort_for_profile

        route = self._find_route(route_id)
        try:
            profile_for_cap = self._find_profile(route_id) if route["dispatch_mode"] != "manual_handoff" else None
        except CollaborationError:
            profile_for_cap = None
        try:
            resolved_effort, effort_meta = resolve_reasoning_effort_for_profile(
                profile_for_cap, reasoning_effort, route=route
            )
        except ValueError as exc:
            raise _err("unsupported_reasoning_effort", str(exc), 422) from exc

        # Guarantee temp/ is automatically distributed and emptied BEFORE every AI model submission!
        auto_temp_organize: dict[str, Any] | None = None
        try:
            with self.store._connection() as conn:
                _ensure_schema(conn)
                q_pre = self._read_quest(conn, quest_id)
            local_dir_pre = self._resolve_local_bermuda_dir(q_pre, local_bermuda_dir)
            if local_dir_pre is not None:
                tdir_pre = (local_dir_pre / "temp").resolve()
                if tdir_pre.is_relative_to(local_dir_pre) and tdir_pre.exists() and tdir_pre.is_dir() and any(tdir_pre.iterdir()):
                    org_res = self.organize_bermuda_temp_files(
                        quest_id,
                        day_number=day_number,
                        scope=scope,
                        checkpoint_ids=checkpoint_ids,
                        candidate_id=candidate_id,
                        raw_text=raw_text,
                        consensus_items=consensus_items,
                        files=files,
                        extra_instruction=extra_instruction,
                        local_bermuda_dir=str(local_dir_pre),
                        include_pending_branches=include_pending_branches,
                        include_local_workspace_files=include_local_workspace_files,
                        dry_run=False,
                    )
                    auto_temp_organize = {
                        "processed_count": org_res.get("processed_count", 0),
                        "unresolved_count": len(org_res.get("unresolved") or []),
                        "ignored_cache_count": org_res.get("ignored_cache_count", 0),
                        "temp_file_count_after": (org_res.get("readiness") or {}).get("temp_file_count", 0),
                        "summary": org_res.get("summary") or "",
                    }
        except CollaborationError:
            raise
        except Exception:
            auto_temp_organize = None

        bundle = self._prepare_exchange_review_bundle(
            quest_id,
            day_number=day_number,
            scope=scope,
            checkpoint_ids=checkpoint_ids,
            candidate_id=candidate_id,
            raw_text=raw_text,
            consensus_items=consensus_items,
            files=files,
            extra_instruction=extra_instruction,
            local_bermuda_dir=local_bermuda_dir,
            include_pending_branches=include_pending_branches,
            include_local_workspace_files=include_local_workspace_files,
            allow_empty=False,
        )
        prompt = bundle["prompt"]
        context_stats = bundle["context_stats"]
        eff_day = bundle["eff_day"]
        readiness_summary = {k: v for k, v in bundle["readiness"].items() if k != "preview_prompt"}

        if route["dispatch_mode"] == "manual_handoff":
            depth_hint = f"[推理力度指引：{effort_meta.get('label', resolved_effort)}（{effort_meta.get('zh', '')}）]\n\n"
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
                    "reasoning_effort": resolved_effort,
                    "reasoning_effort_label": effort_meta.get("label") or resolved_effort,
                },
                "context_stats": context_stats,
                "readiness": readiness_summary,
                "auto_temp_organize": auto_temp_organize,
                "manual_prompt": depth_hint + prompt,
                "review": None,
            }

        rec_timeout = int(effort_meta.get("timeout_seconds") or 240)
        eff_timeout = max(30, min(600, int(timeout_seconds) if timeout_seconds is not None else rec_timeout))
        receipt = self._invoke_route(
            route_id,
            prompt,
            quest_id=quest_id,
            role="reviewer",
            timeout_seconds=eff_timeout,
            reasoning_effort=resolved_effort,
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
                "reasoning_effort": receipt.get("reasoning_effort") or resolved_effort,
                "reasoning_effort_label": receipt.get("reasoning_effort_label") or effort_meta.get("label") or resolved_effort,
                "elapsed_seconds": receipt.get("elapsed_seconds"),
                "cost_usd": receipt.get("cost_usd"),
                "receipt_id": receipt.get("receipt_id"),
            },
            "context_stats": context_stats,
            "readiness": readiness_summary,
            "auto_temp_organize": auto_temp_organize,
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
