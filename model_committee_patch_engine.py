from __future__ import annotations

import ast
import difflib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only in minimal Python environments.
    yaml = None

from model_committee_patch_engine_files import (
    WHOLE_FILE_REPLACE_SCHEMA,
    WholeFileReplaceError,
    WholeFileReplaceMaterializer,
)
from model_committee_patch_engine_queue import (
    PATCH_TASK_QUEUE_SCHEMA,
    PatchTaskQueueError,
    PatchTaskQueueMaterializer,
)

FUNCTION_PATCH_SCHEMA = "phoenix_function_patch_v1"
STRUCTURED_EDIT_SCHEMA = "phoenix_structured_edit_v1"
CONFIG_EDIT_SCHEMA = "phoenix_config_edit_v1"
TEXT_BLOCK_EDIT_SCHEMA = "phoenix_text_block_edit_v1"
PATCH_ENGINE_PACKAGE_SCHEMA = "phoenix_patch_engine_package_v1"
SUPPORTED_STRUCTURED_SCHEMAS = {
    FUNCTION_PATCH_SCHEMA,
    STRUCTURED_EDIT_SCHEMA,
    CONFIG_EDIT_SCHEMA,
    TEXT_BLOCK_EDIT_SCHEMA,
    WHOLE_FILE_REPLACE_SCHEMA,
    PATCH_TASK_QUEUE_SCHEMA,
}


class PatchEngineError(ValueError):
    """Raised when a structured patch package cannot be materialized."""


def _coerce_text(value: Any, lines: Any = None) -> str:
    if isinstance(lines, list):
        return "\n".join(str(line) for line in lines)
    return "" if value is None else str(value)


