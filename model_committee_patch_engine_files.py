from __future__ import annotations

import ast
import difflib
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - only relevant in minimal Python environments.
    yaml = None


WHOLE_FILE_REPLACE_SCHEMA = "phoenix_whole_file_replace_v1"


class WholeFileReplaceError(ValueError):
    """Raised when a whole-file replacement payload cannot be materialized."""


def _coerce_content(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("content_lines"), list):
        return "\n".join(str(line) for line in payload.get("content_lines") or [])
    if "content" in payload:
        return "" if payload.get("content") is None else str(payload.get("content"))
    if "replacement" in payload:
        return "" if payload.get("replacement") is None else str(payload.get("replacement"))
    raise WholeFileReplaceError("Whole file replacement edit requires `content` or `content_lines`.")


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        clean = value.strip().lower()
        if clean in {"1", "true", "yes", "y", "on"}:
            return True
        if clean in {"0", "false", "no", "n", "off"}:
            return False
    return bool(value)


@dataclass
class WholeFileReplaceEdit:
    file: str
    content: str
    allow_create: bool = False
    expected_sha256: str = ""
    kind: str = "whole_file_replace"
    operation: str = "replace_file"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> WholeFileReplaceEdit:
        kind = str(payload.get("kind") or "whole_file_replace").strip() or "whole_file_replace"
        if kind not in {"whole_file_replace", "file_replace"}:
            raise WholeFileReplaceError(f"Unsupported whole file replacement kind: {kind}")
        edit = cls(
            file=str(payload.get("file") or "").strip(),
            content=_coerce_content(payload),
            allow_create=_coerce_bool(payload.get("allow_create"), False),
            expected_sha256=str(payload.get("expected_sha256") or payload.get("expected_hash") or "").strip().lower(),
            kind="whole_file_replace",
        )
        if not edit.file:
            raise WholeFileReplaceError("Whole file replacement edit is missing `file`.")
        if edit.expected_sha256 and len(edit.expected_sha256) != 64:
            raise WholeFileReplaceError(
                f"Whole file replacement expected_sha256 is not a SHA-256 hex digest: {edit.file}"
            )
        return edit


@dataclass
class WholeFileReplaceResult:
    diff: str
    touched_files: list[str]
    edits: list[WholeFileReplaceEdit]
    package: dict[str, Any]
    verification: list[dict[str, Any]]


