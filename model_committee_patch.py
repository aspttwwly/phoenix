from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def native_io_path(path: str | Path) -> Path:
    """Keep recorded paths portable while allowing Windows backup file I/O."""
    target = Path(path)
    if os.name != "nt":
        return target
    value = str(target.absolute())
    if value.startswith("\\\\?\\"):
        return target
    return Path("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value)


@dataclass
class PatchApplyResult:
    ok: bool
    message: str
    backup_dir: str = ""
    touched_files: list[str] | None = None
    analysis: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "backup_dir": self.backup_dir,
            "touched_files": list(self.touched_files or []),
            "analysis": self.analysis or {},
        }


class ControlledPatchWorkflow:
    blocked_top_level_paths = {
        ".git",
        ".model_committee_backups",
        "__pycache__",
        "captures",
        "chat_sessions",
        "patch_sessions",
        "runs",
    }
    blocked_file_names = {
        ".env",
        "autopilot_config.json",
        "committee_config.json",
        "committee_config.local.json",
        "deepseek_api_key.txt",
    }
    risk_patterns = [
        (re.compile(r"\beval\s*\("), "Uses eval()."),
        (re.compile(r"\bexec\s*\("), "Uses exec()."),
        (re.compile(r"\bos\.system\s*\("), "Uses os.system()."),
        (re.compile(r"\bshell\s*=\s*True\b"), "Uses shell=True."),
        (re.compile(r"\bshutil\.rmtree\s*\("), "Deletes directory trees."),
        (re.compile(r"\bRemove-Item\b.*\b-Recurse\b", re.IGNORECASE), "Runs recursive PowerShell deletion."),
        (re.compile(r"\brm\s+-rf\b"), "Runs recursive shell deletion."),
        (re.compile(r"\b(api[_-]?key|password|secret|token)\b", re.IGNORECASE), "Mentions secret-bearing fields."),
    ]

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        command_runner=None,
        temp_root: str | Path | None = None,
        compact_backups: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.backup_root = self.workspace_root / ".model_committee_backups"
        self.session_root = self.workspace_root / "patch_sessions"
        self._run = command_runner or subprocess.run
        # Server-owned workspace policy; existing callers keep historical names.
        self.compact_backups = compact_backups
        self.temp_root = Path(temp_root).resolve() if temp_root is not None else None
        if self.temp_root is not None:
            self.temp_root.mkdir(parents=True, exist_ok=True)

    def relative_path(self, path: str | Path) -> str:
        item = Path(path).expanduser()
        if not item.is_absolute():
            item = self.workspace_root / item
        item = item.resolve()
        try:
            rel = item.relative_to(self.workspace_root)
        except ValueError as exc:
            raise ValueError(f"Target is outside allowed root: {item}") from exc
        return rel.as_posix()

    def relative_paths(self, paths: Iterable[str | Path]) -> list[str]:
        clean: list[str] = []
        for path in paths:
            rel = self.relative_path(path)
            if rel not in clean:
                clean.append(rel)
        return clean

    def extract_patch_paths(self, patch_text: str) -> list[str]:
        paths: list[str] = []
        for raw in patch_text.splitlines():
            line = raw.strip()
            if line.startswith("diff --git "):
                parts = line.split()
                if len(parts) >= 4:
                    paths.extend([parts[2], parts[3]])
            elif line.startswith("--- ") or line.startswith("+++ "):
                value = line[4:].strip().split("\t", 1)[0]
                paths.append(value)
        clean: list[str] = []
        for value in paths:
            if not value or value == "/dev/null":
                continue
            if value.startswith("a/") or value.startswith("b/"):
                value = value[2:]
            value = value.replace("\\", "/").strip("/")
            if value and value not in clean:
                clean.append(value)
        return clean

    def normalize_allowed_paths(self, allowed_paths: Iterable[str | Path] | None) -> list[str]:
        if not allowed_paths:
            return []
        return self.relative_paths(allowed_paths)

    def validate_patch_paths(
        self,
        patch_text: str,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> tuple[bool, list[str], str]:
        paths = self.extract_patch_paths(patch_text)
        if not paths:
            return False, [], "No file paths found in patch."
        allowed = set(self.normalize_allowed_paths(allowed_paths))
        for rel in paths:
            if Path(rel).is_absolute() or re.match(r"^[A-Za-z]:", rel):
                return False, paths, f"Patch must use paths relative to allowed root, not absolute path: {rel}"
            parts = Path(rel).parts
            if parts and parts[0] in self.blocked_top_level_paths:
                return False, paths, f"Patch cannot modify managed/system directory: {parts[0]}"
            if Path(rel).name.lower() in self.blocked_file_names:
                return False, paths, f"Patch cannot modify private or configuration file: {rel}"
            if allowed and rel not in allowed:
                return False, paths, f"Patch touches file outside selected editable set: {rel}"
            target = (self.workspace_root / rel).resolve()
            try:
                target.relative_to(self.workspace_root)
            except ValueError:
                return False, paths, f"Patch path escapes allowed root: {rel}"
        return True, paths, "Patch paths are inside allowed root."

    def analyze_patch(
        self,
        patch_text: str,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> dict[str, Any]:
        allowed = set(self.normalize_allowed_paths(allowed_paths)) if allowed_paths else set()
        files: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        current_path = ""
        old_path = ""
        new_path = ""

        def normalize(value: str) -> str:
            value = value.strip().split("\t", 1)[0]
            if not value or value == "/dev/null":
                return ""
            if value.startswith("a/") or value.startswith("b/"):
                value = value[2:]
            return value.replace("\\", "/").strip("/")

        def file_entry(path: str) -> dict[str, Any]:
            return files.setdefault(
                path,
                {
                    "path": path,
                    "status": "modified",
                    "hunks": 0,
                    "additions": 0,
                    "deletions": 0,
                    "allowed": (path in allowed) if allowed else True,
                    "warnings": [],
                },
            )

        for raw in patch_text.splitlines():
            line = raw.rstrip("\n")
            if line.startswith("diff --git "):
                parts = line.split()
                old_path = normalize(parts[2]) if len(parts) > 2 else ""
                new_path = normalize(parts[3]) if len(parts) > 3 else ""
                current_path = new_path or old_path
                if current_path:
                    file_entry(current_path)
                continue
            if line.startswith("--- "):
                old_path = normalize(line[4:])
                if old_path:
                    current_path = old_path
                    file_entry(current_path)
                continue
            if line.startswith("+++ "):
                new_path = normalize(line[4:])
                current_path = new_path or old_path
                if current_path:
                    entry = file_entry(current_path)
                    if old_path and not new_path:
                        entry["status"] = "deleted"
                    elif new_path and not old_path:
                        entry["status"] = "added"
                    elif old_path and new_path and old_path != new_path:
                        entry["status"] = "renamed_or_copied"
                continue
            if line.startswith("new file mode ") and current_path:
                file_entry(current_path)["status"] = "added"
                continue
            if line.startswith("deleted file mode ") and current_path:
                file_entry(current_path)["status"] = "deleted"
                continue
            if line.startswith("@@") and current_path:
                file_entry(current_path)["hunks"] += 1
                continue
            if not current_path:
                continue
            if line.startswith("+") and not line.startswith("+++"):
                entry = file_entry(current_path)
                entry["additions"] += 1
                added_text = line[1:]
                for pattern, warning in self.risk_patterns:
                    if pattern.search(added_text):
                        if warning not in entry["warnings"]:
                            entry["warnings"].append(warning)
                        warning_line = f"{current_path}: {warning}"
                        if warning_line not in warnings:
                            warnings.append(warning_line)
            elif line.startswith("-") and not line.startswith("---"):
                file_entry(current_path)["deletions"] += 1

        touched = list(files.keys()) or self.extract_patch_paths(patch_text)
        for rel in touched:
            entry = file_entry(rel)
            if Path(rel).name.lower() in self.blocked_file_names:
                warning = "Private/configuration file is blocked."
                if warning not in entry["warnings"]:
                    entry["warnings"].append(warning)
                warnings.append(f"{rel}: {warning}")
            parts = Path(rel).parts
            if parts and parts[0] in self.blocked_top_level_paths:
                warning = f"Managed/system directory is blocked: {parts[0]}."
                if warning not in entry["warnings"]:
                    entry["warnings"].append(warning)
                warnings.append(f"{rel}: {warning}")
            if allowed and rel not in allowed:
                warning = "Outside selected editable set."
                if warning not in entry["warnings"]:
                    entry["warnings"].append(warning)
                warnings.append(f"{rel}: {warning}")

        ordered_files = [files[path] for path in sorted(files)]
        return {
            "file_count": len(ordered_files),
            "total_additions": sum(int(item["additions"]) for item in ordered_files),
            "total_deletions": sum(int(item["deletions"]) for item in ordered_files),
            "files": ordered_files,
            "warnings": sorted(set(warnings)),
        }

    def check_patch(
        self,
        patch_text: str,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> PatchApplyResult:
        analysis = self.analyze_patch(patch_text, allowed_paths=allowed_paths)
        ok, paths, message = self.validate_patch_paths(patch_text, allowed_paths=allowed_paths)
        if not ok:
            return PatchApplyResult(False, message, touched_files=paths, analysis=analysis)
        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".diff",
            delete=False,
            encoding="utf-8",
            dir=self.temp_root,
            newline="\n" if self.temp_root is not None else None,
        ) as handle:
            handle.write(patch_text)
            patch_path = handle.name
        try:
            check = self._run(
                ["git", "apply", "--check", patch_path],
                cwd=str(self.workspace_root),
                text=True,
                capture_output=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return PatchApplyResult(False, f"Patch check could not run: {exc}", touched_files=paths, analysis=analysis)
        finally:
            Path(patch_path).unlink(missing_ok=True)
        if check.returncode != 0:
            return PatchApplyResult(
                False, f"Patch check failed:\n{check.stderr or check.stdout}", touched_files=paths, analysis=analysis
            )
        return PatchApplyResult(True, "Patch check passed.", touched_files=paths, analysis=analysis)

    def _patch_risk(self, check_result: PatchApplyResult) -> tuple[str, list[str]]:
        analysis = check_result.analysis or {}
        warnings = [str(item) for item in analysis.get("warnings") or []]
        files = list(analysis.get("files") or [])
        reasons: list[str] = []
        if not check_result.ok:
            reasons.append(check_result.message)
        for warning in warnings:
            if warning not in reasons:
                reasons.append(warning)
        for item in files:
            path = str(item.get("path") or "")
            if not item.get("allowed", True):
                reasons.append(f"{path}: outside selected editable set.")
            if item.get("status") == "deleted":
                reasons.append(f"{path}: file deletion requires extra review.")

        file_count = int(analysis.get("file_count") or 0)
        total_changes = int(analysis.get("total_additions") or 0) + int(analysis.get("total_deletions") or 0)
        if file_count >= 8:
            reasons.append(f"Large patch scope: {file_count} files.")
        if total_changes >= 400:
            reasons.append(f"Large patch volume: {total_changes} changed lines.")

        high_markers = (
            "blocked",
            "private",
            "configuration",
            "managed/system",
            "outside selected",
            "directory trees",
            "recursive",
            "secret",
        )
        joined = "\n".join(reasons).lower()
        if not check_result.ok or any(marker in joined for marker in high_markers):
            level = "high"
        elif warnings or file_count >= 4 or total_changes >= 120:
            level = "medium"
        else:
            level = "low"
        return level, sorted(set(reason for reason in reasons if reason))

    def _verification_plan(self, touched_files: Iterable[str], verification_command: str = "") -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        command = verification_command.strip()
        if command:
            steps.append(
                {
                    "name": "custom_verification",
                    "command": command,
                    "reason": "User-provided verification command.",
                }
            )
        py_files = [str(rel) for rel in touched_files if str(rel).lower().endswith(".py")]
        if py_files:
            steps.append(
                {
                    "name": "python_compile",
                    "command": "python -m py_compile " + " ".join(shlex.quote(path) for path in py_files),
                    "files": py_files,
                    "reason": "Compile touched Python files before accepting the patch.",
                }
            )
        else:
            steps.append(
                {
                    "name": "manual_or_project_verification",
                    "command": "",
                    "reason": "No touched Python files were detected; use project-specific tests or manual review.",
                }
            )
        return steps

    def build_patch_manifest(
        self,
        patch_text: str,
        requirement: str = "",
        allowed_paths: Iterable[str | Path] | None = None,
        approved: bool = False,
        verification_command: str = "",
    ) -> dict[str, Any]:
        check_result = self.check_patch(patch_text, allowed_paths=allowed_paths)
        touched = list(check_result.touched_files or [])
        risk_level, risk_reasons = self._patch_risk(check_result)
        approval_state = "approved" if approved else "awaiting_user_approval"
        return {
            "schema": "phoenix_patch_manifest_v1",
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "allowed_root": str(self.workspace_root),
            "requirement": requirement,
            "approved": bool(approved),
            "approval_state": approval_state,
            "approval_required": True,
            "can_apply": bool(check_result.ok and approved),
            "check": check_result.to_dict(),
            "touched_files": touched,
            "risk_level": risk_level,
            "risk_reasons": risk_reasons,
            "verification_command": verification_command.strip(),
            "verification_plan": self._verification_plan(touched, verification_command),
        }

    def format_patch_manifest_markdown(self, manifest: dict[str, Any]) -> str:
        lines = [
            "# Phoenix Patch Manifest",
            "",
            f"- Schema: `{manifest.get('schema')}`",
            f"- Created: `{manifest.get('created_at')}`",
            f"- Allowed root: `{manifest.get('allowed_root')}`",
            f"- Approved: `{manifest.get('approved')}`",
            f"- Can apply: `{manifest.get('can_apply')}`",
            f"- Risk level: `{manifest.get('risk_level')}`",
            "",
            "## Requirement",
            "",
            str(manifest.get("requirement") or "(none)"),
            "",
            "## Touched Files",
            "",
        ]
        touched = list(manifest.get("touched_files") or [])
        lines.extend([f"- `{path}`" for path in touched] or ["- none"])
        lines.extend(["", "## Risk Reasons", ""])
        reasons = list(manifest.get("risk_reasons") or [])
        lines.extend([f"- {reason}" for reason in reasons] or ["- none"])
        lines.extend(["", "## Verification Plan", ""])
        for step in manifest.get("verification_plan") or []:
            command = step.get("command") or "(manual)"
            lines.append(f"- `{step.get('name')}`: {command}")
            reason = step.get("reason")
            if reason:
                lines.append(f"  Reason: {reason}")
        lines.extend(["", "## Check Result", "", "```json"])
        lines.append(json.dumps(manifest.get("check") or {}, ensure_ascii=False, indent=2))
        lines.append("```")
        return "\n".join(lines).rstrip() + "\n"

    def write_patch_manifest(self, session_id: str, manifest: dict[str, Any]) -> dict[str, str]:
        if not session_id:
            raise ValueError("Patch session ID is required.")
        session_dir = (self.session_root / session_id).resolve()
        try:
            session_dir.relative_to(self.session_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch session path is outside managed session root.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        json_path = session_dir / "patch_manifest.json"
        md_path = session_dir / "patch_manifest.md"
        json_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_patch_manifest_markdown(manifest), encoding="utf-8")
        payload = {
            "manifest_path": str(json_path),
            "summary_path": str(md_path),
            "risk_level": manifest.get("risk_level"),
        }
        self.record_event(session_id, "patch_manifest_written", payload)
        return payload

    def build_patch_pipeline_plan(
        self,
        manifest: dict[str, Any],
        *,
        review_status: str = "not_requested",
        work_order: dict[str, Any] | None = None,
        apply_result: dict[str, Any] | None = None,
        verify_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        check = manifest.get("check") or {}
        check_ok = bool(check.get("ok"))
        approved = bool(manifest.get("approved"))
        can_apply = bool(manifest.get("can_apply"))
        apply_ok = bool((apply_result or {}).get("ok"))
        verify_ok = bool((verify_result or {}).get("ok"))
        stages = [
            {
                "name": "check_diff",
                "status": "done" if check_ok else "blocked",
                "summary": check.get("message") or "",
            },
            {
                "name": "patch_manifest",
                "status": "done",
                "summary": f"Risk={manifest.get('risk_level')}; can_apply={manifest.get('can_apply')}",
            },
            {
                "name": "review",
                "status": review_status if check_ok else "blocked",
                "summary": "Committee review requested or completed for the current diff.",
            },
            {
                "name": "approval",
                "status": "done" if approved else "waiting",
                "summary": "Explicit approval is required before Patch Lab can write files.",
            },
            {
                "name": "apply_patch",
                "status": "done"
                if apply_ok
                else ("ready" if can_apply else ("blocked" if not check_ok else "waiting")),
                "summary": (apply_result or {}).get("message") or "Apply is available only after check and approval.",
            },
            {
                "name": "verify",
                "status": "done"
                if verify_ok
                else ("blocked" if verify_result and not verify_ok else ("ready" if apply_ok else "waiting")),
                "summary": (verify_result or {}).get("command") or "Run verification after apply.",
            },
            {
                "name": "rollback",
                "status": "available" if apply_ok else "waiting",
                "summary": "Rollback is available after apply creates a backup.",
            },
        ]
        if not check_ok:
            next_action = "Fix the diff until Check Diff passes; do not review or apply this patch."
        elif review_status not in {"completed", "approved", "accepted"}:
            next_action = "Complete committee review, then decide whether to approve the patch."
        elif not approved:
            next_action = "Read the review and manifest, then explicitly approve or revise the patch."
        elif not apply_result:
            next_action = "Apply the approved patch, then run verification."
        elif not apply_ok:
            next_action = "Inspect apply failure; revise the diff or keep the patch blocked."
        elif not verify_result:
            next_action = "Run verification for touched files."
        elif verify_ok:
            next_action = "Patch pipeline completed; preserve evidence before release."
        else:
            next_action = "Verification failed; fix forward or rollback from the recorded backup."
        return {
            "schema": "phoenix_patch_pipeline_v1",
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "allowed_root": str(self.workspace_root),
            "work_order": work_order or {},
            "manifest": {
                "risk_level": manifest.get("risk_level"),
                "can_apply": manifest.get("can_apply"),
                "approved": manifest.get("approved"),
                "touched_files": list(manifest.get("touched_files") or []),
                "manifest_files": manifest.get("manifest_files") or {},
            },
            "review_status": review_status,
            "apply_result": apply_result or {},
            "verify_result": verify_result or {},
            "stages": stages,
            "next_action": next_action,
        }

    def format_patch_pipeline_markdown(self, pipeline: dict[str, Any]) -> str:
        lines = [
            "# Phoenix Patch Pipeline",
            "",
            f"- Schema: `{pipeline.get('schema')}`",
            f"- Created: `{pipeline.get('created_at')}`",
            f"- Allowed root: `{pipeline.get('allowed_root')}`",
            f"- Review status: `{pipeline.get('review_status')}`",
            f"- Next action: {pipeline.get('next_action')}",
            "",
            "## Work Order",
            "",
        ]
        work_order = pipeline.get("work_order") or {}
        if work_order:
            lines.extend(
                [
                    f"- ID: `{work_order.get('work_order_id', '')}`",
                    f"- Target: `{work_order.get('target_version', '')}`",
                    f"- Stage: `{work_order.get('active_stage', '')}`",
                ]
            )
        else:
            lines.append("- none")
        lines.extend(["", "## Stages", ""])
        for stage in pipeline.get("stages") or []:
            lines.append(f"- `{stage.get('name')}`: `{stage.get('status')}` - {stage.get('summary')}")
        lines.extend(["", "## Manifest Summary", "", "```json"])
        lines.append(json.dumps(pipeline.get("manifest") or {}, ensure_ascii=False, indent=2))
        lines.append("```")
        if pipeline.get("apply_result"):
            lines.extend(["", "## Apply Result", "", "```json"])
            lines.append(json.dumps(pipeline.get("apply_result") or {}, ensure_ascii=False, indent=2))
            lines.append("```")
        if pipeline.get("verify_result"):
            lines.extend(["", "## Verify Result", "", "```json"])
            lines.append(json.dumps(pipeline.get("verify_result") or {}, ensure_ascii=False, indent=2))
            lines.append("```")
        return "\n".join(lines).rstrip() + "\n"

    def write_patch_pipeline_plan(self, session_id: str, pipeline: dict[str, Any]) -> dict[str, str]:
        if not session_id:
            raise ValueError("Patch session ID is required.")
        session_dir = (self.session_root / session_id).resolve()
        try:
            session_dir.relative_to(self.session_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch session path is outside managed session root.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        json_path = session_dir / "patch_pipeline.json"
        md_path = session_dir / "patch_pipeline.md"
        json_path.write_text(json.dumps(pipeline, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_patch_pipeline_markdown(pipeline), encoding="utf-8")
        payload = {
            "pipeline_path": str(json_path),
            "summary_path": str(md_path),
            "next_action": pipeline.get("next_action"),
        }
        self.record_event(session_id, "patch_pipeline_written", payload)
        return payload

    def build_verification_failure_sample(
        self,
        verify_result: dict[str, Any],
        *,
        touched_files: Iterable[str | Path] | None = None,
        requirement: str = "",
        work_order: dict[str, Any] | None = None,
        manifest: dict[str, Any] | None = None,
        pipeline: dict[str, Any] | None = None,
        apply_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "schema": "phoenix_verification_failure_v1",
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "allowed_root": str(self.workspace_root),
            "requirement": requirement,
            "work_order": work_order or {},
            "touched_files": self.normalize_allowed_paths(touched_files or []),
            "verify_result": verify_result,
            "manifest": {
                "risk_level": (manifest or {}).get("risk_level"),
                "can_apply": (manifest or {}).get("can_apply"),
                "approved": (manifest or {}).get("approved"),
                "touched_files": list((manifest or {}).get("touched_files") or []),
                "manifest_files": (manifest or {}).get("manifest_files") or {},
            },
            "pipeline": {
                "next_action": (pipeline or {}).get("next_action"),
                "pipeline_files": (pipeline or {}).get("pipeline_files") or {},
                "stages": list((pipeline or {}).get("stages") or []),
            },
            "apply_result": apply_result or {},
            "repair_instruction": (
                "Generate a minimal follow-up diff that fixes the verification failure. "
                "Do not apply changes automatically. Preserve the original work order scope and behavior."
            ),
        }

    def format_verification_failure_markdown(self, sample: dict[str, Any]) -> str:
        lines = [
            "# Phoenix Verification Failure Sample",
            "",
            f"- Schema: `{sample.get('schema')}`",
            f"- Created: `{sample.get('created_at')}`",
            f"- Allowed root: `{sample.get('allowed_root')}`",
            "",
            "## Work Order",
            "",
        ]
        work_order = sample.get("work_order") or {}
        if work_order:
            lines.extend(
                [
                    f"- ID: `{work_order.get('work_order_id', '')}`",
                    f"- Target: `{work_order.get('target_version', '')}`",
                    f"- Stage: `{work_order.get('active_stage', '')}`",
                ]
            )
        else:
            lines.append("- none")
        lines.extend(["", "## Touched Files", ""])
        lines.extend([f"- `{path}`" for path in sample.get("touched_files") or []] or ["- none"])
        lines.extend(["", "## Verification Result", "", "```json"])
        lines.append(json.dumps(sample.get("verify_result") or {}, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.extend(["", "## Repair Instruction", "", str(sample.get("repair_instruction") or "")])
        return "\n".join(lines).rstrip() + "\n"

    def write_verification_failure_sample(self, session_id: str, sample: dict[str, Any]) -> dict[str, str]:
        if not session_id:
            raise ValueError("Patch session ID is required.")
        session_dir = (self.session_root / session_id).resolve()
        try:
            session_dir.relative_to(self.session_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch session path is outside managed session root.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        json_path = session_dir / "verification_failure.json"
        md_path = session_dir / "verification_failure.md"
        sample["failure_files"] = {"failure_path": str(json_path), "summary_path": str(md_path)}
        json_path.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_verification_failure_markdown(sample), encoding="utf-8")
        payload = {"failure_path": str(json_path), "summary_path": str(md_path)}
        self.record_event(session_id, "verification_failure_sample_written", payload)
        return payload

    def create_backup(self, relative_paths: Iterable[str]) -> str:
        for _ in range(8):
            stamp = (
                "b_" + uuid.uuid4().hex[:16]
                if self.compact_backups
                else _dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex
            )
            backup_dir = self.backup_root / stamp
            try:
                native_io_path(backup_dir).mkdir(parents=True, exist_ok=False)
                break
            except FileExistsError:
                continue
        else:
            raise FileExistsError("Could not allocate a unique managed backup directory.")
        files_dir = backup_dir / "files"
        native_io_path(files_dir).mkdir(exist_ok=False)
        manifest: list[dict[str, Any]] = []
        for rel in relative_paths:
            source = (self.workspace_root / rel).resolve()
            destination = files_dir / rel
            native_io_path(destination.parent).mkdir(parents=True, exist_ok=True)
            existed = source.exists()
            if existed and source.is_file():
                shutil.copy2(native_io_path(source), native_io_path(destination))
            manifest.append(
                {
                    "relative_path": rel,
                    "existed": existed,
                    "backup_path": str(destination) if existed else "",
                }
            )
        native_io_path(backup_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(backup_dir)

    def start_session(
        self,
        requirement: str,
        selected_paths: Iterable[str | Path] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        stamp = _dt.datetime.now().strftime("patch_%Y%m%d_%H%M%S")
        session_dir = self.session_root / stamp
        counter = 1
        while session_dir.exists():
            counter += 1
            session_dir = self.session_root / f"{stamp}_{counter}"
        session_dir.mkdir(parents=True, exist_ok=True)
        selected = self.normalize_allowed_paths(selected_paths)
        payload = {
            "session_id": session_dir.name,
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "allowed_root": str(self.workspace_root),
            "requirement": requirement,
            "selected_paths": selected,
            "metadata": metadata or {},
        }
        (session_dir / "session.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.record_event(session_dir.name, "session_started", payload)
        return session_dir.name

    def record_event(self, session_id: str, event: str, payload: dict[str, Any] | None = None) -> str:
        if not session_id:
            return ""
        session_dir = (self.session_root / session_id).resolve()
        try:
            session_dir.relative_to(self.session_root.resolve())
        except ValueError:
            raise ValueError("Patch session path is outside managed session root.")
        session_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": _dt.datetime.now().isoformat(timespec="seconds"),
            "event": event,
            "payload": payload or {},
        }
        events_path = session_dir / "events.jsonl"
        with events_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        summary_path = session_dir / "summary.md"
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(f"## {entry['time']} - {event}\n\n")
            if payload:
                handle.write("```json\n")
                handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
                handle.write("\n```\n\n")
        return str(session_dir)

    def apply_patch(
        self,
        patch_text: str,
        approved: bool,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> PatchApplyResult:
        if not approved:
            return PatchApplyResult(False, "Patch is not approved.")
        check_result = self.check_patch(patch_text, allowed_paths=allowed_paths)
        if not check_result.ok:
            return check_result
        paths = list(check_result.touched_files or [])
        backup_dir = self.create_backup(paths)
        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".diff",
            delete=False,
            encoding="utf-8",
            dir=self.temp_root,
            newline="\n" if self.temp_root is not None else None,
        ) as handle:
            handle.write(patch_text)
            patch_path = handle.name
        try:
            apply = self._run(
                ["git", "apply", patch_path],
                cwd=str(self.workspace_root),
                text=True,
                capture_output=True,
                timeout=60,
            )
            if apply.returncode != 0:
                return PatchApplyResult(
                    False,
                    f"Patch apply failed:\n{apply.stderr or apply.stdout}",
                    backup_dir,
                    paths,
                    check_result.analysis,
                )
            return PatchApplyResult(True, "Patch applied.", backup_dir, paths, check_result.analysis)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return PatchApplyResult(
                False, f"Patch apply could not run: {exc}", backup_dir, paths, check_result.analysis
            )
        finally:
            Path(patch_path).unlink(missing_ok=True)

    def verify(self, touched_files: Iterable[str], command: str = "") -> dict[str, Any]:
        if command.strip():
            args = shlex.split(command)
            if not args:
                return {"ok": True, "command": "", "stdout": "No verification command provided.", "stderr": ""}
            proc = subprocess.run(
                args,
                cwd=str(self.workspace_root),
                text=True,
                capture_output=True,
                timeout=300,
            )
            return {"ok": proc.returncode == 0, "command": command, "stdout": proc.stdout, "stderr": proc.stderr}
        py_files = [
            str((self.workspace_root / rel).resolve()) for rel in touched_files if str(rel).lower().endswith(".py")
        ]
        if not py_files:
            return {"ok": True, "command": "", "stdout": "No Python files to compile.", "stderr": ""}
        proc = subprocess.run(
            ["python", "-m", "py_compile", *py_files],
            cwd=str(self.workspace_root),
            text=True,
            capture_output=True,
            timeout=300,
        )
        return {
            "ok": proc.returncode == 0,
            "command": "python -m py_compile <touched .py files>",
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }

    def rollback(self, backup_dir: str | Path) -> PatchApplyResult:
        backup_path = Path(backup_dir).resolve()
        try:
            backup_path.relative_to(self.backup_root.resolve())
        except ValueError:
            return PatchApplyResult(False, "Backup path is outside the managed backup root.")
        manifest_path = backup_path / "manifest.json"
        if not manifest_path.exists():
            return PatchApplyResult(False, "Backup manifest not found.")
        manifest = json.loads(native_io_path(manifest_path).read_text(encoding="utf-8"))
        restored: list[str] = []
        for item in manifest:
            rel = str(item.get("relative_path") or "")
            if not rel:
                continue
            target = (self.workspace_root / rel).resolve()
            native_io_path(target.parent).mkdir(parents=True, exist_ok=True)
            if item.get("existed"):
                backup_file = Path(str(item.get("backup_path") or ""))
                if native_io_path(backup_file).exists():
                    shutil.copy2(native_io_path(backup_file), native_io_path(target))
                    restored.append(rel)
            elif target.exists():
                target.unlink()
                restored.append(rel)
        return PatchApplyResult(True, "Rollback restored backup state.", str(backup_path), restored)
