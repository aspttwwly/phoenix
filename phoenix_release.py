from __future__ import annotations

import datetime as _dt
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LOCAL_ONLY_DIRTY_PATHS = {
    "autopilot_config.json",
    "committee_config.json",
    "committee_config.local.json",
    "deepseek_api_key.txt",
}
RUNTIME_DIRTY_PREFIXES = (
    ".model_committee_backups/",
    "captures/",
    "chat_sessions/",
    "patch_sessions/",
    "provider_health/",
    "runs/",
    "stage_plans/",
)
RELEASE_RELEVANT_SUFFIXES = (
    ".bat",
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".ts",
    ".tsx",
    ".yaml",
    ".yml",
)
AUTONOMY_ACCEPTANCE_DOSSIER_SCHEMA_VERSION = "phoenix_autonomy_acceptance_dossier_v1"


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


@dataclass
class GitStatusItem:
    code: str
    path: str


def normalize_status_path(raw: str) -> str:
    path = raw[3:].strip()
    if " -> " in path:
        path = path.split(" -> ", 1)[1].strip()
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    return path.replace("\\", "/")


def is_runtime_path(path: str) -> bool:
    return path.startswith(RUNTIME_DIRTY_PREFIXES)


def is_local_only_path(path: str) -> bool:
    return path in LOCAL_ONLY_DIRTY_PATHS


def is_release_relevant_dirty_path(path: str) -> bool:
    if not path:
        return False
    if is_local_only_path(path) or is_runtime_path(path):
        return False
    return Path(path).suffix.lower() in RELEASE_RELEVANT_SUFFIXES


