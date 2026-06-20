from __future__ import annotations

import argparse
import datetime as _dt
import json
import mimetypes
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

try:
    from .model_committee import default_config_path, load_config
    from .phoenix_autopilot import load_autopilot_config
    from .phoenix_patch_plan import PhoenixPatchPlanStore
    from .phoenix_release import (
        PhoenixReleasePreflight,
        format_autonomy_acceptance_dossier,
        format_release_preflight,
        is_local_only_path,
        is_release_relevant_dirty_path,
        is_runtime_path,
    )
    from .phoenix_research import PhoenixResearchStore
    from .phoenix_stage_plan import PhoenixStagePlanStore
except ImportError:  # pragma: no cover - supports running as a script.
    from model_committee import default_config_path, load_config
    from phoenix_autopilot import load_autopilot_config
    from phoenix_patch_plan import PhoenixPatchPlanStore
    from phoenix_release import (
        PhoenixReleasePreflight,
        format_autonomy_acceptance_dossier,
        format_release_preflight,
        is_local_only_path,
        is_release_relevant_dirty_path,
        is_runtime_path,
    )
    from phoenix_research import PhoenixResearchStore
    from phoenix_stage_plan import PhoenixStagePlanStore


ROOT = Path(__file__).resolve().parent
WEBUI_ROOT = ROOT / "webui"
MAX_EVIDENCE_CHARS = 220_000

SAFE_EVIDENCE_ROOTS = {
    "docs",
    "patch_sessions",
    "research_projects",
    "runs",
    "stage_plans",
    "provider_health",
}
SAFE_EVIDENCE_FILES = {
    "README.md",
    "ROADMAP.md",
    "VERSION_LOG.md",
    "AUTONOMOUS_PROTOCOL.md",
}
BLOCKED_EVIDENCE_PARTS = {
    ".git",
    ".secrets",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
}
BLOCKED_EVIDENCE_FILES = {
    "committee_config.json",
    "committee_config.local.json",
    "deepseek_api_key.txt",
    "autopilot_config.json",
}
TEXT_EVIDENCE_SUFFIXES = {
    ".css",
    ".diff",
    ".html",
    ".js",
    ".json",
    ".log",
    ".md",
    ".patch",
    ".py",
    ".txt",
    ".yaml",
    ".yml",
}


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _json_clone(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _read_json(path: Path) -> Tuple[Dict[str, Any], str]:
    if not path.exists():
        return {}, f"Missing file: {path}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, str(exc)
    if not isinstance(data, dict):
        return {}, f"JSON root is not an object: {path}"
    return data, ""


def _version_key(version: str) -> Tuple[int, int, int, str]:
    clean = str(version or "").strip().lstrip("vV")
    parts = clean.split(".")
    nums: List[int] = []
    for item in parts[:3]:
        try:
            nums.append(int(item))
        except ValueError:
            nums.append(-1)
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2], str(version)


def _compact(value: Any, fallback: str = "") -> str:
    text = str(value or "").strip()
    return text if text else fallback


