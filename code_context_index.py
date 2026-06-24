from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PYTHON_SUFFIXES = {".py", ".pyw"}
DEFAULT_STOPWORDS = {
    "about",
    "after",
    "again",
    "against",
    "with",
    "without",
    "from",
    "that",
    "this",
    "these",
    "those",
    "task",
    "plan",
    "patch",
    "code",
    "file",
    "script",
    "python",
    "model",
    "review",
    "分析",
    "评估",
    "修改",
    "优化",
    "脚本",
    "代码",
    "任务",
    "计划",
    "模型",
    "缓存",
    "性能",
}


@dataclass(frozen=True)
class CodeSymbol:
    file_path: str
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    parent: str
    calls: list[str]
    doc: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "kind": self.kind,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "parent": self.parent,
            "calls": list(self.calls),
            "doc": self.doc,
        }


@dataclass(frozen=True)
class CodeSnippet:
    file_path: str
    symbol: str
    kind: str
    start_line: int
    end_line: int
    reason: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "symbol": self.symbol,
            "kind": self.kind,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "reason": self.reason,
            "text": self.text,
        }


@dataclass(frozen=True)
class CodeContextPack:
    query_terms: list[str]
    symbols: list[CodeSymbol]
    snippets: list[CodeSnippet]
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_terms": list(self.query_terms),
            "symbols": [symbol.to_dict() for symbol in self.symbols],
            "snippets": [snippet.to_dict() for snippet in self.snippets],
            "notes": list(self.notes),
        }

    def to_markdown(self) -> str:
        if not self.snippets and not self.symbols and not self.notes:
            return ""
        lines = ["## Code Index Context", ""]
        if self.query_terms:
            lines.append("Query terms: " + ", ".join(self.query_terms[:24]))
            lines.append("")
        if self.notes:
            lines.append("Notes:")
            lines.extend(f"- {note}" for note in self.notes)
            lines.append("")
        if self.symbols:
            lines.append("Related symbols:")
            for symbol in self.symbols[:24]:
                calls = ", ".join(symbol.calls[:8])
                suffix = f"; calls: {calls}" if calls else ""
                lines.append(
                    f"- {symbol.qualified_name} ({symbol.kind}) "
                    f"`{symbol.file_path}:{symbol.start_line}-{symbol.end_line}`{suffix}"
                )
            lines.append("")
        for index, snippet in enumerate(self.snippets, start=1):
            lines.extend(
                [
                    f"### Snippet {index}: {snippet.symbol}",
                    f"- File: `{snippet.file_path}`",
                    f"- Lines: {snippet.start_line}-{snippet.end_line}",
                    f"- Reason: {snippet.reason}",
                    "```python",
                    snippet.text.rstrip(),
                    "```",
                    "",
                ]
            )
        return "\n".join(lines).rstrip()


def build_code_context_pack(
    files: Iterable[str | Path],
    query: str = "",
    *,
    max_snippets: int = 12,
    context_radius: int = 8,
    max_symbols: int = 80,
) -> CodeContextPack:
    paths = [Path(path).expanduser() for path in files]
    notes: list[str] = []
    symbols: list[CodeSymbol] = []
    source_by_file: dict[str, str] = {}
    for path in paths:
        if path.suffix.lower() not in PYTHON_SUFFIXES:
            continue
        if not path.exists() or not path.is_file():
            notes.append(f"Skipped missing Python file: {path}")
            continue
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            notes.append(f"Could not read {path}: {exc}")
            continue
        source_by_file[str(path)] = source
        symbols.extend(index_python_symbols(path, source))
    terms = extract_query_terms(query)
    ranked = rank_symbols(symbols, terms, query)
    selected = expand_related_symbols(ranked, symbols, limit=max_symbols)
    snippets = snippets_for_symbols(selected, source_by_file, max_snippets=max_snippets, radius=context_radius)
    if symbols and not selected:
        notes.append(
            "No query-specific symbols were matched; code index summary is available but no snippets were selected."
        )
    return CodeContextPack(query_terms=terms, symbols=selected, snippets=snippets, notes=notes)


def index_python_symbols(path: str | Path, source: str) -> list[CodeSymbol]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    path_text = str(Path(path))
    visitor = _SymbolVisitor(path_text)
    visitor.visit(tree)
    return visitor.symbols


def extract_query_terms(query: str, *, min_length: int = 3) -> list[str]:
    raw_terms = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]{2,}", query or "")
    terms: list[str] = []
    seen: set[str] = set()
    for raw in raw_terms:
        term = raw.strip()
        lower = term.lower()
        if len(term) < min_length and not re.search(r"[\u4e00-\u9fff]", term):
            continue
        if lower in DEFAULT_STOPWORDS:
            continue
        if lower in seen:
            continue
        seen.add(lower)
        terms.append(term)
    return terms