class PhoenixReleasePreflight:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def run_git(self, args: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            ["git", *args],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            check=False,
        )
        if check and completed.returncode != 0:
            raise RuntimeError((completed.stderr or completed.stdout or f"git {' '.join(args)} failed").strip())
        return completed

    def status_items(self) -> list[GitStatusItem]:
        status = self.run_git(
            ["-c", "core.quotePath=false", "status", "--porcelain=v1", "--untracked-files=all"],
            check=True,
        ).stdout.splitlines()
        items: list[GitStatusItem] = []
        for line in status:
            if len(line) < 4:
                continue
            items.append(GitStatusItem(code=line[:2], path=normalize_status_path(line)))
        return items

    def head_commit(self) -> str:
        return self.run_git(["rev-parse", "--short", "HEAD"], check=True).stdout.strip()

    def tag_exists(self, version: str) -> bool:
        return bool(self.run_git(["tag", "--list", version], check=True).stdout.strip())

    def tag_points_at_head(self, version: str) -> bool:
        tags = self.run_git(["tag", "--points-at", "HEAD"], check=True).stdout.splitlines()
        return version in {item.strip() for item in tags}

    def draft_paths(self, version: str) -> dict[str, str]:
        return {
            "release": f"docs/releases/{version}-draft.md",
            "verification": f"docs/verification/{version}-draft.md",
            "committee_review": f"docs/committee_reviews/{version}-draft.md",
        }

    def official_paths(self, version: str) -> dict[str, str]:
        return {
            "release": f"docs/releases/{version}.md",
            "verification": f"docs/verification/{version}.md",
            "committee_review": f"docs/committee_reviews/{version}-final.md",
        }

    def build_autonomy_acceptance_dossier(
        self,
        version: str,
        *,
        baseline_version: str = "",
        scope_note: str = "",
    ) -> dict[str, Any]:
        version = version.strip()
        baseline_version = baseline_version.strip()
        capability_matrix = self._autonomy_capability_matrix()
        passed = sum(1 for item in capability_matrix if item.get("ok"))
        total = len(capability_matrix)
        completion_percent = round((passed / total) * 100, 1) if total else 0.0
        target_preflight = self.evaluate(version) if version else {}
        target_drafts = self.draft_paths(version) if version else {}
        target_official = self.official_paths(version) if version else {}
        baseline_official = self.official_paths(baseline_version) if baseline_version else {}
        release_state = {
            "target_version": version,
            "target_tag_exists": self.tag_exists(version) if version else False,
            "target_tag_points_at_head": self.tag_points_at_head(version)
            if version and self.tag_exists(version)
            else False,
            "target_drafts": self._path_state(target_drafts),
            "target_official": self._path_state(target_official),
            "baseline_version": baseline_version,
            "baseline_tag_exists": self.tag_exists(baseline_version) if baseline_version else False,
            "baseline_official": self._path_state(baseline_official),
        }
        missing_capabilities = [item["name"] for item in capability_matrix if not item.get("ok")]
        warnings = list(target_preflight.get("warnings") or [])
        if not release_state["target_tag_exists"]:
            warnings.append(f"Target release tag is not present yet: {version}")
        missing_target_drafts = [
            item.get("path") for item in release_state["target_drafts"].values() if not item.get("exists")
        ]
        if missing_target_drafts:
            warnings.append(
                "Target draft evidence is missing: " + ", ".join(str(item) for item in missing_target_drafts)
            )
        if baseline_version and not release_state["baseline_tag_exists"]:
            warnings.append(f"Baseline release tag is not present: {baseline_version}")
        blockers = [f"Missing closure capability: {item}" for item in missing_capabilities]
        readiness = "complete" if not blockers and completion_percent >= 100.0 else "incomplete"
        if blockers:
            next_action = "Implement missing closure capabilities before declaring Phoenix complete."
        elif not release_state["target_tag_exists"]:
            next_action = f"Commit the {version} candidate and run the live release gate."
        else:
            next_action = "Phoenix autonomy closure is accepted for the scoped target."
        return {
            "schema": AUTONOMY_ACCEPTANCE_DOSSIER_SCHEMA_VERSION,
            "created_at": _utc_now(),
            "version": version,
            "baseline_version": baseline_version,
            "scope": scope_note.strip()
            or "Local-first Phoenix autonomy closure; GPT provider integration remains explicitly deferred.",
            "readiness": readiness,
            "completion_percent": completion_percent,
            "capability_score": {"passed": passed, "total": total},
            "capability_matrix": capability_matrix,
            "release_state": release_state,
            "preflight": target_preflight,
            "blockers": blockers,
            "warnings": warnings,
            "next_action": next_action,
        }

    def write_autonomy_acceptance_dossier(self, dossier: dict[str, Any]) -> dict[str, str]:
        version = str(dossier.get("version") or "phoenix").strip().replace("/", "-").replace("\\", "-")
        dossier_dir = (self.root / "docs" / "autopilot" / "acceptance" / version).resolve()
        try:
            dossier_dir.relative_to((self.root / "docs" / "autopilot" / "acceptance").resolve())
        except ValueError as exc:
            raise ValueError("Acceptance dossier path escapes managed docs/autopilot/acceptance root.") from exc
        dossier_dir.mkdir(parents=True, exist_ok=True)
        json_path = dossier_dir / "dossier.json"
        md_path = dossier_dir / "dossier.md"
        json_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(format_autonomy_acceptance_dossier(dossier), encoding="utf-8")
        return {
            "json_path": str(json_path),
            "summary_path": str(md_path),
        }

    def _path_state(self, paths: dict[str, str]) -> dict[str, dict[str, Any]]:
        return {name: {"path": path, "exists": (self.root / path).exists()} for name, path in paths.items()}

    def _autonomy_capability_matrix(self) -> list[dict[str, Any]]:
        checks = [
            {
                "name": "Patch Work Orders",
                "file": "phoenix_patch_plan.py",
                "tokens": ["build_work_order", "patch_lab_inputs"],
            },
            {
                "name": "Autopilot Patch/Repair Loop",
                "file": "phoenix_autopilot.py",
                "tokens": ["run_patch_repair_loop", "patch_loop_auto_repair"],
            },
            {
                "name": "Semantic Gate",
                "file": "phoenix_autopilot.py",
                "tokens": ["_run_patch_semantic_review", "patch_loop_semantic_review_required"],
            },
            {
                "name": "Work Order Queue",
                "file": "phoenix_patch_plan.py",
                "tokens": ["build_work_order_queue", "WORK_ORDER_QUEUE_SCHEMA_VERSION"],
            },
            {
                "name": "Queue Recovery",
                "file": "phoenix_autopilot.py",
                "tokens": ["retry_work_order_queue_task", "skip_work_order_queue_task", "resume_work_order_queue"],
            },
            {
                "name": "Queue Dossier",
                "file": "phoenix_patch_plan.py",
                "tokens": ["build_work_order_queue_dossier", "WORK_ORDER_QUEUE_DOSSIER_SCHEMA_VERSION"],
            },
            {
                "name": "Research Memory Capture",
                "file": "phoenix_autopilot.py",
                "tokens": ["_record_patch_loop_research_memory", "PhoenixResearchStore"],
            },
            {
                "name": "Research Memory Feedback",
                "file": "phoenix_autopilot.py",
                "tokens": ["_patch_loop_memory_context", "_format_patch_loop_memory_prompt"],
            },
            {
                "name": "Research Memory Deduping",
                "file": "phoenix_autopilot.py",
                "tokens": ["_research_record_fingerprint", "deduped_count"],
            },
            {
                "name": "Candidate Commit Automation",
                "file": "candidate_commit.py",
                "tokens": ["commit_candidate", "run_local_verification"],
            },
            {
                "name": "Release Gate Automation",
                "file": "release_gate.py",
                "tokens": ["run_release_gate", "promote_text"],
            },
            {
                "name": "Autonomy Acceptance Dossier",
                "file": "phoenix_release.py",
                "tokens": ["build_autonomy_acceptance_dossier", "AUTONOMY_ACCEPTANCE_DOSSIER_SCHEMA_VERSION"],
            },
        ]
        results: list[dict[str, Any]] = []
        for check in checks:
            rel_path = str(check["file"])
            path = self.root / rel_path
            text = ""
            if path.exists():
                text = path.read_text(encoding="utf-8", errors="replace")
            missing = [token for token in check["tokens"] if token not in text]
            results.append(
                {
                    "name": check["name"],
                    "path": rel_path,
                    "ok": path.exists() and not missing,
                    "missing_tokens": missing,
                }
            )
        return results

    def evaluate(self, version: str) -> dict[str, Any]:
        blockers: list[str] = []
        warnings: list[str] = []
        status_items = self.status_items()
        relevant_dirty = sorted({item.path for item in status_items if is_release_relevant_dirty_path(item.path)})
        local_only_dirty = sorted({item.path for item in status_items if is_local_only_path(item.path)})
        runtime_dirty = sorted({item.path for item in status_items if is_runtime_path(item.path)})
        other_dirty = sorted(
            {
                item.path
                for item in status_items
                if item.path not in relevant_dirty
                and item.path not in local_only_dirty
                and item.path not in runtime_dirty
            }
        )

        if not version.startswith("v"):
            blockers.append("Target version must look like v1.4.")

        draft_paths = self.draft_paths(version)
        missing_drafts = [path for path in draft_paths.values() if not (self.root / path).exists()]
        if missing_drafts:
            blockers.append("Missing draft release files: " + ", ".join(missing_drafts))

        tag_exists = self.tag_exists(version) if version else False
        if tag_exists:
            blockers.append(f"Git tag already exists: {version}")

        if relevant_dirty:
            blockers.append(
                "Release-relevant files are uncommitted. Commit the candidate implementation before running the release gate."
            )
        if local_only_dirty:
            warnings.append("Local-only config changes are present and ignored: " + ", ".join(local_only_dirty))
        if runtime_dirty:
            warnings.append("Runtime evidence folders are present and ignored.")
        if other_dirty:
            warnings.append("Non-release dirty paths are present: " + ", ".join(other_dirty))

        return {
            "version": version,
            "ok": not blockers,
            "head": self.head_commit(),
            "tag_exists": tag_exists,
            "tag_points_at_head": self.tag_points_at_head(version) if tag_exists else False,
            "draft_paths": {
                name: {"path": path, "exists": (self.root / path).exists()} for name, path in draft_paths.items()
            },
            "official_paths": {
                name: {"path": path, "exists": (self.root / path).exists()}
                for name, path in self.official_paths(version).items()
            },
            "dirty": {
                "release_relevant": relevant_dirty,
                "local_only": local_only_dirty,
                "runtime": runtime_dirty,
                "other": other_dirty,
            },
            "blockers": blockers,
            "warnings": warnings,
            "next_action": "Run release gate." if not blockers else "Resolve blockers before release gate.",
        }

    def assert_ready(self, version: str) -> dict[str, Any]:
        result = self.evaluate(version)
        if result["ok"]:
            return result
        formatted = "\n".join(f"- {item}" for item in result["blockers"])
        dirty = "\n".join(f"- {path}" for path in result["dirty"]["release_relevant"])
        detail = f"\nRelevant dirty paths:\n{dirty}" if dirty else ""
        raise RuntimeError(f"Release preflight failed for {version}.\n{formatted}{detail}")