def semantic_gate_summary_from_patch_loop(result: Dict[str, Any]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "not_evaluated",
        "loop_id": "",
        "iteration": "",
        "session_id": "",
        "required": bool(result.get("semantic_review_required", True)) if isinstance(result, dict) else True,
        "ok": None,
        "verdict": "NO REVIEW",
        "reason": "No Autopilot patch-loop semantic review has run yet.",
        "models": [],
        "dry_run": False,
        "apply_blocked": None,
        "apply_blocked_text": "Not evaluated",
        "evidence_files": [],
    }
    if not isinstance(result, dict):
        return summary

    summary["loop_id"] = str(result.get("loop_id") or "")
    summary["status"] = str(result.get("status") or summary["status"])
    summary["required"] = bool(result.get("semantic_review_required", summary["required"]))
    iterations = [item for item in result.get("iterations") or [] if isinstance(item, dict)]
    latest: Dict[str, Any] = {}
    for item in reversed(iterations):
        if item.get("semantic_review"):
            latest = item
            break
    if not latest:
        if iterations:
            last = iterations[-1]
            summary["iteration"] = str(last.get("iteration") or "")
            summary["session_id"] = str(last.get("session_id") or "")
        next_action = str(result.get("next_action") or "").strip()
        if next_action:
            summary["reason"] = next_action
        return summary

    semantic = latest.get("semantic_review") or {}
    artifacts = (latest.get("artifacts") or {}).get("semantic_review") or {}
    summary["iteration"] = str(latest.get("iteration") or "")
    summary["session_id"] = str(latest.get("session_id") or "")
    summary["required"] = bool(semantic.get("required", summary["required"]))
    summary["ok"] = bool(semantic.get("ok"))
    summary["verdict"] = str(semantic.get("verdict") or "NO_VERDICT").strip().upper()
    summary["reason"] = str(semantic.get("reason") or semantic.get("error") or "(none)").strip()
    summary["models"] = [str(item) for item in semantic.get("models") or [] if str(item).strip()]
    summary["dry_run"] = bool(semantic.get("dry_run"))

    apply_blocked = semantic.get("apply_blocked")
    if apply_blocked is None:
        apply_blocked = bool(summary["required"] and not semantic.get("ok"))
    if str(latest.get("status") or "") == "semantic_review_blocked":
        apply_blocked = True
    summary["apply_blocked"] = bool(apply_blocked)
    summary["apply_blocked_text"] = "Yes" if apply_blocked else "No"

    evidence_files: List[Dict[str, str]] = []
    seen: set[str] = set()

    def add_evidence(label: str, value: Any) -> None:
        path = str(value or "").strip()
        if not path or path in seen:
            return
        seen.add(path)
        evidence_files.append({"label": label, "path": path})

    embedded = semantic.get("evidence_files") or {}
    if isinstance(embedded, dict):
        for key, value in embedded.items():
            add_evidence(str(key), value)
    elif isinstance(embedded, list):
        for idx, value in enumerate(embedded, start=1):
            add_evidence(f"evidence_{idx}", value)
    if isinstance(artifacts, dict):
        for key, value in artifacts.items():
            add_evidence(str(key), value)
    add_evidence("report_path", semantic.get("report_path"))
    summary["evidence_files"] = evidence_files
    return summary


