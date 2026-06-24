from __future__ import annotations

import difflib
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PATCH_TASK_QUEUE_SCHEMA = "phoenix_patch_task_queue_v1"


class PatchTaskQueueError(ValueError):
    """Raised when a staged patch task queue cannot be materialized."""


@dataclass
class PatchTaskQueueStage:
    stage_id: str
    description: str
    payload: dict[str, Any]

    @classmethod
    def from_dict(cls, payload: dict[str, Any], index: int) -> PatchTaskQueueStage:
        nested = payload.get("payload") or payload.get("patch") or payload.get("task")
        if nested is None and payload.get("schema"):
            nested = payload
        if not isinstance(nested, dict):
            raise PatchTaskQueueError(f"Patch task queue stage {index + 1} is missing a structured `payload`.")
        schema = str(nested.get("schema") or "")
        if not schema:
            raise PatchTaskQueueError(f"Patch task queue stage {index + 1} payload is missing `schema`.")
        if schema == PATCH_TASK_QUEUE_SCHEMA:
            raise PatchTaskQueueError("Patch task queue stages cannot contain nested task queues.")
        return cls(
            stage_id=str(payload.get("stage_id") or payload.get("id") or f"stage-{index + 1}").strip(),
            description=str(payload.get("description") or payload.get("summary") or "").strip(),
            payload=dict(nested),
        )


@dataclass
class PatchTaskQueueResult:
    diff: str
    touched_files: list[str]
    edits: list[PatchTaskQueueStage]
    package: dict[str, Any]
    verification: list[dict[str, Any]]
    stage_results: list[dict[str, Any]]