def format_release_preflight(result: dict[str, Any]) -> str:
    lines = [
        "# Phoenix Release Preflight",
        "",
        f"Version: {result.get('version')}",
        f"Status: {'READY' if result.get('ok') else 'BLOCKED'}",
        f"HEAD: {result.get('head')}",
        f"Tag exists: {result.get('tag_exists')}",
        f"Tag points at HEAD: {result.get('tag_points_at_head')}",
        "",
        "Draft files:",
    ]
    for item in (result.get("draft_paths") or {}).values():
        lines.append(f"- {item.get('path')}: {'OK' if item.get('exists') else 'MISSING'}")
    lines.extend(["", "Release-relevant dirty paths:"])
    lines.extend([f"- {path}" for path in result.get("dirty", {}).get("release_relevant", [])] or ["- none"])
    warnings = result.get("warnings") or []
    if warnings:
        lines.extend(["", "Warnings:"])
        lines.extend(f"- {item}" for item in warnings)
    blockers = result.get("blockers") or []
    if blockers:
        lines.extend(["", "Blockers:"])
        lines.extend(f"- {item}" for item in blockers)
    lines.extend(["", f"Next action: {result.get('next_action')}"])
    return "\n".join(lines).rstrip()


def format_autonomy_acceptance_dossier(dossier: dict[str, Any]) -> str:
    score = dossier.get("capability_score") or {}
    release_state = dossier.get("release_state") or {}
    lines = [
        "# Phoenix Autonomy Acceptance Dossier",
        "",
        f"- Schema: `{dossier.get('schema')}`",
        f"- Version: `{dossier.get('version')}`",
        f"- Baseline: `{dossier.get('baseline_version') or '(none)'}`",
        f"- Readiness: `{dossier.get('readiness')}`",
        f"- Completion: `{dossier.get('completion_percent')}%`",
        f"- Capability score: `{score.get('passed', 0)}/{score.get('total', 0)}`",
        f"- Created: `{dossier.get('created_at')}`",
        "",
        "## Scope",
        "",
        str(dossier.get("scope") or "").strip() or "(none)",
        "",
        "## Capability Matrix",
        "",
    ]
    for item in dossier.get("capability_matrix") or []:
        status = "PASS" if item.get("ok") else "MISSING"
        missing = ", ".join(item.get("missing_tokens") or [])
        suffix = f" missing: {missing}" if missing else ""
        lines.append(f"- {status}: {item.get('name')} (`{item.get('path')}`){suffix}")
    lines.extend(
        [
            "",
            "## Release State",
            "",
            f"- Target tag exists: `{release_state.get('target_tag_exists')}`",
            f"- Target tag points at HEAD: `{release_state.get('target_tag_points_at_head')}`",
            f"- Baseline tag exists: `{release_state.get('baseline_tag_exists')}`",
        ]
    )
    for label, key in (
        ("Target drafts", "target_drafts"),
        ("Target official", "target_official"),
        ("Baseline official", "baseline_official"),
    ):
        paths = release_state.get(key) or {}
        if paths:
            lines.extend(["", f"### {label}", ""])
            for item in paths.values():
                state = "OK" if item.get("exists") else "MISSING"
                lines.append(f"- {state}: `{item.get('path')}`")
    blockers = dossier.get("blockers") or []
    if blockers:
        lines.extend(["", "## Blockers", ""])
        lines.extend(f"- {item}" for item in blockers)
    warnings = dossier.get("warnings") or []
    if warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in warnings)
    lines.extend(["", "## Next Action", "", str(dossier.get("next_action") or "").strip()])
    return "\n".join(lines).rstrip() + "\n"