def _parse_occurrence(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        occurrence = int(value)
    except (TypeError, ValueError) as exc:
        raise PatchEngineError(f"Structured edit occurrence must be an integer: {value}") from exc
    if occurrence < 1:
        raise PatchEngineError("Structured edit occurrence must be 1 or greater.")
    return occurrence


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


def _parse_config_path(value: Any) -> list[Any]:
    if isinstance(value, list):
        return [_coerce_config_path_token(item) for item in value]
    if isinstance(value, tuple):
        return [_coerce_config_path_token(item) for item in value]
    if isinstance(value, str):
        text = value.strip()
        if text in {"", "$"}:
            return []
        if text.startswith("/"):
            return [_coerce_config_path_token(_unescape_json_pointer(part)) for part in text.split("/")[1:]]
        return _parse_dotted_config_path(text)
    raise PatchEngineError("Config edit path must be a list, dotted string, JSON pointer, or `$` for document root.")


def _coerce_config_path_token(value: Any) -> Any:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value
    raise PatchEngineError(f"Config edit path token must be a string key or integer list index: {value!r}")


def _unescape_json_pointer(value: str) -> str:
    return value.replace("~1", "/").replace("~0", "~")


def _parse_dotted_config_path(text: str) -> list[Any]:
    tokens: list[Any] = []
    current: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == ".":
            if current:
                tokens.append("".join(current))
                current = []
            index += 1
            continue
        if char == "[":
            if current:
                tokens.append("".join(current))
                current = []
            close = text.find("]", index + 1)
            if close < 0:
                raise PatchEngineError(f"Config edit path has an unterminated list/key selector: {text}")
            raw = text[index + 1 : close].strip()
            if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
                tokens.append(raw[1:-1])
            elif raw.isdigit() or (raw.startswith("-") and raw[1:].isdigit()):
                tokens.append(int(raw))
            elif raw:
                tokens.append(raw)
            else:
                raise PatchEngineError(f"Config edit path has an empty selector: {text}")
            index = close + 1
            continue
        current.append(char)
        index += 1
    if current:
        tokens.append("".join(current))
    if not tokens and text not in {"", "$"}:
        raise PatchEngineError(f"Config edit path did not contain any tokens: {text}")
    return tokens


@dataclass
class FunctionPatchEdit:
    file: str
    symbol: str
    replacement: str
    kind: str = "function_replace"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> FunctionPatchEdit:
        replacement = payload.get("replacement", "")
        if not replacement and isinstance(payload.get("replacement_lines"), list):
            replacement = "\n".join(str(line) for line in payload.get("replacement_lines") or [])
        edit = cls(
            file=str(payload.get("file") or "").strip(),
            symbol=str(payload.get("symbol") or "").strip(),
            replacement=str(replacement),
            kind=str(payload.get("kind") or "function_replace").strip() or "function_replace",
        )
        if edit.kind != "function_replace":
            raise PatchEngineError(f"Unsupported function patch edit kind: {edit.kind}")
        if not edit.file:
            raise PatchEngineError("Function patch edit is missing `file`.")
        if not edit.symbol:
            raise PatchEngineError(f"Function patch edit for {edit.file} is missing `symbol`.")
        if not edit.replacement.strip():
            raise PatchEngineError(f"Function patch edit for {edit.file}:{edit.symbol} is missing `replacement`.")
        return edit


@dataclass
class StructuredTextEdit:
    file: str
    operation: str
    target: str = ""
    replacement: str = ""
    anchor: str = ""
    occurrence: int | None = None
    kind: str = "structured_edit_json"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> StructuredTextEdit:
        kind = str(payload.get("kind") or "structured_edit_json").strip() or "structured_edit_json"
        if kind != "structured_edit_json":
            raise PatchEngineError(f"Unsupported structured edit kind: {kind}")
        operation = str(payload.get("operation") or payload.get("op") or "").strip().lower()
        if operation not in {"replace", "delete", "insert_before", "insert_after"}:
            raise PatchEngineError(f"Unsupported structured edit operation: {operation or '(missing)'}")
        anchor_payload = payload.get("anchor", "")
        occurrence = payload.get("occurrence")
        if isinstance(anchor_payload, dict):
            if occurrence is None:
                occurrence = anchor_payload.get("occurrence")
            anchor = _coerce_text(anchor_payload.get("text", ""), anchor_payload.get("lines"))
        else:
            anchor = _coerce_text(anchor_payload, payload.get("anchor_lines"))
        edit = cls(
            file=str(payload.get("file") or "").strip(),
            operation=operation,
            target=_coerce_text(
                payload.get("target", payload.get("old", payload.get("match", ""))),
                payload.get("target_lines") or payload.get("old_lines") or payload.get("match_lines"),
            ),
            replacement=_coerce_text(
                payload.get("replacement", payload.get("new", payload.get("insert", ""))),
                payload.get("replacement_lines") or payload.get("new_lines") or payload.get("insert_lines"),
            ),
            anchor=anchor,
            occurrence=_parse_occurrence(occurrence),
            kind=kind,
        )
        if not edit.file:
            raise PatchEngineError("Structured edit is missing `file`.")
        if edit.operation in {"replace", "delete"} and not edit.target:
            raise PatchEngineError(f"Structured edit for {edit.file} requires `target` text.")
        if edit.operation in {"insert_before", "insert_after"}:
            if not edit.anchor:
                raise PatchEngineError(f"Structured insert edit for {edit.file} requires `anchor` text.")
            if not edit.replacement:
                raise PatchEngineError(
                    f"Structured insert edit for {edit.file} requires `insert` or `replacement` text."
                )
        return edit


@dataclass
class ConfigParserEdit:
    file: str
    operation: str
    path: list[Any]
    value: Any = None
    expected: Any = None
    expected_present: bool = False
    create_missing: bool = False
    kind: str = "config_parser_edit"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ConfigParserEdit:
        kind = str(payload.get("kind") or "config_parser_edit").strip() or "config_parser_edit"
        if kind not in {"config_parser_edit", "config_edit_json"}:
            raise PatchEngineError(f"Unsupported config edit kind: {kind}")
        operation = str(payload.get("operation") or payload.get("op") or "").strip().lower()
        if operation not in {"set", "delete", "append"}:
            raise PatchEngineError(f"Unsupported config edit operation: {operation or '(missing)'}")
        path_key = next((key for key in ("path", "json_path", "yaml_path", "key_path") if key in payload), "")
        if not path_key:
            raise PatchEngineError("Config edit is missing `path`.")
        value_present = any(key in payload for key in ("value", "new", "item", "entry"))
        value = (
            payload["value"]
            if "value" in payload
            else payload["new"]
            if "new" in payload
            else payload["item"]
            if "item" in payload
            else payload.get("entry")
        )
        if operation in {"set", "append"} and not value_present:
            raise PatchEngineError(f"Config edit operation `{operation}` requires `value`.")
        edit = cls(
            file=str(payload.get("file") or "").strip(),
            operation=operation,
            path=_parse_config_path(payload[path_key]),
            value=value,
            expected=payload.get("expected"),
            expected_present="expected" in payload,
            create_missing=_coerce_bool(payload.get("create_missing"), False),
            kind="config_parser_edit",
        )
        if not edit.file:
            raise PatchEngineError("Config edit is missing `file`.")
        if edit.operation in {"delete", "append"} and not edit.path:
            raise PatchEngineError(f"Config edit operation `{edit.operation}` requires a non-root path.")
        return edit


@dataclass
class TextBlockEdit:
    file: str
    operation: str
    replacement: str
    heading: str = ""
    level: int | None = None
    start_marker: str = ""
    end_marker: str = ""
    target: str = ""
    occurrence: int | None = None
    kind: str = "text_block_edit"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> TextBlockEdit:
        kind = str(payload.get("kind") or "text_block_edit").strip() or "text_block_edit"
        if kind not in {"text_block_edit", "section_block_replace"}:
            raise PatchEngineError(f"Unsupported text block edit kind: {kind}")
        operation = str(payload.get("operation") or payload.get("op") or "").strip().lower()
        if operation not in {"replace_section", "replace_between_markers", "replace_block"}:
            raise PatchEngineError(f"Unsupported text block edit operation: {operation or '(missing)'}")
        heading_payload = payload.get("heading", payload.get("section_heading", ""))
        level = payload.get("level", payload.get("heading_level"))
        replacement = _coerce_text(
            payload.get("replacement", payload.get("new", payload.get("body", ""))),
            payload.get("replacement_lines") or payload.get("new_lines") or payload.get("body_lines"),
        )
        edit = cls(
            file=str(payload.get("file") or "").strip(),
            operation=operation,
            replacement=replacement,
            heading=str(heading_payload or "").strip(),
            level=_parse_occurrence(level) if level not in (None, "") else None,
            start_marker=str(payload.get("start_marker") or payload.get("begin_marker") or "").strip(),
            end_marker=str(payload.get("end_marker") or payload.get("finish_marker") or "").strip(),
            target=_coerce_text(
                payload.get("target", payload.get("old", payload.get("block", ""))),
                payload.get("target_lines") or payload.get("old_lines") or payload.get("block_lines"),
            ),
            occurrence=_parse_occurrence(payload.get("occurrence")),
            kind="text_block_edit",
        )
        if not edit.file:
            raise PatchEngineError("Text block edit is missing `file`.")
        if not edit.replacement:
            raise PatchEngineError(f"Text block edit for {edit.file} requires `replacement` text.")
        if edit.operation == "replace_section" and not edit.heading:
            raise PatchEngineError(f"Text section edit for {edit.file} requires `heading`.")
        if edit.operation == "replace_between_markers" and (not edit.start_marker or not edit.end_marker):
            raise PatchEngineError(f"Text marker block edit for {edit.file} requires `start_marker` and `end_marker`.")
        if edit.operation == "replace_block" and not edit.target:
            raise PatchEngineError(f"Text exact block edit for {edit.file} requires `target` text.")
        return edit


@dataclass
class MaterializedPatch:
    ok: bool
    message: str
    diff: str = ""
    touched_files: list[str] | None = None
    edits: list[Any] | None = None
    package: dict[str, Any] | None = None
    verification: list[dict[str, Any]] | None = None
    strategy: str = ""
    source_schema: str = ""
    source_index: int = -1
    candidate_count: int = 0
    attempts: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "diff": self.diff,
            "touched_files": list(self.touched_files or []),
            "edits": [self._edit_summary(edit) for edit in (self.edits or [])],
            "package_schema": (self.package or {}).get("schema", ""),
            "verification": list(self.verification or []),
            "strategy": self.strategy,
            "source_schema": self.source_schema,
            "source_index": self.source_index,
            "candidate_count": self.candidate_count,
            "attempts": list(self.attempts or []),
        }

    def _edit_summary(self, edit: Any) -> dict[str, Any]:
        summary = {
            "file": str(getattr(edit, "file", "")),
            "kind": str(getattr(edit, "kind", "")),
        }
        symbol = str(getattr(edit, "symbol", ""))
        operation = str(getattr(edit, "operation", ""))
        path = getattr(edit, "path", None)
        heading = str(getattr(edit, "heading", ""))
        if symbol:
            summary["symbol"] = symbol
        if operation:
            summary["operation"] = operation
        if path is not None:
            summary["path"] = list(path)
        if heading:
            summary["heading"] = heading
        return summary