class PhoenixWebState:
    def __init__(self, root: str | Path = ROOT) -> None:
        self.root = Path(root).resolve()
        self.config_path = self.root / default_config_path().name
        self.autopilot_config_path = self.root / "autopilot_config.json"

    def state(self) -> Dict[str, Any]:
        config = self.config_summary()
        autopilot = self.autopilot_state()
        git = self.git_state()
        release = self.release_state(git, autopilot)
        queue = self.queue_state()
        patch_loop = self.patch_loop_state()
        research = self.research_state()
        stage_plan = self.stage_plan_state()
        evidence = self.evidence_state(release, queue, patch_loop, research, stage_plan)
        state = {
            "schema": "phoenix_web_state_v1",
            "generated_at": _utc_now(),
            "root": str(self.root),
            "config": config,
            "autopilot": autopilot,
            "git": git,
            "release": release,
            "queue": queue,
            "patch_loop": patch_loop,
            "semantic_gate": patch_loop.get("semantic_gate") or {},
            "research": research,
            "stage_plan": stage_plan,
            "evidence": evidence,
        }
        state["graph"] = self.graph_state(state)
        return state

    def config_summary(self) -> Dict[str, Any]:
        try:
            config = load_config(self.config_path)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "providers": [], "models": []}

        providers = []
        for provider_id, provider in sorted((config.get("providers") or {}).items()):
            provider = provider or {}
            key_sources = []
            if str(provider.get("api_key") or "").strip():
                key_sources.append("inline")
            env_name = str(provider.get("api_key_env") or "").strip()
            if env_name:
                key_sources.append(f"env:{env_name}")
            key_file = str(provider.get("api_key_file") or "").strip()
            if key_file:
                path = Path(key_file)
                if not path.is_absolute():
                    path = self.root / path
                key_sources.append("file:present" if path.exists() else "file:missing")
            providers.append(
                {
                    "id": provider_id,
                    "type": provider.get("type", ""),
                    "base_url": provider.get("base_url", ""),
                    "local": bool(provider.get("local")),
                    "modalities": provider.get("modalities") or [],
                    "capabilities": provider.get("capabilities") or [],
                    "cost_posture": provider.get("cost_posture", ""),
                    "reliability": provider.get("reliability", ""),
                    "key_configured": bool(key_sources),
                    "key_sources": key_sources,
                }
            )

        models = []
        for alias, model in sorted((config.get("models") or {}).items()):
            model = model or {}
            models.append(
                {
                    "alias": alias,
                    "provider": model.get("provider", ""),
                    "model": model.get("model", ""),
                    "roles": model.get("roles") or [],
                    "modalities": model.get("modalities") or [],
                    "capabilities": model.get("capabilities") or [],
                    "cost_posture": model.get("cost_posture", ""),
                }
            )
        return {
            "ok": True,
            "provider_count": len(providers),
            "model_count": len(models),
            "providers": providers,
            "models": models,
            "settings": {
                "language": ((config.get("settings") or {}).get("language") or ""),
                "max_workers": ((config.get("settings") or {}).get("max_workers") or ""),
                "timeout_seconds": ((config.get("settings") or {}).get("timeout_seconds") or ""),
            },
        }

    def autopilot_state(self) -> Dict[str, Any]:
        try:
            config = load_autopilot_config(self.autopilot_config_path)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "config": {}}
        safe_keys = [
            "active_stage",
            "target_version",
            "allow_remote_calls",
            "require_deepseek",
            "allow_git_commit",
            "allow_git_tag",
            "patch_loop_enabled",
            "patch_loop_max_iterations",
            "patch_loop_allow_apply",
            "patch_loop_require_approval",
            "patch_loop_auto_repair",
            "patch_loop_max_repair_attempts",
            "patch_loop_semantic_review_required",
            "patch_loop_research_memory_enabled",
            "patch_loop_memory_lookup_enabled",
            "patch_loop_eval_regression_enabled",
            "patch_loop_eval_regression_blocking",
            "models",
            "patch_loop_models",
            "patch_loop_semantic_review_models",
        ]
        return {
            "ok": True,
            "path": "autopilot_config.json",
            "config": {key: _json_clone(config.get(key)) for key in safe_keys},
        }

    def git_state(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "ok": True,
            "branch": "",
            "head": "",
            "tags_at_head": [],
            "latest_tag": "",
            "previous_tag": "",
            "dirty": {"release_relevant": [], "local_only": [], "runtime": [], "other": []},
            "errors": [],
        }
        branch = self._git(["branch", "--show-current"])
        data["branch"] = branch[0].strip() if branch[1] == 0 else ""
        head = self._git(["rev-parse", "--short", "HEAD"])
        data["head"] = head[0].strip() if head[1] == 0 else ""
        tags_at_head = self._git(["tag", "--points-at", "HEAD"])
        data["tags_at_head"] = [item.strip() for item in tags_at_head[0].splitlines() if item.strip()] if tags_at_head[1] == 0 else []
        tags = self._git(["tag", "--list", "v*"])
        versions = sorted([item.strip() for item in tags[0].splitlines() if item.strip()], key=_version_key)
        if versions:
            data["latest_tag"] = versions[-1]
            data["previous_tag"] = versions[-2] if len(versions) >= 2 else ""
        try:
            preflight = PhoenixReleasePreflight(self.root)
            for item in preflight.status_items():
                path = item.path
                if is_local_only_path(path):
                    data["dirty"]["local_only"].append(path)
                elif is_runtime_path(path):
                    data["dirty"]["runtime"].append(path)
                elif is_release_relevant_dirty_path(path):
                    data["dirty"]["release_relevant"].append(path)
                else:
                    data["dirty"]["other"].append(path)
        except Exception as exc:
            data["ok"] = False
            data["errors"].append(str(exc))
        return data

    def release_state(self, git: Dict[str, Any], autopilot: Dict[str, Any]) -> Dict[str, Any]:
        config = autopilot.get("config") or {}
        official_version = str(git.get("latest_tag") or "").strip()
        target_version = str(config.get("target_version") or official_version or "").strip()
        preflight_version = official_version or target_version
        preflight_result: Dict[str, Any] = {}
        preflight_text = ""
        errors: List[str] = []
        if preflight_version:
            try:
                preflight_result = PhoenixReleasePreflight(self.root).evaluate(preflight_version)
                preflight_text = format_release_preflight(preflight_result)
            except Exception as exc:
                errors.append(str(exc))
        acceptance_preview: Dict[str, Any] = {}
        if preflight_version:
            try:
                acceptance_preview = PhoenixReleasePreflight(self.root).build_autonomy_acceptance_dossier(
                    preflight_version,
                    baseline_version=str(git.get("previous_tag") or ""),
                )
            except Exception as exc:
                errors.append(str(exc))
        latest_acceptance = self._latest_acceptance_dossier()
        return {
            "ok": not errors,
            "errors": errors,
            "official_version": official_version,
            "target_version": target_version,
            "preflight_version": preflight_version,
            "preflight": preflight_result,
            "preflight_text": preflight_text,
            "acceptance_preview": acceptance_preview,
            "latest_acceptance": latest_acceptance,
            "release_docs": self._release_doc_state(preflight_version),
        }

    def queue_state(self) -> Dict[str, Any]:
        queue_path = self.root / "patch_sessions" / "work_order_queue" / "latest.json"
        dossier_path = self.root / "patch_sessions" / "work_order_queue" / "latest_dossier.json"
        queue, queue_error = _read_json(queue_path)
        dossier, dossier_error = _read_json(dossier_path)
        items = [item for item in queue.get("items") or [] if isinstance(item, dict)]
        status_counts: Dict[str, int] = {}
        for item in items:
            status = str(item.get("status") or "unknown")
            status_counts[status] = status_counts.get(status, 0) + 1
        return {
            "exists": bool(queue),
            "path": self._rel(queue_path) if queue_path.exists() else "patch_sessions/work_order_queue/latest.json",
            "error": "" if queue else queue_error,
            "queue": queue,
            "dossier": dossier,
            "dossier_error": "" if dossier else dossier_error,
            "status_counts": status_counts,
            "task_count": len(items),
            "blocker_count": len(queue.get("blockers") or []),
        }

    def patch_loop_state(self) -> Dict[str, Any]:
        path = self.root / "patch_sessions" / "autopilot_loops" / "latest.json"
        loop, error = _read_json(path)
        semantic = semantic_gate_summary_from_patch_loop(loop) if loop else semantic_gate_summary_from_patch_loop({})
        return {
            "exists": bool(loop),
            "path": self._rel(path) if path.exists() else "patch_sessions/autopilot_loops/latest.json",
            "error": "" if loop else error,
            "loop": loop,
            "semantic_gate": semantic,
        }

    def research_state(self) -> Dict[str, Any]:
        store = PhoenixResearchStore(self.root)
        try:
            projects = store.list_projects()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "projects": [], "totals": {}, "recent_records": []}
        summaries = []
        totals: Dict[str, int] = {}
        recent: List[Dict[str, Any]] = []
        for project in projects[:12]:
            project_id = str(project.get("project_id") or "")
            try:
                summary = store.project_summary(project_id)
            except Exception:
                continue
            counts = summary.get("counts") or {}
            for key, value in counts.items():
                totals[key] = totals.get(key, 0) + int(value or 0)
            summaries.append(summary)
            for kind in ("failures", "decisions", "evidence", "eval_cases", "hypotheses"):
                try:
                    for record in store.read_records(project_id, kind)[-3:]:
                        recent.append(
                            {
                                "project_id": project_id,
                                "kind": kind,
                                "id": record.get("id", ""),
                                "created_at": record.get("created_at", ""),
                                "summary": self._record_summary(record),
                                "source_path": record.get("source_path", ""),
                            }
                        )
                except Exception:
                    continue
        recent = sorted(recent, key=lambda item: str(item.get("created_at") or ""), reverse=True)[:12]
        return {"ok": True, "projects": summaries, "totals": totals, "recent_records": recent}

    def stage_plan_state(self) -> Dict[str, Any]:
        store = PhoenixStagePlanStore(self.root)
        try:
            plans = store.list_plans()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "plans": [], "latest": {}}
        latest_state: Dict[str, Any] = {}
        if plans:
            plan_id = str(plans[0].get("plan_id") or "")
            try:
                latest_state = store.current_state(plan_id)
            except Exception:
                latest_state = {}
        return {"ok": True, "plans": plans[:8], "latest": latest_state}

    def evidence_state(
        self,
        release: Dict[str, Any],
        queue: Dict[str, Any],
        patch_loop: Dict[str, Any],
        research: Dict[str, Any],
        stage_plan: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        evidence: List[Dict[str, Any]] = []
        seen: set[str] = set()

        def add(label: str, path: Any, kind: str) -> None:
            rel = self._try_rel(path)
            if not rel or rel in seen:
                return
            exists = (self.root / rel).exists()
            if not exists:
                return
            seen.add(rel)
            evidence.append({"label": label, "path": rel, "kind": kind, "exists": exists})

        for item in (release.get("release_docs") or {}).values():
            add(str(item.get("label") or "release_doc"), item.get("path"), "release")
        latest_acceptance = release.get("latest_acceptance") or {}
        add("acceptance_dossier_json", latest_acceptance.get("json_path"), "release")
        add("acceptance_dossier_markdown", latest_acceptance.get("summary_path"), "release")

        add("work_order_queue", queue.get("path"), "queue")
        dossier = queue.get("dossier") or {}
        add("work_order_queue_dossier", dossier.get("dossier_path") or "patch_sessions/work_order_queue/latest_dossier.json", "queue")

        add("patch_loop", patch_loop.get("path"), "patch_loop")
        semantic = patch_loop.get("semantic_gate") or {}
        for item in semantic.get("evidence_files") or []:
            add(str(item.get("label") or "semantic_evidence"), item.get("path"), "semantic")

        for record in research.get("recent_records") or []:
            add(f"research_{record.get('kind')}", record.get("source_path"), "research")

        latest_stage = stage_plan.get("latest") or {}
        add("stage_plan", latest_stage.get("plan_path"), "stage_plan")
        return evidence[:80]

    def graph_state(self, state: Dict[str, Any]) -> Dict[str, Any]:
        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, str]] = []
        seen: set[str] = set()

        def add_node(node_id: str, label: str, node_type: str, status: str, detail: str = "", meta: Optional[Dict[str, Any]] = None) -> None:
            if node_id in seen:
                return
            seen.add(node_id)
            nodes.append(
                {
                    "id": node_id,
                    "label": label,
                    "type": node_type,
                    "status": status or "neutral",
                    "detail": detail,
                    "meta": meta or {},
                }
            )

        def add_edge(source: str, target: str, label: str = "") -> None:
            if source in seen and target in seen:
                edges.append({"source": source, "target": target, "label": label})

        git = state.get("git") or {}
        release = state.get("release") or {}
        queue = state.get("queue") or {}
        semantic = state.get("semantic_gate") or {}
        research = state.get("research") or {}
        stage = state.get("stage_plan") or {}
        config = state.get("config") or {}

        add_node("repo", "Phoenix repo", "core", "ok", f"{git.get('branch') or '(detached)'} @ {git.get('head') or '?'}")
        add_node("config", "Model routing", "core", "ok" if config.get("ok") else "blocked", f"{config.get('model_count', 0)} models")
        latest = str(git.get("latest_tag") or "v2.9")
        add_node("tag", f"Safe anchor {latest}", "release", "ok", "Rollback point")
        add_node(
            "release",
            "Release evidence",
            "release",
            "ok" if release.get("preflight") else "pending",
            f"Preflight: {release.get('preflight_version') or '(none)'}",
        )
        add_node("webui", "Web command center", "core", "running", "React + Canvas")
        add_edge("repo", "config", "loads")
        add_edge("repo", "tag", "preserves")
        add_edge("repo", "webui", "serves")
        add_edge("release", "tag", "checks")

        latest_stage = (stage.get("latest") or {}).get("active_stage") or {}
        add_node(
            "stage",
            "Stage plan",
            "queue",
            str(latest_stage.get("status") or (stage.get("latest") or {}).get("status") or "pending"),
            str(latest_stage.get("title") or (stage.get("latest") or {}).get("title") or "No local plan"),
        )
        add_edge("config", "stage", "targets")

        queue_data = queue.get("queue") or {}
        queue_status = str(queue_data.get("status") or ("empty" if not queue.get("exists") else "unknown"))
        add_node("queue", "Work Order queue", "queue", queue_status, f"{queue.get('task_count', 0)} tasks")
        add_edge("stage", "queue", "feeds")
        for item in queue_data.get("items") or []:
            if not isinstance(item, dict):
                continue
            task_id = f"task:{item.get('task_id') or item.get('work_order_id')}"
            add_node(
                task_id,
                f"Task #{item.get('position') or '?'}",
                "task",
                str(item.get("status") or "queued"),
                str(item.get("work_order_id") or ""),
                {"blockers": item.get("blockers") or [], "evidence_chain": item.get("evidence_chain") or []},
            )
            add_edge("queue", task_id, "orders")

        verdict = str(semantic.get("verdict") or "NO REVIEW")
        semantic_status = "ok" if verdict == "APPROVE" else ("blocked" if semantic.get("apply_blocked") else "pending")
        add_node("semantic", "Semantic Gate", "semantic", semantic_status, verdict, semantic)
        add_edge("queue", "semantic", "reviews")
        for item in queue_data.get("items") or []:
            task_id = f"task:{item.get('task_id') or item.get('work_order_id')}"
            add_edge(task_id, "semantic", "evidence")

        totals = research.get("totals") or {}
        memory_count = sum(int(value or 0) for value in totals.values())
        add_node("memory", "Research Memory", "memory", "ok" if memory_count else "pending", f"{memory_count} records")
        add_edge("semantic", "memory", "records")
        add_edge("memory", "queue", "informs")

        acceptance = release.get("acceptance_preview") or {}
        add_node(
            "acceptance",
            "Acceptance dossier",
            "release",
            str(acceptance.get("readiness") or "pending"),
            f"{acceptance.get('completion_percent', 0)}%",
        )
        add_edge("memory", "acceptance", "summarizes")
        add_edge("acceptance", "release", "gates")
        return {"nodes": nodes, "edges": edges}

    def read_evidence(self, raw_path: str) -> Dict[str, Any]:
        try:
            path, rel = self._safe_evidence_path(raw_path)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "path": raw_path}
        if not path.exists():
            return {"ok": False, "error": "Evidence file does not exist.", "path": rel}
        if path.suffix.lower() not in TEXT_EVIDENCE_SUFFIXES:
            return {"ok": False, "error": f"Unsupported evidence file type: {path.suffix}", "path": rel}
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            return {"ok": False, "error": str(exc), "path": rel}
        truncated = len(text) > MAX_EVIDENCE_CHARS
        if truncated:
            text = text[:MAX_EVIDENCE_CHARS] + "\n\n[truncated]"
        return {"ok": True, "path": rel, "content": text, "truncated": truncated, "size": path.stat().st_size}

    def release_preflight(self, version: str = "") -> Dict[str, Any]:
        git = self.git_state()
        version = version.strip() or str(git.get("latest_tag") or "").strip()
        if not version:
            return {"ok": False, "error": "No release version was provided and no v* tag was found."}
        preflight = PhoenixReleasePreflight(self.root).evaluate(version)
        return {
            "ok": not preflight.get("blockers"),
            "version": version,
            "preflight": preflight,
            "text": format_release_preflight(preflight),
        }

    def generate_acceptance_dossier(self, version: str = "", baseline_version: str = "") -> Dict[str, Any]:
        git = self.git_state()
        version = version.strip() or str(git.get("latest_tag") or "").strip()
        baseline_version = baseline_version.strip() or str(git.get("previous_tag") or "").strip()
        if not version:
            return {"ok": False, "error": "No release version was provided and no v* tag was found."}
        preflight = PhoenixReleasePreflight(self.root)
        dossier = preflight.build_autonomy_acceptance_dossier(version, baseline_version=baseline_version)
        paths = preflight.write_autonomy_acceptance_dossier(dossier)
        return {
            "ok": True,
            "version": version,
            "baseline_version": baseline_version,
            "dossier": dossier,
            "paths": {key: self._rel(Path(value)) for key, value in paths.items()},
            "text": format_autonomy_acceptance_dossier(dossier),
        }

    def generate_queue_dossier(self) -> Dict[str, Any]:
        store = PhoenixPatchPlanStore(self.root)
        try:
            queue = store.read_latest_work_order_queue()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "status": "blocked"}
        dossier = store.build_work_order_queue_dossier(queue)
        paths = store.write_work_order_queue_dossier(dossier)
        return {
            "ok": True,
            "dossier": dossier,
            "paths": {key: self._rel(Path(value)) for key, value in paths.items()},
            "text": store.format_work_order_queue_dossier_markdown(dossier),
        }

    def _git(self, args: List[str]) -> Tuple[str, int]:
        try:
            completed = subprocess.run(["git", *args], cwd=str(self.root), capture_output=True, text=True, check=False)
        except Exception as exc:
            return str(exc), 1
        return completed.stdout if completed.returncode == 0 else (completed.stderr or completed.stdout), completed.returncode

    def _latest_acceptance_dossier(self) -> Dict[str, str]:
        root = self.root / "docs" / "autopilot" / "acceptance"
        if not root.exists():
            return {}
        candidates = sorted(root.glob("*/dossier.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        if not candidates:
            return {}
        json_path = candidates[0]
        md_path = json_path.with_name("dossier.md")
        return {
            "json_path": self._rel(json_path),
            "summary_path": self._rel(md_path) if md_path.exists() else "",
            "version": json_path.parent.name,
        }

    def _release_doc_state(self, version: str) -> Dict[str, Dict[str, Any]]:
        if not version:
            return {}
        docs = {
            "release": self.root / "docs" / "releases" / f"{version}.md",
            "verification": self.root / "docs" / "verification" / f"{version}.md",
            "committee_review": self.root / "docs" / "committee_reviews" / f"{version}-final.md",
        }
        return {
            key: {
                "label": key,
                "path": self._rel(path),
                "exists": path.exists(),
                "size": path.stat().st_size if path.exists() else 0,
            }
            for key, path in docs.items()
        }

    def _record_summary(self, record: Dict[str, Any]) -> str:
        for key in ("summary", "decision", "statement", "task", "input", "question", "content"):
            text = str(record.get(key) or "").strip()
            if text:
                return text[:220]
        return str(record.get("id") or "")

    def _try_rel(self, raw: Any) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        path = Path(text)
        if not path.is_absolute():
            path = self.root / path
        try:
            return self._rel(path)
        except Exception:
            return ""

    def _rel(self, path: Path) -> str:
        resolved = Path(path).resolve()
        return resolved.relative_to(self.root).as_posix()

    def _safe_evidence_path(self, raw: str) -> Tuple[Path, str]:
        text = unquote(str(raw or "")).strip()
        if not text:
            raise ValueError("Evidence path is required.")
        path = Path(text)
        if not path.is_absolute():
            path = self.root / path
        resolved = path.resolve()
        try:
            rel_path = resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("Evidence path escapes Phoenix root.") from exc
        rel = rel_path.as_posix()
        parts = set(rel_path.parts)
        if parts & BLOCKED_EVIDENCE_PARTS:
            raise ValueError("Evidence path is inside a blocked runtime/tooling directory.")
        if rel_path.name in BLOCKED_EVIDENCE_FILES:
            raise ValueError("Evidence viewer refuses to expose local config or secrets.")
        if rel_path.parts:
            top = rel_path.parts[0]
            if top not in SAFE_EVIDENCE_ROOTS and rel not in SAFE_EVIDENCE_FILES:
                raise ValueError("Evidence path is not in an approved evidence location.")
        return resolved, rel


def _read_request_json(handler: BaseHTTPRequestHandler) -> Dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or "0")
    if length <= 0:
        return {}
    raw = handler.rfile.read(length).decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def make_handler(root: Path, static_root: Path) -> type[BaseHTTPRequestHandler]:
    state_provider = PhoenixWebState(root)

    class PhoenixWebHandler(BaseHTTPRequestHandler):
        server_version = "PhoenixWeb/0.1"

        def do_GET(self) -> None:  # noqa: N802 - stdlib handler API.
            parsed = urlparse(self.path)
            if parsed.path == "/api/state":
                return self._send_json(state_provider.state())
            if parsed.path == "/api/evidence":
                query = parse_qs(parsed.query)
                return self._send_json(state_provider.read_evidence((query.get("path") or [""])[0]))
            return self._serve_static(parsed.path)

        def do_POST(self) -> None:  # noqa: N802 - stdlib handler API.
            parsed = urlparse(self.path)
            data = _read_request_json(self)
            try:
                if parsed.path == "/api/actions/release-preflight":
                    result = state_provider.release_preflight(str(data.get("version") or ""))
                elif parsed.path == "/api/actions/generate-acceptance-dossier":
                    result = state_provider.generate_acceptance_dossier(
                        str(data.get("version") or ""),
                        baseline_version=str(data.get("baseline_version") or ""),
                    )
                elif parsed.path == "/api/actions/generate-queue-dossier":
                    result = state_provider.generate_queue_dossier()
                else:
                    self.send_error(404, "Unknown API action.")
                    return
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            return self._send_json(result)

        def log_message(self, format: str, *args: Any) -> None:
            stamp = _dt.datetime.now().strftime("%H:%M:%S")
            print(f"[{stamp}] {self.address_string()} {format % args}")

        def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _serve_static(self, raw_path: str) -> None:
            rel = raw_path.lstrip("/") or "index.html"
            if rel.endswith("/"):
                rel += "index.html"
            candidate = (static_root / rel).resolve()
            try:
                candidate.relative_to(static_root.resolve())
            except ValueError:
                self.send_error(403, "Static path escapes webui root.")
                return
            if not candidate.exists() or not candidate.is_file():
                candidate = static_root / "index.html"
            try:
                body = candidate.read_bytes()
            except Exception as exc:
                self.send_error(500, str(exc))
                return
            content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return PhoenixWebHandler


def run_server(host: str, port: int, *, open_browser: bool = False) -> None:
    handler = make_handler(ROOT, WEBUI_ROOT)
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
    print(f"Phoenix Web UI running at {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Phoenix Web UI.")
    finally:
        server.server_close()


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local Phoenix React/Canvas web UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open the UI in the default browser.")
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv)
    run_server(args.host, args.port, open_browser=bool(args.open))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