class PatchTaskQueueMaterializer:
    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()

    def materialize(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> PatchTaskQueueResult:
        stages, package = self.parse(payload)
        allowed = self.normalize_allowed_paths(allowed_paths)
        touched = self._payload_files(package)
        if allowed:
            outside = sorted(path for path in touched if path not in set(allowed))
            if outside:
                raise PatchTaskQueueError(
                    "Patch task queue touches files outside selected editable set: " + ", ".join(outside)
                )
        if not touched:
            raise PatchTaskQueueError("Patch task queue did not declare any editable files in stage payloads.")

        originals: dict[str, str] = {}
        with tempfile.TemporaryDirectory(prefix="phoenix_patch_queue_") as temp_name:
            temp_root = Path(temp_name).resolve()
            self._prepare_temp_workspace(temp_root, touched, originals)
            stage_results = self._materialize_stages(temp_root, stages, allowed)
            edited = self._read_final_files(temp_root, touched)

        diff = self.generate_diff(originals, edited)
        if not diff.strip():
            raise PatchTaskQueueError("Patch task queue materialization made no file changes.")
        verification = [
            {
                "ok": True,
                "stage_id": item["stage_id"],
                "schema": item["schema"],
                "touched_files": item["touched_files"],
                "message": "Stage materialized and applied in temporary workspace.",
            }
            for item in stage_results
        ]
        return PatchTaskQueueResult(
            diff=diff,
            touched_files=sorted(edited),
            edits=stages,
            package=package,
            verification=verification,
            stage_results=stage_results,
        )

    def parse(self, payload: dict[str, Any]) -> tuple[list[PatchTaskQueueStage], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise PatchTaskQueueError("Patch task queue payload must be a JSON object.")
        if str(payload.get("schema") or "") != PATCH_TASK_QUEUE_SCHEMA:
            raise PatchTaskQueueError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_stages = payload.get("stages") or payload.get("tasks")
        if not isinstance(raw_stages, list) or not raw_stages:
            raise PatchTaskQueueError("Patch task queue payload must include a non-empty `stages` list.")
        stages = [
            PatchTaskQueueStage.from_dict(dict(item), index)
            for index, item in enumerate(raw_stages)
            if isinstance(item, dict)
        ]
        if not stages:
            raise PatchTaskQueueError("Patch task queue payload did not include any valid stages.")
        return stages, payload

    def normalize_allowed_paths(self, allowed_paths: Iterable[str | Path] | None) -> list[str]:
        if not allowed_paths:
            return []
        clean: list[str] = []
        for path in allowed_paths:
            rel = self.relative_path(path)
            if rel not in clean:
                clean.append(rel)
        return clean

    def relative_path(self, path: str | Path) -> str:
        item = Path(path).expanduser()
        if not item.is_absolute():
            item = self.workspace_root / item
        item = item.resolve()
        try:
            rel = item.relative_to(self.workspace_root)
        except ValueError as exc:
            raise PatchTaskQueueError(f"Target is outside allowed root: {item}") from exc
        return rel.as_posix()

    def _payload_files(self, payload: dict[str, Any]) -> list[str]:
        files: list[str] = []

        def visit(item: Any) -> None:
            if isinstance(item, dict):
                file_value = item.get("file")
                if isinstance(file_value, str) and file_value.strip():
                    rel = self.relative_path(file_value)
                    if rel not in files:
                        files.append(rel)
                for value in item.values():
                    visit(value)
            elif isinstance(item, list):
                for value in item:
                    visit(value)

        visit(payload.get("stages") or payload.get("tasks") or [])
        return files

    def _prepare_temp_workspace(self, temp_root: Path, touched: list[str], originals: dict[str, str]) -> None:
        subprocess.run(["git", "init"], cwd=temp_root, check=True, capture_output=True, text=True)
        for rel in touched:
            source = (self.workspace_root / rel).resolve()
            if source.exists():
                text = self._read_utf8(source)
                originals[rel] = text
                target = temp_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="")
            else:
                originals[rel] = ""

    def _materialize_stages(
        self,
        temp_root: Path,
        stages: list[PatchTaskQueueStage],
        allowed: list[str],
    ) -> list[dict[str, Any]]:
        from model_committee_patch_engine import PatchEngineRouter

        router = PatchEngineRouter(temp_root)
        stage_results: list[dict[str, Any]] = []
        for index, stage in enumerate(stages):
            result = router.materialize_payload(stage.payload, allowed_paths=allowed or None)
            if not result.ok:
                raise PatchTaskQueueError(f"Patch task queue stage failed: {stage.stage_id}: {result.message}")
            self._apply_stage_diff(temp_root, result.diff, stage.stage_id)
            stage_results.append(
                {
                    "stage_index": index,
                    "stage_id": stage.stage_id,
                    "description": stage.description,
                    "schema": str(stage.payload.get("schema") or ""),
                    "strategy": result.strategy,
                    "touched_files": list(result.touched_files or []),
                    "diff_chars": len(result.diff or ""),
                    "verification": list(result.verification or []),
                }
            )
        return stage_results

    def _apply_stage_diff(self, temp_root: Path, diff: str, stage_id: str) -> None:
        patch_path = temp_root / f".phoenix_{stage_id}.diff"
        patch_path.write_text(diff, encoding="utf-8", newline="")
        try:
            check = subprocess.run(
                ["git", "apply", "--check", str(patch_path)], cwd=temp_root, text=True, capture_output=True
            )
            if check.returncode != 0:
                raise PatchTaskQueueError(
                    f"Patch task queue stage failed git apply --check: {stage_id}: {check.stderr or check.stdout}"
                )
            apply = subprocess.run(["git", "apply", str(patch_path)], cwd=temp_root, text=True, capture_output=True)
            if apply.returncode != 0:
                raise PatchTaskQueueError(
                    f"Patch task queue stage failed git apply: {stage_id}: {apply.stderr or apply.stdout}"
                )
        finally:
            patch_path.unlink(missing_ok=True)

    def _read_final_files(self, temp_root: Path, touched: list[str]) -> dict[str, str]:
        edited: dict[str, str] = {}
        for rel in touched:
            target = temp_root / rel
            if target.exists():
                edited[rel] = self._read_utf8(target)
            else:
                edited[rel] = ""
        return edited

    def generate_diff(self, originals: dict[str, str], edited: dict[str, str]) -> str:
        chunks: list[str] = []
        for rel in sorted(edited):
            before = originals.get(rel, "")
            after = edited[rel]
            if before == after:
                continue
            fromfile = f"a/{rel}" if before else "/dev/null"
            tofile = f"b/{rel}" if after else "/dev/null"
            diff_lines = list(
                difflib.unified_diff(
                    self._diff_lines(before), self._diff_lines(after), fromfile=fromfile, tofile=tofile
                )
            )
            if diff_lines:
                chunks.append(f"diff --git a/{rel} b/{rel}\n")
                if not before and after:
                    chunks.append("new file mode 100644\n")
                if before and not after:
                    chunks.append("deleted file mode 100644\n")
                chunks.extend(diff_lines)
                if chunks and not chunks[-1].endswith("\n"):
                    chunks[-1] += "\n"
        return "".join(chunks)

    def _read_utf8(self, path: Path) -> str:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PatchTaskQueueError(f"Patch task queue target is not UTF-8 text: {path}") from exc

    def _diff_lines(self, text: str) -> list[str]:
        return [line + "\n" for line in text.splitlines()]