class PatchMaterializer:
    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()

    def relative_path(self, path: str | Path) -> str:
        item = Path(path).expanduser()
        if not item.is_absolute():
            item = self.workspace_root / item
        item = item.resolve()
        try:
            rel = item.relative_to(self.workspace_root)
        except ValueError as exc:
            raise PatchEngineError(f"Target is outside allowed root: {item}") from exc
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

    def parse_function_patch(self, payload: dict[str, Any]) -> tuple[list[FunctionPatchEdit], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise PatchEngineError("Function patch payload must be a JSON object.")
        if str(payload.get("schema") or "") != FUNCTION_PATCH_SCHEMA:
            raise PatchEngineError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_edits = payload.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise PatchEngineError("Function patch payload must include a non-empty `edits` list.")
        edits = [FunctionPatchEdit.from_dict(dict(item)) for item in raw_edits if isinstance(item, dict)]
        if not edits:
            raise PatchEngineError("Function patch payload did not include any valid edits.")
        return edits, payload

    def parse_structured_edit_patch(self, payload: dict[str, Any]) -> tuple[list[StructuredTextEdit], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise PatchEngineError("Structured edit payload must be a JSON object.")
        if str(payload.get("schema") or "") != STRUCTURED_EDIT_SCHEMA:
            raise PatchEngineError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_edits = payload.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise PatchEngineError("Structured edit payload must include a non-empty `edits` list.")
        edits = [StructuredTextEdit.from_dict(dict(item)) for item in raw_edits if isinstance(item, dict)]
        if not edits:
            raise PatchEngineError("Structured edit payload did not include any valid edits.")
        return edits, payload

    def parse_config_edit_patch(self, payload: dict[str, Any]) -> tuple[list[ConfigParserEdit], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise PatchEngineError("Config edit payload must be a JSON object.")
        if str(payload.get("schema") or "") != CONFIG_EDIT_SCHEMA:
            raise PatchEngineError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_edits = payload.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise PatchEngineError("Config edit payload must include a non-empty `edits` list.")
        edits = [ConfigParserEdit.from_dict(dict(item)) for item in raw_edits if isinstance(item, dict)]
        if not edits:
            raise PatchEngineError("Config edit payload did not include any valid edits.")
        return edits, payload

    def parse_text_block_edit_patch(self, payload: dict[str, Any]) -> tuple[list[TextBlockEdit], dict[str, Any]]:
        if not isinstance(payload, dict):
            raise PatchEngineError("Text block edit payload must be a JSON object.")
        if str(payload.get("schema") or "") != TEXT_BLOCK_EDIT_SCHEMA:
            raise PatchEngineError(f"Unsupported patch schema: {payload.get('schema')}")
        raw_edits = payload.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise PatchEngineError("Text block edit payload must include a non-empty `edits` list.")
        edits = [TextBlockEdit.from_dict(dict(item)) for item in raw_edits if isinstance(item, dict)]
        if not edits:
            raise PatchEngineError("Text block edit payload did not include any valid edits.")
        return edits, payload

    def materialize_function_patch(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_function_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: dict[str, str] = {}
            edited: dict[str, str] = {}
            touched: list[str] = []
            for edit in edits:
                rel = self.relative_path(edit.file)
                if allowed and rel not in allowed:
                    raise PatchEngineError(f"Function patch touches file outside selected editable set: {rel}")
                if not rel.lower().endswith(".py"):
                    raise PatchEngineError(f"Function patch v1 only supports Python files: {rel}")
                target = (self.workspace_root / rel).resolve()
                if not target.exists() or not target.is_file():
                    raise PatchEngineError(f"Function patch target does not exist: {rel}")
                if rel not in originals:
                    originals[rel] = self._read_utf8(target)
                    edited[rel] = originals[rel]
                    touched.append(rel)
                edited[rel] = self.replace_python_symbol(edited[rel], edit.symbol, edit.replacement)

            verification: list[dict[str, Any]] = []
            for rel in touched:
                verification.append(self._validate_python(rel, edited[rel]))
            failed = [item for item in verification if not item.get("ok")]
            if failed:
                return MaterializedPatch(
                    False,
                    "Function patch materialization produced invalid Python syntax.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="function_replace",
                    source_schema=FUNCTION_PATCH_SCHEMA,
                )

            diff = self.generate_diff(originals, edited)
            if not diff.strip():
                return MaterializedPatch(
                    False,
                    "Function patch materialization made no file changes.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="function_replace",
                    source_schema=FUNCTION_PATCH_SCHEMA,
                )
            return MaterializedPatch(
                True,
                "Function patch materialized to a local unified diff.",
                diff=diff,
                touched_files=touched,
                edits=edits,
                package=package,
                verification=verification,
                strategy="function_replace",
                source_schema=FUNCTION_PATCH_SCHEMA,
            )
        except PatchEngineError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def materialize_structured_edit_patch(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_structured_edit_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: dict[str, str] = {}
            edited: dict[str, str] = {}
            touched: list[str] = []
            for edit in edits:
                rel = self.relative_path(edit.file)
                if allowed and rel not in allowed:
                    raise PatchEngineError(f"Structured edit touches file outside selected editable set: {rel}")
                target = (self.workspace_root / rel).resolve()
                if not target.exists() or not target.is_file():
                    raise PatchEngineError(f"Structured edit target does not exist: {rel}")
                if rel not in originals:
                    originals[rel] = self._read_utf8(target)
                    edited[rel] = originals[rel]
                    touched.append(rel)
                edited[rel] = self.apply_structured_text_edit(edited[rel], edit)

            verification: list[dict[str, Any]] = []
            for rel in touched:
                if rel.lower().endswith(".py"):
                    verification.append(self._validate_python(rel, edited[rel]))
            failed = [item for item in verification if not item.get("ok")]
            if failed:
                return MaterializedPatch(
                    False,
                    "Structured edit materialization produced invalid Python syntax.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="structured_edit_json",
                    source_schema=STRUCTURED_EDIT_SCHEMA,
                )
            diff = self.generate_diff(originals, edited)
            if not diff.strip():
                return MaterializedPatch(
                    False,
                    "Structured edit materialization made no file changes.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="structured_edit_json",
                    source_schema=STRUCTURED_EDIT_SCHEMA,
                )
            return MaterializedPatch(
                True,
                "Structured edit materialized to a local unified diff.",
                diff=diff,
                touched_files=touched,
                edits=edits,
                package=package,
                verification=verification,
                strategy="structured_edit_json",
                source_schema=STRUCTURED_EDIT_SCHEMA,
            )
        except PatchEngineError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                strategy="structured_edit_json",
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def materialize_config_edit_patch(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_config_edit_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: dict[str, str] = {}
            edited: dict[str, str] = {}
            documents: dict[str, Any] = {}
            document_kinds: dict[str, str] = {}
            touched: list[str] = []
            for edit in edits:
                rel = self.relative_path(edit.file)
                if allowed and rel not in allowed:
                    raise PatchEngineError(f"Config edit touches file outside selected editable set: {rel}")
                document_kind = self._config_document_kind(rel)
                target = (self.workspace_root / rel).resolve()
                if not target.exists() or not target.is_file():
                    raise PatchEngineError(f"Config edit target does not exist: {rel}")
                if rel not in originals:
                    originals[rel] = self._read_utf8(target)
                    documents[rel] = self._parse_config_document(rel, originals[rel], document_kind)
                    document_kinds[rel] = document_kind
                    touched.append(rel)
                documents[rel] = self.apply_config_parser_edit(documents[rel], edit)

            verification: list[dict[str, Any]] = []
            for rel in touched:
                edited[rel] = self._serialize_config_document(rel, documents[rel], document_kinds[rel], originals[rel])
                verification.append(self._validate_config_document(rel, edited[rel], document_kinds[rel]))
            failed = [item for item in verification if not item.get("ok")]
            if failed:
                return MaterializedPatch(
                    False,
                    "Config edit materialization produced invalid JSON/YAML syntax.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="config_parser_edit",
                    source_schema=CONFIG_EDIT_SCHEMA,
                )
            diff = self.generate_diff(originals, edited)
            if not diff.strip():
                return MaterializedPatch(
                    False,
                    "Config edit materialization made no file changes.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="config_parser_edit",
                    source_schema=CONFIG_EDIT_SCHEMA,
                )
            return MaterializedPatch(
                True,
                "Config edit materialized to a local unified diff.",
                diff=diff,
                touched_files=touched,
                edits=edits,
                package=package,
                verification=verification,
                strategy="config_parser_edit",
                source_schema=CONFIG_EDIT_SCHEMA,
            )
        except PatchEngineError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                strategy="config_parser_edit",
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def materialize_text_block_edit_patch(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_text_block_edit_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: dict[str, str] = {}
            edited: dict[str, str] = {}
            touched: list[str] = []
            for edit in edits:
                rel = self.relative_path(edit.file)
                if allowed and rel not in allowed:
                    raise PatchEngineError(f"Text block edit touches file outside selected editable set: {rel}")
                self._text_document_kind(rel)
                target = (self.workspace_root / rel).resolve()
                if not target.exists() or not target.is_file():
                    raise PatchEngineError(f"Text block edit target does not exist: {rel}")
                if rel not in originals:
                    originals[rel] = self._read_utf8(target)
                    edited[rel] = originals[rel]
                    touched.append(rel)
                edited[rel] = self.apply_text_block_edit(edited[rel], edit)

            verification = [
                {"ok": True, "file": rel, "message": "Text block materialization check passed."} for rel in touched
            ]
            diff = self.generate_diff(originals, edited)
            if not diff.strip():
                return MaterializedPatch(
                    False,
                    "Text block edit materialization made no file changes.",
                    touched_files=touched,
                    edits=edits,
                    package=package,
                    verification=verification,
                    strategy="text_block_edit",
                    source_schema=TEXT_BLOCK_EDIT_SCHEMA,
                )
            return MaterializedPatch(
                True,
                "Text block edit materialized to a local unified diff.",
                diff=diff,
                touched_files=touched,
                edits=edits,
                package=package,
                verification=verification,
                strategy="text_block_edit",
                source_schema=TEXT_BLOCK_EDIT_SCHEMA,
            )
        except PatchEngineError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                strategy="text_block_edit",
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def materialize_whole_file_replace_patch(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            result = WholeFileReplaceMaterializer(self.workspace_root).materialize(payload, allowed_paths=allowed_paths)
            return MaterializedPatch(
                True,
                "Whole file replacement materialized to a local unified diff.",
                diff=result.diff,
                touched_files=result.touched_files,
                edits=result.edits,
                package=result.package,
                verification=result.verification,
                strategy="whole_file_replace",
                source_schema=WHOLE_FILE_REPLACE_SCHEMA,
            )
        except WholeFileReplaceError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                strategy="whole_file_replace",
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def materialize_patch_task_queue(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        try:
            result = PatchTaskQueueMaterializer(self.workspace_root).materialize(payload, allowed_paths=allowed_paths)
            return MaterializedPatch(
                True,
                "Patch task queue materialized staged tasks to a local unified diff.",
                diff=result.diff,
                touched_files=result.touched_files,
                edits=result.edits,
                package=result.package,
                verification=result.verification,
                strategy="patch_task_queue",
                source_schema=PATCH_TASK_QUEUE_SCHEMA,
                attempts=result.stage_results,
            )
        except PatchTaskQueueError as exc:
            return MaterializedPatch(
                False,
                str(exc),
                package=payload if isinstance(payload, dict) else {},
                strategy="patch_task_queue",
                source_schema=str(payload.get("schema") or "") if isinstance(payload, dict) else "",
            )

    def apply_structured_text_edit(self, source: str, edit: StructuredTextEdit) -> str:
        line_ending = self._dominant_line_ending(source)
        if edit.operation == "replace":
            target = self._normalize_fragment(edit.target, line_ending)
            replacement = self._normalize_fragment(edit.replacement, line_ending)
            return self._replace_exact_occurrence(source, target, replacement, edit.occurrence, edit.file)
        if edit.operation == "delete":
            target = self._normalize_fragment(edit.target, line_ending)
            return self._replace_exact_occurrence(source, target, "", edit.occurrence, edit.file)
        anchor = self._normalize_fragment(edit.anchor, line_ending)
        insertion = self._normalize_fragment(edit.replacement, line_ending)
        index = self._resolve_occurrence_index(source, anchor, edit.occurrence, edit.file)
        if edit.operation == "insert_before":
            return source[:index] + insertion + source[index:]
        if edit.operation == "insert_after":
            end = index + len(anchor)
            return source[:end] + insertion + source[end:]
        raise PatchEngineError(f"Unsupported structured edit operation: {edit.operation}")

    def apply_config_parser_edit(self, document: Any, edit: ConfigParserEdit) -> Any:
        if edit.expected_present:
            current = self._get_config_value(document, edit.path, edit.file)
            if current != edit.expected:
                raise PatchEngineError(
                    f"Config edit expected value mismatch in {edit.file} at {self._format_config_path(edit.path)}."
                )
        if edit.operation == "set":
            return self._set_config_value(document, edit.path, edit.value, edit.create_missing, edit.file)
        if edit.operation == "delete":
            self._delete_config_value(document, edit.path, edit.file)
            return document
        if edit.operation == "append":
            try:
                target = self._get_config_value(document, edit.path, edit.file)
            except PatchEngineError:
                if not edit.create_missing:
                    raise
                document = self._set_config_value(document, edit.path, [], True, edit.file)
                target = self._get_config_value(document, edit.path, edit.file)
            if not isinstance(target, list):
                raise PatchEngineError(
                    f"Config append target is not a list in {edit.file} at {self._format_config_path(edit.path)}."
                )
            target.append(edit.value)
            return document
        raise PatchEngineError(f"Unsupported config edit operation: {edit.operation}")

    def apply_text_block_edit(self, source: str, edit: TextBlockEdit) -> str:
        line_ending = self._dominant_line_ending(source)
        if edit.operation == "replace_block":
            target = self._normalize_fragment(edit.target, line_ending)
            replacement = self._normalize_fragment(edit.replacement, line_ending)
            return self._replace_exact_occurrence(source, target, replacement, edit.occurrence, edit.file)
        replacement_block = self._normalize_block_replacement(edit.replacement, line_ending)
        if edit.operation == "replace_section":
            return self._replace_markdown_section(source, edit, replacement_block)
        if edit.operation == "replace_between_markers":
            return self._replace_between_markers(source, edit, replacement_block)
        raise PatchEngineError(f"Unsupported text block edit operation: {edit.operation}")

    def replace_python_symbol(self, source: str, symbol: str, replacement: str) -> str:
        start_line, end_line = self.locate_python_symbol(source, symbol)
        lines = source.splitlines(keepends=True)
        if start_line < 1 or end_line < start_line or end_line > len(lines):
            raise PatchEngineError(f"Invalid source range for symbol {symbol}: {start_line}-{end_line}")
        target_indent = self._line_indent(lines[start_line - 1])
        line_ending = self._dominant_line_ending(source)
        replacement_text = self._prepare_replacement(replacement, target_indent, line_ending)
        start_index = sum(len(line) for line in lines[: start_line - 1])
        end_index = sum(len(line) for line in lines[:end_line])
        return source[:start_index] + replacement_text + source[end_index:]

    def locate_python_symbol(self, source: str, symbol: str) -> tuple[int, int]:
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            raise PatchEngineError(f"Cannot parse Python target before replacement: {exc}") from exc
        if not [part for part in symbol.split(".") if part]:
            raise PatchEngineError("Python symbol cannot be empty.")
        for dotted, node in self._iter_named_python_nodes(tree):
            if dotted == symbol:
                start = self._node_start_lineno(node)
                end = getattr(node, "end_lineno", None)
                if not end:
                    end = self._scan_python_block_end(source, start)
                return int(start), int(end)
        raise PatchEngineError(f"Python symbol not found: {symbol}")

    def generate_diff(self, originals: dict[str, str], edited: dict[str, str]) -> str:
        chunks: list[str] = []
        for rel in sorted(edited):
            before = originals.get(rel, "")
            after = edited[rel]
            if before == after:
                continue
            diff_lines = list(
                difflib.unified_diff(
                    self._diff_lines(before),
                    self._diff_lines(after),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                )
            )
            if diff_lines:
                chunks.append(f"diff --git a/{rel} b/{rel}\n")
                chunks.extend(diff_lines)
                if chunks and not chunks[-1].endswith("\n"):
                    chunks[-1] += "\n"
        return "".join(chunks)

    def _iter_named_python_nodes(self, tree: ast.AST) -> Iterable[tuple[str, ast.AST]]:
        def walk(body: Iterable[ast.stmt], parents: list[str]) -> Iterable[tuple[str, ast.AST]]:
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    dotted = ".".join([*parents, node.name])
                    yield dotted, node
                    if isinstance(node, ast.ClassDef):
                        yield from walk(node.body, [*parents, node.name])

        yield from walk(getattr(tree, "body", []), [])

    def _node_start_lineno(self, node: ast.AST) -> int:
        linenos = [int(getattr(node, "lineno", 0) or 0)]
        for decorator in getattr(node, "decorator_list", []) or []:
            linenos.append(int(getattr(decorator, "lineno", 0) or 0))
        return min(line for line in linenos if line > 0)

    def _scan_python_block_end(self, source: str, start_line: int) -> int:
        lines = source.splitlines()
        if start_line >= len(lines):
            return len(lines)
        base_indent = len(self._line_indent(lines[start_line - 1]))
        end_line = start_line
        for index in range(start_line, len(lines)):
            line = lines[index]
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and len(self._line_indent(line)) <= base_indent:
                break
            end_line = index + 1
        return end_line

    def _validate_python(self, rel: str, source: str) -> dict[str, Any]:
        try:
            ast.parse(source, filename=rel)
            return {"ok": True, "file": rel, "message": "Python syntax check passed."}
        except SyntaxError as exc:
            return {
                "ok": False,
                "file": rel,
                "message": str(exc),
                "lineno": exc.lineno,
                "offset": exc.offset,
            }

    def _config_document_kind(self, rel: str) -> str:
        suffix = Path(rel).suffix.lower()
        if suffix == ".json":
            return "json"
        if suffix in {".yaml", ".yml"}:
            if yaml is None:
                raise PatchEngineError("YAML config edits require PyYAML to be installed.")
            return "yaml"
        raise PatchEngineError(f"Config edit v1 only supports .json, .yaml, and .yml files: {rel}")

    def _parse_config_document(self, rel: str, source: str, document_kind: str) -> Any:
        if document_kind == "json":
            try:
                return json.loads(source)
            except json.JSONDecodeError as exc:
                raise PatchEngineError(f"Cannot parse JSON config target {rel}: {exc}") from exc
        if document_kind == "yaml":
            if yaml is None:
                raise PatchEngineError("YAML config edits require PyYAML to be installed.")
            try:
                loaded = yaml.safe_load(source)
            except Exception as exc:
                raise PatchEngineError(f"Cannot parse YAML config target {rel}: {exc}") from exc
            return {} if loaded is None else loaded
        raise PatchEngineError(f"Unsupported config document kind for {rel}: {document_kind}")

    def _serialize_config_document(self, rel: str, document: Any, document_kind: str, original: str) -> str:
        line_ending = self._dominant_line_ending(original)
        if document_kind == "json":
            text = json.dumps(document, ensure_ascii=False, indent=2)
        elif document_kind == "yaml":
            if yaml is None:
                raise PatchEngineError("YAML config edits require PyYAML to be installed.")
            text = yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=False)
        else:
            raise PatchEngineError(f"Unsupported config document kind for {rel}: {document_kind}")
        text = text.rstrip("\n") + "\n"
        return self._normalize_fragment(text, line_ending)

    def _validate_config_document(self, rel: str, source: str, document_kind: str) -> dict[str, Any]:
        try:
            self._parse_config_document(rel, source, document_kind)
            return {"ok": True, "file": rel, "format": document_kind, "message": "Config parser check passed."}
        except PatchEngineError as exc:
            return {"ok": False, "file": rel, "format": document_kind, "message": str(exc)}

    def _text_document_kind(self, rel: str) -> str:
        suffix = Path(rel).suffix.lower()
        allowed = {".md", ".markdown", ".txt", ".rst", ".adoc", ".text"}
        if suffix not in allowed:
            raise PatchEngineError(f"Text block edit v1 only supports plain document files: {rel}")
        return suffix.lstrip(".")

    def _get_config_value(self, document: Any, path: list[Any], rel: str) -> Any:
        current = document
        for token in path:
            current = self._config_child(current, token, rel)
        return current

    def _config_child(self, current: Any, token: Any, rel: str) -> Any:
        if isinstance(current, dict):
            if not isinstance(token, str):
                raise PatchEngineError(
                    f"Config path expected object key in {rel} at token {token!r}; use string keys for objects."
                )
            if token not in current:
                raise PatchEngineError(f"Config path not found in {rel}: {token}")
            return current[token]
        if isinstance(current, list):
            if not isinstance(token, int) or isinstance(token, bool):
                raise PatchEngineError(f"Config path expected list index in {rel} at token {token!r}.")
            if token < 0 or token >= len(current):
                raise PatchEngineError(f"Config list index out of range in {rel}: {token}")
            return current[token]
        raise PatchEngineError(f"Config path cannot descend into {type(current).__name__} in {rel} at token {token!r}.")

    def _set_config_value(
        self,
        document: Any,
        path: list[Any],
        value: Any,
        create_missing: bool,
        rel: str,
    ) -> Any:
        if not path:
            return value
        parent, token = self._resolve_config_parent(document, path, create_missing, rel)
        if isinstance(parent, dict):
            if not isinstance(token, str):
                raise PatchEngineError(f"Config set expected object key in {rel}: {token!r}")
            if token not in parent and not create_missing:
                raise PatchEngineError(f"Config path not found in {rel}: {token}")
            parent[token] = value
            return document
        if isinstance(parent, list):
            if not isinstance(token, int) or isinstance(token, bool):
                raise PatchEngineError(f"Config set expected list index in {rel}: {token!r}")
            if 0 <= token < len(parent):
                parent[token] = value
                return document
            if create_missing and token == len(parent):
                parent.append(value)
                return document
            raise PatchEngineError(f"Config list index out of range in {rel}: {token}")
        raise PatchEngineError(f"Config set parent is not an object or list in {rel}.")

    def _delete_config_value(self, document: Any, path: list[Any], rel: str) -> None:
        if not path:
            raise PatchEngineError(f"Config delete requires a non-root path in {rel}.")
        parent, token = self._resolve_config_parent(document, path, False, rel)
        if isinstance(parent, dict):
            if not isinstance(token, str):
                raise PatchEngineError(f"Config delete expected object key in {rel}: {token!r}")
            if token not in parent:
                raise PatchEngineError(f"Config path not found in {rel}: {token}")
            del parent[token]
            return
        if isinstance(parent, list):
            if not isinstance(token, int) or isinstance(token, bool):
                raise PatchEngineError(f"Config delete expected list index in {rel}: {token!r}")
            if token < 0 or token >= len(parent):
                raise PatchEngineError(f"Config list index out of range in {rel}: {token}")
            parent.pop(token)
            return
        raise PatchEngineError(f"Config delete parent is not an object or list in {rel}.")

    def _resolve_config_parent(
        self,
        document: Any,
        path: list[Any],
        create_missing: bool,
        rel: str,
    ) -> tuple[Any, Any]:
        if not path:
            raise PatchEngineError(f"Config path cannot resolve a parent for document root in {rel}.")
        current = document
        for position, token in enumerate(path[:-1]):
            next_token = path[position + 1]
            if isinstance(current, dict):
                if not isinstance(token, str):
                    raise PatchEngineError(f"Config path expected object key in {rel}: {token!r}")
                if token not in current:
                    if not create_missing:
                        raise PatchEngineError(f"Config path not found in {rel}: {token}")
                    current[token] = [] if isinstance(next_token, int) and not isinstance(next_token, bool) else {}
                current = current[token]
                continue
            if isinstance(current, list):
                if not isinstance(token, int) or isinstance(token, bool):
                    raise PatchEngineError(f"Config path expected list index in {rel}: {token!r}")
                if token < 0 or token >= len(current):
                    raise PatchEngineError(f"Config list index out of range in {rel}: {token}")
                current = current[token]
                continue
            raise PatchEngineError(
                f"Config path cannot descend into {type(current).__name__} in {rel} at {self._format_config_path(path[: position + 1])}."
            )
        return current, path[-1]

    def _format_config_path(self, path: list[Any]) -> str:
        if not path:
            return "$"
        parts = ["$"]
        for token in path:
            if isinstance(token, int) and not isinstance(token, bool):
                parts.append(f"[{token}]")
            else:
                parts.append(f".{token}")
        return "".join(parts)

    def _replace_markdown_section(self, source: str, edit: TextBlockEdit, replacement: str) -> str:
        matches = self._find_markdown_sections(source, edit.heading, edit.level)
        if not matches:
            raise PatchEngineError(f"Text section heading not found in {edit.file}: {edit.heading}")
        start, end = self._resolve_text_range(matches, edit.occurrence, edit.file, "section heading")
        return source[:start] + replacement + source[end:]

    def _find_markdown_sections(
        self,
        source: str,
        heading: str,
        level: int | None,
    ) -> list[tuple[int, int]]:
        target_text, heading_level = self._normalize_markdown_heading_target(heading)
        if level is None:
            level = heading_level
        lines = source.splitlines(keepends=True)
        offsets: list[int] = []
        offset = 0
        for line in lines:
            offsets.append(offset)
            offset += len(line)
        matches: list[tuple[int, int]] = []
        for index, line in enumerate(lines):
            parsed = self._parse_markdown_heading_line(line)
            if not parsed:
                continue
            current_level, current_text = parsed
            if current_text != target_text:
                continue
            if level is not None and current_level != level:
                continue
            end = len(source)
            for next_index in range(index + 1, len(lines)):
                next_heading = self._parse_markdown_heading_line(lines[next_index])
                if next_heading and next_heading[0] <= current_level:
                    end = offsets[next_index]
                    break
            matches.append((offsets[index], end))
        return matches

    def _normalize_markdown_heading_target(self, heading: str) -> tuple[str, int | None]:
        parsed = self._parse_markdown_heading_line(heading)
        if parsed:
            return parsed[1], parsed[0]
        return heading.strip(), None

    def _parse_markdown_heading_line(self, line: str) -> tuple[int, str] | None:
        text = line.strip()
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", text)
        if not match:
            return None
        heading_text = match.group(2).strip()
        return len(match.group(1)), heading_text

    def _replace_between_markers(self, source: str, edit: TextBlockEdit, replacement: str) -> str:
        matches = self._find_marker_blocks(source, edit.start_marker, edit.end_marker, edit.file)
        start, end = self._resolve_text_range(matches, edit.occurrence, edit.file, "marker block")
        return source[:start] + replacement + source[end:]

    def _find_marker_blocks(self, source: str, start_marker: str, end_marker: str, rel: str) -> list[tuple[int, int]]:
        lines = source.splitlines(keepends=True)
        offsets: list[int] = []
        offset = 0
        for line in lines:
            offsets.append(offset)
            offset += len(line)
        matches: list[tuple[int, int]] = []
        index = 0
        while index < len(lines):
            if start_marker not in lines[index]:
                index += 1
                continue
            end_index = next((probe for probe in range(index + 1, len(lines)) if end_marker in lines[probe]), -1)
            if end_index < 0:
                raise PatchEngineError(
                    f"Text marker block in {rel} has start marker without end marker: {start_marker}"
                )
            matches.append((offsets[index] + len(lines[index]), offsets[end_index]))
            index = end_index + 1
        if not matches:
            raise PatchEngineError(f"Text marker block not found in {rel}: {start_marker} ... {end_marker}")
        return matches

    def _resolve_text_range(
        self,
        matches: list[tuple[int, int]],
        occurrence: int | None,
        rel: str,
        label: str,
    ) -> tuple[int, int]:
        if occurrence is None:
            if len(matches) != 1:
                raise PatchEngineError(f"Text {label} is ambiguous in {rel}: {len(matches)} matches; set `occurrence`.")
            return matches[0]
        if occurrence < 1 or occurrence > len(matches):
            raise PatchEngineError(
                f"Text {label} occurrence {occurrence} is outside match count {len(matches)} for {rel}."
            )
        return matches[occurrence - 1]

    def _normalize_block_replacement(self, text: str, line_ending: str) -> str:
        replacement = self._normalize_fragment(text, line_ending)
        if replacement and not replacement.endswith(line_ending):
            replacement += line_ending
        return replacement

    def _prepare_replacement(self, replacement: str, target_indent: str, line_ending: str) -> str:
        text = replacement.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        lines = text.split("\n")
        first = next((line for line in lines if line.strip()), "")
        if target_indent and first and not self._line_indent(first):
            lines = [target_indent + line if line.strip() else line for line in lines]
        return line_ending.join(lines) + line_ending

    def _dominant_line_ending(self, source: str) -> str:
        crlf = source.count("\r\n")
        if crlf and crlf >= source.count("\n") - crlf:
            return "\r\n"
        return "\n"

    def _line_indent(self, line: str) -> str:
        match = re.match(r"[ \t]*", line)
        return match.group(0) if match else ""

    def _read_utf8(self, path: Path) -> str:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PatchEngineError(f"Patch Engine target is not UTF-8 text: {path}") from exc

    def _diff_lines(self, text: str) -> list[str]:
        return [line + "\n" for line in text.splitlines()]

    def _normalize_fragment(self, text: str, line_ending: str) -> str:
        return str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", line_ending)

    def _replace_exact_occurrence(
        self,
        source: str,
        target: str,
        replacement: str,
        occurrence: int | None,
        rel: str,
    ) -> str:
        index = self._resolve_occurrence_index(source, target, occurrence, rel)
        return source[:index] + replacement + source[index + len(target) :]

    def _resolve_occurrence_index(
        self,
        source: str,
        target: str,
        occurrence: int | None,
        rel: str,
    ) -> int:
        if not target:
            raise PatchEngineError(f"Structured edit target/anchor is empty for {rel}.")
        matches = self._find_occurrences(source, target)
        if not matches:
            preview = target[:80].replace("\n", "\\n")
            raise PatchEngineError(f"Structured edit target/anchor not found in {rel}: {preview}")
        if occurrence is None:
            if len(matches) != 1:
                raise PatchEngineError(
                    f"Structured edit target/anchor is ambiguous in {rel}: {len(matches)} matches; set `occurrence`."
                )
            return matches[0]
        if occurrence < 1 or occurrence > len(matches):
            raise PatchEngineError(
                f"Structured edit occurrence {occurrence} is outside match count {len(matches)} for {rel}."
            )
        return matches[occurrence - 1]

    def _find_occurrences(self, source: str, target: str) -> list[int]:
        matches: list[int] = []
        start = 0
        while True:
            index = source.find(target, start)
            if index < 0:
                return matches
            matches.append(index)
            start = index + max(len(target), 1)


class PatchEngineRouter:
    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.materializer = PatchMaterializer(self.workspace_root)

    def materialize_payload(
        self,
        payload: dict[str, Any],
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        schema = str(payload.get("schema") or "")
        if schema == FUNCTION_PATCH_SCHEMA:
            return self.materializer.materialize_function_patch(payload, allowed_paths=allowed_paths)
        if schema == STRUCTURED_EDIT_SCHEMA:
            return self.materializer.materialize_structured_edit_patch(payload, allowed_paths=allowed_paths)
        if schema == CONFIG_EDIT_SCHEMA:
            return self.materializer.materialize_config_edit_patch(payload, allowed_paths=allowed_paths)
        if schema == TEXT_BLOCK_EDIT_SCHEMA:
            return self.materializer.materialize_text_block_edit_patch(payload, allowed_paths=allowed_paths)
        if schema == WHOLE_FILE_REPLACE_SCHEMA:
            return self.materializer.materialize_whole_file_replace_patch(payload, allowed_paths=allowed_paths)
        if schema == PATCH_TASK_QUEUE_SCHEMA:
            return self.materializer.materialize_patch_task_queue(payload, allowed_paths=allowed_paths)
        return MaterializedPatch(
            False,
            f"Unsupported structured patch schema: {schema or '(missing)'}",
            package=payload,
            source_schema=schema,
        )

    def materialize_from_text(
        self,
        text: str,
        *,
        allowed_paths: Iterable[str | Path] | None = None,
    ) -> MaterializedPatch:
        candidates = extract_structured_patch_candidates(text)
        attempts: list[dict[str, Any]] = []
        for index, payload in enumerate(candidates):
            result = self.materialize_payload(payload, allowed_paths=allowed_paths)
            result.source_index = index
            result.candidate_count = len(candidates)
            summary = result.to_dict()
            if summary.get("diff"):
                summary["diff"] = f"<{len(result.diff)} chars local diff>"
            attempts.append(summary)
            if result.ok:
                result.attempts = attempts
                return result
        if candidates:
            return MaterializedPatch(
                False,
                "No structured patch payload could be materialized.",
                candidate_count=len(candidates),
                attempts=attempts,
            )
        return MaterializedPatch(False, "No structured patch payload found.", candidate_count=0, attempts=[])


def extract_structured_patch_candidates(text: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    search_regions = _structured_patch_candidate_regions(text)

    def add_candidate(raw: str) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        if isinstance(payload, dict) and payload.get("schema"):
            key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                seen.add(key)
                candidates.append(payload)

    for region in search_regions:
        for match in re.finditer(r"```(?:json)?\s*\n(.*?)```", region, flags=re.IGNORECASE | re.DOTALL):
            add_candidate(match.group(1).strip())

    if not any('"schema"' in region or "'schema'" in region for region in search_regions):
        return candidates

    decoder = json.JSONDecoder()
    for region in search_regions:
        for match in re.finditer(r"\{", region):
            start = match.start()
            if "schema" not in region[start : start + 4000]:
                continue
            try:
                payload, _end = decoder.raw_decode(region[start:])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("schema"):
                key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    candidates.append(payload)
    return candidates


def _structured_patch_candidate_regions(text: str) -> list[str]:
    marker = "## Committee Outputs"
    if marker in text:
        return [text.rsplit(marker, 1)[1]]
    return [text]


def extract_function_patch_candidates(text: str) -> list[dict[str, Any]]:
    return [
        payload
        for payload in extract_structured_patch_candidates(text)
        if payload.get("schema") == FUNCTION_PATCH_SCHEMA
    ]
