from __future__ import annotations

import ast
import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


FUNCTION_PATCH_SCHEMA = "phoenix_function_patch_v1"
STRUCTURED_EDIT_SCHEMA = "phoenix_structured_edit_v1"
PATCH_ENGINE_PACKAGE_SCHEMA = "phoenix_patch_engine_package_v1"
SUPPORTED_STRUCTURED_SCHEMAS = {FUNCTION_PATCH_SCHEMA, STRUCTURED_EDIT_SCHEMA}


class PatchEngineError(ValueError):
    """Raised when a structured patch package cannot be materialized."""


def _coerce_text(value: Any, lines: Any = None) -> str:
    if isinstance(lines, list):
        return "\n".join(str(line) for line in lines)
    return "" if value is None else str(value)


def _parse_occurrence(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        occurrence = int(value)
    except (TypeError, ValueError) as exc:
        raise PatchEngineError(f"Structured edit occurrence must be an integer: {value}") from exc
    if occurrence < 1:
        raise PatchEngineError("Structured edit occurrence must be 1 or greater.")
    return occurrence


@dataclass
class FunctionPatchEdit:
    file: str
    symbol: str
    replacement: str
    kind: str = "function_replace"

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "FunctionPatchEdit":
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
    occurrence: Optional[int] = None
    kind: str = "structured_edit_json"

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "StructuredTextEdit":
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
                raise PatchEngineError(f"Structured insert edit for {edit.file} requires `insert` or `replacement` text.")
        return edit


@dataclass
class MaterializedPatch:
    ok: bool
    message: str
    diff: str = ""
    touched_files: Optional[List[str]] = None
    edits: Optional[List[Any]] = None
    package: Optional[Dict[str, Any]] = None
    verification: Optional[List[Dict[str, Any]]] = None
    strategy: str = ""
    source_schema: str = ""
    source_index: int = -1
    candidate_count: int = 0
    attempts: Optional[List[Dict[str, Any]]] = None

    def to_dict(self) -> Dict[str, Any]:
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

    def _edit_summary(self, edit: Any) -> Dict[str, Any]:
        summary = {
            "file": str(getattr(edit, "file", "")),
            "kind": str(getattr(edit, "kind", "")),
        }
        symbol = str(getattr(edit, "symbol", ""))
        operation = str(getattr(edit, "operation", ""))
        if symbol:
            summary["symbol"] = symbol
        if operation:
            summary["operation"] = operation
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

    def normalize_allowed_paths(self, allowed_paths: Optional[Iterable[str | Path]]) -> List[str]:
        if not allowed_paths:
            return []
        clean: List[str] = []
        for path in allowed_paths:
            rel = self.relative_path(path)
            if rel not in clean:
                clean.append(rel)
        return clean

    def parse_function_patch(self, payload: Dict[str, Any]) -> Tuple[List[FunctionPatchEdit], Dict[str, Any]]:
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

    def parse_structured_edit_patch(self, payload: Dict[str, Any]) -> Tuple[List[StructuredTextEdit], Dict[str, Any]]:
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

    def materialize_function_patch(
        self,
        payload: Dict[str, Any],
        *,
        allowed_paths: Optional[Iterable[str | Path]] = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_function_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: Dict[str, str] = {}
            edited: Dict[str, str] = {}
            touched: List[str] = []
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

            verification: List[Dict[str, Any]] = []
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
        payload: Dict[str, Any],
        *,
        allowed_paths: Optional[Iterable[str | Path]] = None,
    ) -> MaterializedPatch:
        try:
            edits, package = self.parse_structured_edit_patch(payload)
            allowed = set(self.normalize_allowed_paths(allowed_paths))
            originals: Dict[str, str] = {}
            edited: Dict[str, str] = {}
            touched: List[str] = []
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

            verification: List[Dict[str, Any]] = []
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

    def locate_python_symbol(self, source: str, symbol: str) -> Tuple[int, int]:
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

    def generate_diff(self, originals: Dict[str, str], edited: Dict[str, str]) -> str:
        chunks: List[str] = []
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

    def _iter_named_python_nodes(self, tree: ast.AST) -> Iterable[Tuple[str, ast.AST]]:
        def walk(body: Iterable[ast.stmt], parents: List[str]) -> Iterable[Tuple[str, ast.AST]]:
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

    def _validate_python(self, rel: str, source: str) -> Dict[str, Any]:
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
            raise PatchEngineError(f"Function patch target is not UTF-8 text: {path}") from exc

    def _diff_lines(self, text: str) -> List[str]:
        return [line + "\n" for line in text.splitlines()]

    def _normalize_fragment(self, text: str, line_ending: str) -> str:
        return str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", line_ending)

    def _replace_exact_occurrence(
        self,
        source: str,
        target: str,
        replacement: str,
        occurrence: Optional[int],
        rel: str,
    ) -> str:
        index = self._resolve_occurrence_index(source, target, occurrence, rel)
        return source[:index] + replacement + source[index + len(target) :]

    def _resolve_occurrence_index(
        self,
        source: str,
        target: str,
        occurrence: Optional[int],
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

    def _find_occurrences(self, source: str, target: str) -> List[int]:
        matches: List[int] = []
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
        payload: Dict[str, Any],
        *,
        allowed_paths: Optional[Iterable[str | Path]] = None,
    ) -> MaterializedPatch:
        schema = str(payload.get("schema") or "")
        if schema == FUNCTION_PATCH_SCHEMA:
            return self.materializer.materialize_function_patch(payload, allowed_paths=allowed_paths)
        if schema == STRUCTURED_EDIT_SCHEMA:
            return self.materializer.materialize_structured_edit_patch(payload, allowed_paths=allowed_paths)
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
        allowed_paths: Optional[Iterable[str | Path]] = None,
    ) -> MaterializedPatch:
        candidates = extract_structured_patch_candidates(text)
        attempts: List[Dict[str, Any]] = []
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


def extract_structured_patch_candidates(text: str) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    seen: set[str] = set()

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

    for match in re.finditer(r"```(?:json)?\s*\n(.*?)```", text, flags=re.IGNORECASE | re.DOTALL):
        add_candidate(match.group(1).strip())

    if "\"schema\"" not in text and "'schema'" not in text:
        return candidates

    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        start = match.start()
        if "schema" not in text[start : start + 4000]:
            continue
        try:
            payload, _end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("schema"):
            key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                seen.add(key)
                candidates.append(payload)
    return candidates


def extract_function_patch_candidates(text: str) -> List[Dict[str, Any]]:
    return [
        payload
        for payload in extract_structured_patch_candidates(text)
        if payload.get("schema") == FUNCTION_PATCH_SCHEMA
    ]
