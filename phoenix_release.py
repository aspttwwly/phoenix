from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List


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

    def run_git(self, args: List[str], check: bool = False) -> subprocess.CompletedProcess[str]:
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

    def status_items(self) -> List[GitStatusItem]:
        status = self.run_git(
            ["-c", "core.quotePath=false", "status", "--porcelain=v1", "--untracked-files=all"],
            check=True,
        ).stdout.splitlines()
        items: List[GitStatusItem] = []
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

    def draft_paths(self, version: str) -> Dict[str, str]:
        return {
            "release": f"docs/releases/{version}-draft.md",
            "verification": f"docs/verification/{version}-draft.md",
            "committee_review": f"docs/committee_reviews/{version}-draft.md",
        }

    def official_paths(self, version: str) -> Dict[str, str]:
        return {
            "release": f"docs/releases/{version}.md",
            "verification": f"docs/verification/{version}.md",
            "committee_review": f"docs/committee_reviews/{version}-final.md",
        }

    def evaluate(self, version: str) -> Dict[str, Any]:
        blockers: List[str] = []
        warnings: List[str] = []
        status_items = self.status_items()
        relevant_dirty = sorted({item.path for item in status_items if is_release_relevant_dirty_path(item.path)})
        local_only_dirty = sorted({item.path for item in status_items if is_local_only_path(item.path)})
        runtime_dirty = sorted({item.path for item in status_items if is_runtime_path(item.path)})
        other_dirty = sorted(
            {
                item.path
                for item in status_items
                if item.path not in relevant_dirty and item.path not in local_only_dirty and item.path not in runtime_dirty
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
            "draft_paths": {name: {"path": path, "exists": (self.root / path).exists()} for name, path in draft_paths.items()},
            "official_paths": {name: {"path": path, "exists": (self.root / path).exists()} for name, path in self.official_paths(version).items()},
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

    def assert_ready(self, version: str) -> Dict[str, Any]:
        result = self.evaluate(version)
        if result["ok"]:
            return result
        formatted = "\n".join(f"- {item}" for item in result["blockers"])
        dirty = "\n".join(f"- {path}" for path in result["dirty"]["release_relevant"])
        detail = f"\nRelevant dirty paths:\n{dirty}" if dirty else ""
        raise RuntimeError(f"Release preflight failed for {version}.\n{formatted}{detail}")


def format_release_preflight(result: Dict[str, Any]) -> str:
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