class WholeFileReplaceMaterializer:
    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()

    def materialize(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> WholeFileReplaceResult:
        edits, package = self.parse(payload)
        allowed = set(self.normalize_allowed_paths(allowed_paths))
        originals: dict[str, str] = {}
        edited: dict[str, str] = {}
        touched: list[str] = []
        for edit in edits:
            rel = self.relative_path(edit.file)
            if allowed and rel not in allowed:
                raise WholeFileReplaceError(f"Whole file replacement touches file outside selected editable set: {rel}")
            target = (self.workspace_root / rel).resolve()
            existed = target.exists()
            if existed and not target.is_file():
                raise WholeFileReplaceError(f"Whole file replacement target is not a file: {rel}")
            if not existed and not edit.allow_create:
                raise WholeFileReplaceError(f"Whole file replacement target does not exist without allow_create: {rel}")
            if rel in edited:
                raise WholeFileReplaceError(f"Whole file replacement payload edits the same file more than once: {rel}")
            before = self._read_utf8(target) if existed else ""
            if edit.expected_sha256 and self._sha256(before) != edit.expected_sha256:
                raise WholeFileReplaceError(f"Whole file replacement expected_sha256 mismatch: {rel}")
            originals[rel] = before
            edited[rel] = edit.content
            touched.append(rel)

        verification = [self._validate_generated_text(rel, edited[rel]) for rel in touched]
        failed = [item for item in verification if not item.get("ok")]
        if failed:
            raise WholeFileReplaceError("Whole file replacement produced invalid generated text.")
        diff = self.generate_diff(originals, edited)
        if not diff.strip():
            raise WholeFileReplaceError("Whole file replacement materialization made no file changes.")
        return WholeFileReplaceResult(
            diff=diff,
            touched_files=touched,
            edits=edits,
            package=package,
            verification=verification,
        )

    def parse(self, payload: dict[str, Any]) -> tuple[list[WholeFileReplaceEdit], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise WholeFileReplaceError("Whole file replacement payload must be a JSON object.")
        if str(payload.get("schema") or "") != WHOLE_FILE_REPLACE_SCHEMA:
            raise WholeFileReplaceError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_edits = payload.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise WholeFileReplaceError("Whole file replacement payload must include a non-empty `edits` list.")
        edits = [WholeFileReplaceEdit.from_dict(dict(item)) for item in raw_edits if isinstance(item, dict)]
        if not edits:
            raise WholeFileReplaceError("Whole file replacement payload did not include any valid edits.")
        return edits, payload

    def relative_path(self, path: str | Path) -> str:
        item = Path(path).expanduser()
        if not item.is_absolute():
            item = self.workspace_root / item
        item = item.resolve()
        try:
            rel = item.relative_to(self.workspace_root)
        except ValueError as exc:
            raise WholeFileReplaceError(f"Target is outside allowed root: {item}") from exc
        return rel.as_posix()

    def normalize_allowed_paths(self, allowed_paths: Iterable[str | Path] | None) -> list[str]:
        if not allowed_paths:
            return []
        clean: list[str] = []
        for path in allowed_paths:
            rel = self.relative_path(path)
            if rel not in clean:
                clean.append(rel)
        return clean

    def generate_diff(self, originals: dict[str, str], edited: dict[str, str]) -> str:
        chunks: list[str] = []
        for rel in sorted(edited):
            before = originals.get(rel, "")
            after = edited[rel]
            if before == after:
                continue
            fromfile = f"a/{rel}" if before else "/dev/null"
            tofile = f"b/{rel}"
            diff_lines = list(
                difflib.unified_diff(
                    self._diff_lines(before), self._diff_lines(after), fromfile=fromfile, tofile=tofile
                )
            )
            if diff_lines:
                chunks.append(f"diff --git a/{rel} b/{rel}\n")
                if not before:
                    chunks.append("new file mode 100644\n")
                chunks.extend(diff_lines)
                if chunks and not chunks[-1].endswith("\n"):
                    chunks[-1] += "\n"
        return "".join(chunks)

    def _validate_generated_text(self, rel: str, source: str) -> dict[str, Any]:
        suffix = Path(rel).suffix.lower()
        if suffix == ".py":
            try:
                ast.parse(source, filename=rel)
                return {"ok": True, "file": rel, "format": "python", "message": "Python syntax check passed."}
            except SyntaxError as exc:
                return {
                    "ok": False,
                    "file": rel,
                    "format": "python",
                    "message": str(exc),
                    "lineno": exc.lineno,
                    "offset": exc.offset,
                }
        if suffix == ".json":
            try:
                json.loads(source)
                return {"ok": True, "file": rel, "format": "json", "message": "JSON parser check passed."}
            except json.JSONDecodeError as exc:
                return {
                    "ok": False,
                    "file": rel,
                    "format": "json",
                    "message": str(exc),
                    "lineno": exc.lineno,
                    "offset": exc.colno,
                }
        if suffix in {".yaml", ".yml"}:
            if yaml is None:
                return {
                    "ok": False,
                    "file": rel,
                    "format": "yaml",
                    "message": "YAML validation requires PyYAML to be installed.",
                }
            try:
                yaml.safe_load(source)
                return {"ok": True, "file": rel, "format": "yaml", "message": "YAML parser check passed."}
            except Exception as exc:
                return {"ok": False, "file": rel, "format": "yaml", "message": str(exc)}
        return {"ok": True, "file": rel, "format": "text", "message": "Whole file text check passed."}

    def _read_utf8(self, path: Path) -> str:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WholeFileReplaceError(f"Whole file replacement target is not UTF-8 text: {path}") from exc

    def _diff_lines(self, text: str) -> list[str]:
        return [line + "\n" for line in text.splitlines()]

    def _sha256(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
