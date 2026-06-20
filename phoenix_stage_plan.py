from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


STAGE_PLAN_SCHEMA_VERSION = "stage_plan_v1"

STAGE_STATUSES = {"pending", "in_progress", "blocked", "completed", "skipped"}
PLAN_STATUSES = {"active", "blocked", "completed", "paused"}


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_.-]+", "-", value.strip()).strip("-")
    return clean[:64] or "stage-plan"


def _clean_list(values: Optional[Iterable[Any]]) -> List[str]:
    return [str(item).strip() for item in values or [] if str(item).strip()]


class PhoenixStagePlanStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.plans_root = self.root / "stage_plans"

    def create_plan(
        self,
        title: str,
        objective: str,
        target_version: str = "",
        scope: Optional[Iterable[Any]] = None,
        acceptance_criteria: Optional[Iterable[Any]] = None,
        safety_limits: Optional[Iterable[Any]] = None,
        stages: Optional[Iterable[Dict[str, Any]]] = None,
        plan_id: str = "",
    ) -> Dict[str, Any]:
        title = title.strip()
        objective = objective.strip()
        if not title:
            raise ValueError("Stage-plan title is required.")
        if not objective:
            raise ValueError("Stage-plan objective is required.")
        clean_plan_id = self._unique_plan_id(plan_id or f"{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{_slug(title)}")
        now = _utc_now()
        clean_stages = [self._normalize_stage(item) for item in stages or []]
        plan = {
            "schema": STAGE_PLAN_SCHEMA_VERSION,
            "plan_id": clean_plan_id,
            "title": title,
            "objective": objective,
            "target_version": target_version.strip(),
            "status": "active",
            "active_stage_id": clean_stages[0]["id"] if clean_stages else "",
            "scope": _clean_list(scope),
            "acceptance_criteria": _clean_list(acceptance_criteria),
            "safety_limits": _clean_list(safety_limits),
            "stages": clean_stages,
            "created_at": now,
            "updated_at": now,
            "completed_at": "",
        }
        self._write_plan(plan)
        self._append_event(clean_plan_id, "plan_created", {"plan": plan})
        return plan

    def ensure_plan(
        self,
        plan_id: str,
        title: str,
        objective: str,
        target_version: str = "",
        scope: Optional[Iterable[Any]] = None,
        acceptance_criteria: Optional[Iterable[Any]] = None,
        safety_limits: Optional[Iterable[Any]] = None,
        stages: Optional[Iterable[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        clean_plan_id = _slug(plan_id)
        path = self._plan_dir(clean_plan_id) / "plan.json"
        if not path.exists():
            return self.create_plan(
                title=title,
                objective=objective,
                target_version=target_version,
                scope=scope,
                acceptance_criteria=acceptance_criteria,
                safety_limits=safety_limits,
                stages=stages,
                plan_id=clean_plan_id,
            )

        plan = self.load_plan(clean_plan_id)
        changed = False
        for key, value in (
            ("target_version", target_version.strip()),
            ("title", title.strip()),
            ("objective", objective.strip()),
        ):
            if value and not str(plan.get(key) or "").strip():
                plan[key] = value
                changed = True
        for key, values in (
            ("scope", _clean_list(scope)),
            ("acceptance_criteria", _clean_list(acceptance_criteria)),
            ("safety_limits", _clean_list(safety_limits)),
        ):
            if values and not plan.get(key):
                plan[key] = values
                changed = True
        if changed:
            self._write_plan(plan)
            self._append_event(clean_plan_id, "plan_metadata_filled", {"plan_id": clean_plan_id})
        for stage in stages or []:
            normalized = self._normalize_stage(stage)
            self.upsert_stage(
                clean_plan_id,
                stage_id=normalized["id"],
                title=normalized["title"],
                objective=normalized.get("objective", ""),
                acceptance_criteria=normalized.get("acceptance_criteria", []),
                status=normalized.get("status", "pending"),
            )
        return self.load_plan(clean_plan_id)

    def list_plans(self) -> List[Dict[str, Any]]:
        if not self.plans_root.exists():
            return []
        plans: List[Dict[str, Any]] = []
        for path in sorted(self.plans_root.glob("*/plan.json")):
            try:
                plans.append(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                continue
        return sorted(plans, key=lambda item: str(item.get("updated_at") or ""), reverse=True)

    def load_plan(self, plan_id: str) -> Dict[str, Any]:
        plan_path = self._plan_dir(plan_id) / "plan.json"
        if not plan_path.exists():
            raise FileNotFoundError(f"Stage plan not found: {plan_id}")
        return json.loads(plan_path.read_text(encoding="utf-8"))

    def upsert_stage(
        self,
        plan_id: str,
        stage_id: str,
        title: str,
        objective: str = "",
        acceptance_criteria: Optional[Iterable[Any]] = None,
        status: str = "pending",
    ) -> Dict[str, Any]:
        clean_status = self._validate_stage_status(status)
        plan = self.load_plan(plan_id)
        clean_stage_id = _slug(stage_id)
        stages = list(plan.get("stages") or [])
        now = _utc_now()
        for stage in stages:
            if stage.get("id") == clean_stage_id:
                if title.strip():
                    stage["title"] = title.strip()
                if objective.strip():
                    stage["objective"] = objective.strip()
                criteria = _clean_list(acceptance_criteria)
                if criteria:
                    stage["acceptance_criteria"] = criteria
                if clean_status != "pending" or not stage.get("status"):
                    stage["status"] = clean_status
                stage["updated_at"] = now
                break
        else:
            stage = self._normalize_stage(
                {
                    "id": clean_stage_id,
                    "title": title,
                    "objective": objective,
                    "acceptance_criteria": acceptance_criteria or [],
                    "status": clean_status,
                }
            )
            stages.append(stage)
        plan["stages"] = stages
        if not plan.get("active_stage_id") or clean_status in {"in_progress", "blocked"}:
            plan["active_stage_id"] = clean_stage_id
        self._refresh_plan_status(plan)
        self._write_plan(plan)
        self._append_event(str(plan["plan_id"]), "stage_upserted", {"stage_id": clean_stage_id})
        return self._stage_by_id(self.load_plan(plan_id), clean_stage_id)

    def update_stage_status(
        self,
        plan_id: str,
        stage_id: str,
        status: str,
        blocker_summary: str = "",
        completed_summary: str = "",
    ) -> Dict[str, Any]:
        clean_status = self._validate_stage_status(status)
        clean_stage_id = _slug(stage_id)
        plan = self.load_plan(plan_id)
        stage = self._stage_by_id(plan, clean_stage_id)
        stage["status"] = clean_status
        stage["blocker_summary"] = blocker_summary.strip()
        stage["completed_summary"] = completed_summary.strip()
        stage["updated_at"] = _utc_now()
        if clean_status == "completed":
            stage["completed_at"] = _utc_now()
        elif clean_status in {"in_progress", "blocked"}:
            plan["active_stage_id"] = clean_stage_id
        self._refresh_plan_status(plan)
        self._write_plan(plan)
        self._append_event(
            str(plan["plan_id"]),
            "stage_status_changed",
            {
                "stage_id": clean_stage_id,
                "status": clean_status,
                "blocker_summary": blocker_summary.strip(),
                "completed_summary": completed_summary.strip(),
            },
        )
        return self._stage_by_id(self.load_plan(plan_id), clean_stage_id)

    def record_progress(
        self,
        plan_id: str,
        stage_id: str,
        event_type: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        blockers: Optional[Iterable[Any]] = None,
        completed_work: Optional[Iterable[Any]] = None,
        skipped_work: Optional[Iterable[Any]] = None,
        artifacts: Optional[Iterable[Any]] = None,
    ) -> Dict[str, Any]:
        clean_stage_id = _slug(stage_id)
        clean_event_type = _slug(event_type)
        summary = summary.strip()
        if not clean_event_type:
            raise ValueError("Progress event type is required.")
        if not summary:
            raise ValueError("Progress summary is required.")
        plan = self.load_plan(plan_id)
        self._stage_by_id(plan, clean_stage_id)
        record = {
            "schema": STAGE_PLAN_SCHEMA_VERSION,
            "id": f"progress_{uuid.uuid4().hex[:12]}",
            "plan_id": str(plan["plan_id"]),
            "stage_id": clean_stage_id,
            "event_type": clean_event_type,
            "summary": summary,
            "details": details or {},
            "blockers": _clean_list(blockers),
            "completed_work": _clean_list(completed_work),
            "skipped_work": _clean_list(skipped_work),
            "artifacts": _clean_list(artifacts),
            "created_at": _utc_now(),
        }
        self._append_jsonl(self._plan_dir(str(plan["plan_id"])) / "progress.jsonl", record)
        self._append_event(str(plan["plan_id"]), "progress_recorded", record)
        for blocker in record["blockers"]:
            self._append_blocker(str(plan["plan_id"]), clean_stage_id, blocker, record["id"])
        current_stage = self._stage_by_id(self.load_plan(plan_id), clean_stage_id)
        if record["blockers"]:
            self.update_stage_status(plan_id, clean_stage_id, "blocked", blocker_summary="; ".join(record["blockers"]))
        elif current_stage.get("status") == "pending":
            self.update_stage_status(plan_id, clean_stage_id, "in_progress")
        return record

    def resolve_blocker(self, plan_id: str, blocker_id: str, resolution: str) -> Dict[str, Any]:
        resolution = resolution.strip()
        if not resolution:
            raise ValueError("Blocker resolution is required.")
        path = self._plan_dir(plan_id) / "blockers.jsonl"
        blockers = self._read_jsonl(path)
        found: Optional[Dict[str, Any]] = None
        for blocker in blockers:
            if blocker.get("id") == blocker_id:
                blocker["status"] = "resolved"
                blocker["resolution"] = resolution
                blocker["resolved_at"] = _utc_now()
                found = blocker
                break
        if not found:
            raise ValueError(f"Blocker not found: {blocker_id}")
        self._write_jsonl(path, blockers)
        self._append_event(plan_id, "blocker_resolved", found)
        return found

    def read_records(self, plan_id: str, kind: str) -> List[Dict[str, Any]]:
        filename = {
            "progress": "progress.jsonl",
            "blockers": "blockers.jsonl",
            "events": "events.jsonl",
        }.get(kind)
        if not filename:
            raise ValueError(f"Unknown stage-plan record kind: {kind}")
        return self._read_jsonl(self._plan_dir(plan_id) / filename)

    def current_state(self, plan_id: str) -> Dict[str, Any]:
        plan = self.load_plan(plan_id)
        progress = self.read_records(plan_id, "progress")
        blockers = self.read_records(plan_id, "blockers")
        open_blockers = [item for item in blockers if item.get("status") == "open"]
        active_stage = self._active_stage(plan)
        next_action = "No active stage."
        if active_stage:
            if active_stage.get("status") == "blocked":
                next_action = f"Resolve blocker for {active_stage.get('title')}: {active_stage.get('blocker_summary')}"
            elif active_stage.get("status") == "completed":
                next_action = "Select or create the next stage."
            else:
                next_action = f"Continue {active_stage.get('title')}."
        return {
            "schema": STAGE_PLAN_SCHEMA_VERSION,
            "plan_id": str(plan.get("plan_id") or ""),
            "title": str(plan.get("title") or ""),
            "status": str(plan.get("status") or ""),
            "active_stage": active_stage,
            "progress_count": len(progress),
            "open_blockers": open_blockers,
            "next_action": next_action,
            "plan_path": str(self._plan_dir(plan_id) / "plan.json"),
        }

    def _unique_plan_id(self, raw_plan_id: str) -> str:
        base = _slug(raw_plan_id)
        plan_id = base
        counter = 1
        while (self._plan_dir(plan_id) / "plan.json").exists():
            counter += 1
            plan_id = f"{base}-{counter}"
        return plan_id

    def _plan_dir(self, plan_id: str) -> Path:
        clean = _slug(str(plan_id))
        if not clean or clean in {".", ".."}:
            raise ValueError("Invalid stage-plan id.")
        path = (self.plans_root / clean).resolve()
        try:
            path.relative_to(self.plans_root.resolve())
        except ValueError as exc:
            raise ValueError("Stage-plan path escapes the stage_plans root.") from exc
        return path

    def _normalize_stage(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        title = str(raw.get("title") or raw.get("id") or "").strip()
        if not title:
            raise ValueError("Stage title is required.")
        stage_id = _slug(str(raw.get("id") or title))
        now = _utc_now()
        return {
            "id": stage_id,
            "title": title,
            "objective": str(raw.get("objective") or "").strip(),
            "status": self._validate_stage_status(str(raw.get("status") or "pending")),
            "acceptance_criteria": _clean_list(raw.get("acceptance_criteria") or []),
            "blocker_summary": str(raw.get("blocker_summary") or "").strip(),
            "completed_summary": str(raw.get("completed_summary") or "").strip(),
            "created_at": str(raw.get("created_at") or now),
            "updated_at": str(raw.get("updated_at") or now),
            "completed_at": str(raw.get("completed_at") or ""),
        }

    def _validate_stage_status(self, status: str) -> str:
        clean = status.strip() or "pending"
        if clean not in STAGE_STATUSES:
            raise ValueError(f"Invalid stage status: {status}")
        return clean

    def _stage_by_id(self, plan: Dict[str, Any], stage_id: str) -> Dict[str, Any]:
        clean_stage_id = _slug(stage_id)
        for stage in plan.get("stages") or []:
            if stage.get("id") == clean_stage_id:
                return stage
        raise ValueError(f"Stage not found: {clean_stage_id}")

    def _active_stage(self, plan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        active_id = str(plan.get("active_stage_id") or "")
        if active_id:
            try:
                return self._stage_by_id(plan, active_id)
            except ValueError:
                pass
        for stage in plan.get("stages") or []:
            if stage.get("status") in {"in_progress", "blocked", "pending"}:
                return stage
        return None

    def _refresh_plan_status(self, plan: Dict[str, Any]) -> None:
        stages = plan.get("stages") or []
        plan["updated_at"] = _utc_now()
        if any(stage.get("status") == "blocked" for stage in stages):
            plan["status"] = "blocked"
            return
        if stages and all(stage.get("status") in {"completed", "skipped"} for stage in stages):
            plan["status"] = "completed"
            plan["completed_at"] = _utc_now()
            return
        plan["status"] = "active"
        if not plan.get("active_stage_id"):
            active = self._active_stage(plan)
            if active:
                plan["active_stage_id"] = active.get("id", "")

    def _write_plan(self, plan: Dict[str, Any]) -> None:
        if str(plan.get("status") or "") not in PLAN_STATUSES:
            raise ValueError(f"Invalid plan status: {plan.get('status')}")
        plan["updated_at"] = _utc_now()
        path = self._plan_dir(str(plan["plan_id"]))
        path.mkdir(parents=True, exist_ok=True)
        (path / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    def _append_blocker(self, plan_id: str, stage_id: str, summary: str, source_event_id: str) -> None:
        blocker = {
            "schema": STAGE_PLAN_SCHEMA_VERSION,
            "id": f"blocker_{uuid.uuid4().hex[:12]}",
            "plan_id": plan_id,
            "stage_id": stage_id,
            "summary": summary,
            "status": "open",
            "source_event_id": source_event_id,
            "created_at": _utc_now(),
            "resolved_at": "",
            "resolution": "",
        }
        self._append_jsonl(self._plan_dir(plan_id) / "blockers.jsonl", blocker)
        self._append_event(plan_id, "blocker_opened", blocker)

    def _append_event(self, plan_id: str, event: str, payload: Dict[str, Any]) -> None:
        entry = {
            "schema": STAGE_PLAN_SCHEMA_VERSION,
            "event": event,
            "time": _utc_now(),
            "plan_id": plan_id,
            "payload": payload,
        }
        self._append_jsonl(self._plan_dir(plan_id) / "events.jsonl", entry)

    def _append_jsonl(self, path: Path, record: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _write_jsonl(self, path: Path, records: List[Dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _read_jsonl(self, path: Path) -> List[Dict[str, Any]]:
        if not path.exists():
            return []
        records: List[Dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            records.append(json.loads(line))
        return records