def rank_symbols(symbols: Sequence[CodeSymbol], terms: Sequence[str], query: str = "") -> list[CodeSymbol]:
    scored: list[tuple[int, int, CodeSymbol]] = []
    query_lower = (query or "").lower()
    for order, symbol in enumerate(symbols):
        haystack = " ".join(
            [
                symbol.name,
                symbol.qualified_name,
                symbol.kind,
                symbol.parent,
                symbol.doc,
                " ".join(symbol.calls),
            ]
        ).lower()
        score = 0
        for term in terms:
            lower = term.lower()
            if lower == symbol.name.lower() or lower == symbol.qualified_name.lower():
                score += 10
            elif lower in symbol.name.lower() or lower in symbol.qualified_name.lower():
                score += 7
            elif lower in haystack:
                score += 3
        if symbol.name and symbol.name.lower() in query_lower:
            score += 8
        if symbol.kind == "class":
            score += 1
        if score:
            scored.append((score, -order, symbol))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored]


def expand_related_symbols(
    ranked: Sequence[CodeSymbol],
    all_symbols: Sequence[CodeSymbol],
    *,
    limit: int = 80,
) -> list[CodeSymbol]:
    by_name: dict[str, list[CodeSymbol]] = {}
    callers: dict[str, list[CodeSymbol]] = {}
    for symbol in all_symbols:
        by_name.setdefault(symbol.name, []).append(symbol)
        by_name.setdefault(symbol.qualified_name, []).append(symbol)
    for symbol in all_symbols:
        for call in symbol.calls:
            callers.setdefault(call, []).append(symbol)
    selected: list[CodeSymbol] = []
    seen: set[tuple[str, str]] = set()

    def add(symbol: CodeSymbol) -> None:
        key = (symbol.file_path, symbol.qualified_name)
        if key in seen or len(selected) >= limit:
            return
        seen.add(key)
        selected.append(symbol)

    for symbol in ranked:
        add(symbol)
        for callee in symbol.calls[:8]:
            for target in by_name.get(callee, [])[:3]:
                add(target)
        for caller in callers.get(symbol.name, [])[:4]:
            add(caller)
        if len(selected) >= limit:
            break
    return selected


def snippets_for_symbols(
    symbols: Sequence[CodeSymbol],
    source_by_file: dict[str, str],
    *,
    max_snippets: int = 12,
    radius: int = 8,
) -> list[CodeSnippet]:
    snippets: list[CodeSnippet] = []
    seen_ranges: set[tuple[str, int, int]] = set()
    for symbol in symbols:
        source = source_by_file.get(symbol.file_path)
        if not source:
            continue
        lines = source.splitlines()
        start = max(1, symbol.start_line - radius)
        end = min(len(lines), symbol.end_line + radius)
        key = (symbol.file_path, start, end)
        if key in seen_ranges:
            continue
        seen_ranges.add(key)
        numbered = []
        for line_no in range(start, end + 1):
            numbered.append(f"{line_no:>5}: {lines[line_no - 1]}")
        snippets.append(
            CodeSnippet(
                file_path=symbol.file_path,
                symbol=symbol.qualified_name,
                kind=symbol.kind,
                start_line=start,
                end_line=end,
                reason="query match or call-graph neighbor",
                text="\n".join(numbered),
            )
        )
        if len(snippets) >= max_snippets:
            break
    return snippets


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(self, file_path: str) -> None:
        self.file_path = file_path
        self.parents: list[str] = []
        self.symbols: list[CodeSymbol] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        self._record(node, "class")
        self.parents.append(node.name)
        self.generic_visit(node)
        self.parents.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        self._record(node, "function")
        self.parents.append(node.name)
        self.generic_visit(node)
        self.parents.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        self._record(node, "async_function")
        self.parents.append(node.name)
        self.generic_visit(node)
        self.parents.pop()

    def _record(self, node: ast.AST, kind: str) -> None:
        name = getattr(node, "name", "")
        parent = ".".join(self.parents)
        qualified = ".".join([*self.parents, name]) if self.parents else name
        calls = _called_names(node)
        doc = ast.get_docstring(node) or ""
        if "\n" in doc:
            doc = doc.splitlines()[0].strip()
        self.symbols.append(
            CodeSymbol(
                file_path=self.file_path,
                name=name,
                qualified_name=qualified,
                kind=kind,
                start_line=int(getattr(node, "lineno", 1)),
                end_line=int(getattr(node, "end_lineno", getattr(node, "lineno", 1))),
                parent=parent,
                calls=calls,
                doc=doc[:240],
            )
        )


def _called_names(node: ast.AST) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        name = _call_name(child.func)
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""
