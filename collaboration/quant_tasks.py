"""Quant architecture task card integration, four-client dispatch, and one-action handoff.

The quant task store (D:\\quant_stock\\maintenance\\architecture-v1) owns the
architecture atlas, card bodies, evidence, and revision history. Phoenix owns
project registration, approved goals, dispatch routing, execution receipts, and
handoff state. Both sides correlate by task_id without duplicating card bodies.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from .conversation_service import ConversationService
from .conversation_store import ConversationStore
from .domain import ROLES, CollaborationError, canonical_json, content_hash, text as normalize_text
from .project_adapter import (
    QUANT_ADAPTER_ID,
    QUANT_DEFAULT_PROJECT,
    _QUANT_REL_FILES,
    _no_links,
    _read_file,
    _relative,
    _sha,
)
from .redaction import redact
from .store import _id, _now
from .worker_runtime import worker_status

QUANT_CONDA_PYTHON = Path(r"C:\Users\roywa\.conda\envs\quant_stock\python.exe")
QUANT_TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,99}\Z")
MAX_SNAPSHOT_FILE_BYTES = 512 * 1024
MAX_SNAPSHOT_FILE_CHARS = 15_000
MAX_SNAPSHOT_TOTAL_CHARS = 30_000
MAX_PROMPT_CHARS = 40_000

PRIMARY_FOUR_ROUTES: tuple[dict[str, str], ...] = (
    {
        "route_id": "codex-astra-discussion",
        "display_model": "GPT 6.2 Astra",
        "client_name": "Codex",
        "requested_model": "gpt-6.2-astra",
        "v1_requirement": "复用已有执行器，验证指定模型能接单并返回结果",
    },
    {
        "route_id": "qwen-qwen4-max",
        "display_model": "Qwen 4 Max",
        "client_name": "Qwen Code",
        "requested_model": "qwen4-max",
        "v1_requirement": "复用已有执行器，用同一验收题验证",
    },
    {
        "route_id": "dsh-deepseek-flash",
        "display_model": "DeepSeek V4.1 Flash",
        "client_name": "DeepSeek Harness",
        "requested_model": "deepseek-flash",
        "v1_requirement": "核对本机 Harness 原生 CLI，按实测结果开放派发",
    },
    {
        "route_id": "antigravity-gemini-4-neon",
        "display_model": "Gemini 4 Neon",
        "client_name": "Antigravity",
        "requested_model": "gemini-4-neon",
        "v1_requirement": "核实本机受支持的外部投递与结果回收入口；缺少可验证入口时提供复制接手指令并标为人工接手",
    },
)

HANDOFF_ACTIONS = {
    "return_to_previous": {
        "label": "交还上一位补充",
        "card_status": "in_progress",
        "default_next_role": "implementer",
        "default_next_responsibility": "根据上一棒复核意见补充证据、核对定位并提交新修订",
    },
    "submit_for_review": {
        "label": "提交下一位复核",
        "card_status": "review",
        "default_next_role": "reviewer",
        "default_next_responsibility": "基于所读修订独立核对结论、文件定位依据与未决问题，并给出复核意见",
    },
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quant_project_bindings(
 binding_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL UNIQUE REFERENCES projects(project_id),
 version INTEGER NOT NULL,
 data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quant_task_links(
 link_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(project_id),
 external_task_id TEXT NOT NULL,
 phoenix_task_id TEXT NOT NULL REFERENCES tasks(task_id),
 data_json TEXT NOT NULL,
 UNIQUE(project_id, external_task_id));
CREATE TABLE IF NOT EXISTS quant_dispatches(
 dispatch_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(project_id),
 external_task_id TEXT NOT NULL,
 phoenix_task_id TEXT,
 phoenix_job_id TEXT,
 status TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS quant_dispatches_lookup ON quant_dispatches(project_id, external_task_id);
CREATE TABLE IF NOT EXISTS quant_handoffs(
 handoff_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(project_id),
 external_task_id TEXT NOT NULL,
 status TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS quant_handoffs_lookup ON quant_handoffs(project_id, external_task_id);
"""


def _error(code: str, message: str, status: int = 409, details: dict[str, Any] | None = None) -> CollaborationError:
    return CollaborationError(code, message, status, details)


def _ensure_schema(connection) -> None:
    statement = ""
    for line in _SCHEMA.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""


def _has_table(connection, name: str) -> bool:
    return bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _validate_external_task_id(task_id: str) -> str:
    value = normalize_text(task_id, "external_task_id", max_length=100)
    if not QUANT_TASK_ID_PATTERN.fullmatch(value):
        raise _error("invalid_external_task_id", "任务编号格式无效。", 422)
    return value


def _extract_json_suggestion(text: str) -> dict[str, Any] | None:
    """Extract an optional fenced JSON update suggestion returned by a model."""
    if not isinstance(text, str) or not text.strip():
        return None
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    for raw in reversed(blocks):
        try:
            parsed = json.loads(raw)
        except ValueError:
            continue
        if isinstance(parsed, dict) and any(
            key in parsed for key in ("checkpoint", "evidence", "unknowns", "next_step", "status", "actor")
        ):
            allowed = {"task_id", "expected_revision", "actor", "status", "checkpoint", "evidence", "unknowns", "next_step"}
            return redact({key: value for key, value in parsed.items() if key in allowed})
    return None


def _parse_cmd_python(cmd_path: Path) -> Path | None:
    """Read the Python executable configured in architecture-task.cmd if present."""
    try:
        raw = cmd_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    match = re.search(r'"([^"]+python\.exe)"', raw, flags=re.IGNORECASE)
    if match:
        candidate = Path(match.group(1))
        if candidate.is_file():
            return candidate
    return None


class QuantCliClient:
    """Invoke the quant architecture-v1 task store via its registered local entrypoint."""

    def __init__(self, project_root: Path, task_db_path: Path | None = None, *, python_executable: Path | None = None):
        self.project_root = Path(project_root).resolve()
        self.cmd_entry = self.project_root / "architecture-task.cmd"
        self.model_entry = self.project_root / "maintenance" / "architecture-v1" / "model.py"
        self.default_db = self.project_root / "maintenance" / "architecture-v1" / "state" / "tasks.sqlite3"
        self.task_db_path = Path(task_db_path).resolve() if task_db_path else self.default_db
        self.python_executable = (
            Path(python_executable)
            if python_executable
            else _parse_cmd_python(self.cmd_entry)
            or (QUANT_CONDA_PYTHON if QUANT_CONDA_PYTHON.is_file() else Path(sys.executable))
        )

    def _run(
        self,
        args: list[str],
        *,
        stdin_text: str | None = None,
        parse_json: bool = True,
        expected_revision: int | None = None,
        conflict_task_id: str | None = None,
    ) -> Any:
        if not self.model_entry.is_file():
            raise _error("quant_cli_unavailable", "未找到量化任务库入口 maintenance/architecture-v1/model.py。", 503)
        command = [
            str(self.python_executable),
            "-B",
            "-X",
            "utf8",
            str(self.model_entry),
            "--db",
            str(self.task_db_path),
            *args,
        ]
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            in {
                "PATH",
                "SystemRoot",
                "SYSTEMROOT",
                "WINDIR",
                "USERPROFILE",
                "HOMEDRIVE",
                "HOMEPATH",
                "APPDATA",
                "LOCALAPPDATA",
                "TEMP",
                "TMP",
                "PATHEXT",
                "COMSPEC",
            }
        }
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            completed = subprocess.run(
                command,
                input=stdin_text.encode("utf-8") if stdin_text is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.project_root,
                env=env,
                shell=False,
                timeout=25,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise _error("quant_cli_timeout", "读取或写入量化任务库超时，请刷新核对原修订。", 504) from exc
        except OSError as exc:
            raise _error("quant_cli_unavailable", "无法启动量化任务库入口程序。", 503) from exc

        stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        if completed.returncode == 0:
            if not parse_json:
                return stdout
            try:
                return json.loads(stdout)
            except ValueError as exc:
                raise _error("quant_cli_invalid_response", "量化任务库返回了无法解析的结果。", 502) from exc

        detail: dict[str, Any] = {}
        try:
            parsed_err = json.loads(stderr)
            if isinstance(parsed_err, dict):
                detail = parsed_err
        except ValueError:
            pass
        message = str(detail.get("message") or stderr or "量化任务库请求失败。")
        if completed.returncode == 3:
            current_rev = detail.get("current_revision")
            current_card = None
            if conflict_task_id:
                try:
                    current_card = self.show_card(conflict_task_id)
                    if current_rev is None:
                        current_rev = current_card.get("revision")
                except CollaborationError:
                    current_card = None
            raise _error(
                "quant_revision_conflict",
                redact(message),
                409,
                {
                    "expected_revision": expected_revision,
                    "current_revision": current_rev,
                    "current_card": current_card,
                },
            )
        if completed.returncode == 4:
            raise _error("quant_card_not_found", f"量化任务库中未找到任务卡 {detail.get('id') or ''}。", 404)
        raise _error("quant_cli_failed", redact(message), 422 if completed.returncode == 1 else 502)

    def atlas(self) -> dict[str, Any]:
        return self._run(["atlas"])

    def list_cards(self) -> list[dict[str, Any]]:
        result = self._run(["list"])
        return result if isinstance(result, list) else []

    def show_card(self, task_id: str, *, revision: int | None = None) -> dict[str, Any]:
        args = ["show", task_id]
        if revision is not None:
            args.extend(["--revision", str(revision)])
        return self._run(args)

    def handoff_markdown(self, task_id: str, *, revision: int | None = None) -> str:
        args = ["handoff", task_id]
        if revision is not None:
            args.extend(["--revision", str(revision)])
        return self._run(args, parse_json=False)

    def create_card(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._run(["create", "--file", "-"], stdin_text=json.dumps(payload, ensure_ascii=False))

    def update_card(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._run(
            ["update", task_id, "--file", "-"],
            stdin_text=json.dumps(payload, ensure_ascii=False),
            expected_revision=payload.get("expected_revision"),
            conflict_task_id=task_id,
        )


def read_quant_source_snapshots(
    project_root: Path,
    card: dict[str, Any],
    atlas: dict[str, Any],
    *,
    extra_files: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve and read bounded, line-numbered, SHA-256-verified files under D:\\quant_stock."""
    root = Path(project_root).resolve()
    atlas_nodes = {
        node["id"]: node
        for chain in atlas.get("chains", [])
        if isinstance(chain, dict)
        for node in chain.get("nodes", [])
        if isinstance(node, dict) and node.get("id")
    }
    refs = card.get("node_refs") if isinstance(card.get("node_refs"), dict) else {}
    targets: list[tuple[int, str | None, str, str | None]] = []
    seen_paths: set[str] = set()
    for node_id in card.get("node_ids") or []:
        node = refs.get(node_id) or atlas_nodes.get(node_id)
        if not isinstance(node, dict) or not isinstance(node.get("path"), str):
            continue
        rel = _relative(node["path"])
        if rel.casefold() in seen_paths:
            continue
        seen_paths.add(rel.casefold())
        # Prioritize source scripts ahead of large JSON/CSV data samples so code files stay untruncated.
        priority = 0 if node.get("kind") == "script" or rel.endswith(".py") else 1
        targets.append((priority, node_id, rel, node.get("sha256") or node.get("reviewed_sha256")))
    for item in extra_files or []:
        rel = _relative(item.replace("\\", "/"))
        if rel.casefold() in seen_paths:
            continue
        seen_paths.add(rel.casefold())
        targets.append((0, None, rel, None))
    targets.sort(key=lambda entry: entry[0])

    snapshots: list[dict[str, Any]] = []
    remaining_chars = MAX_SNAPSHOT_TOTAL_CHARS
    for _, node_id, rel, expected_sha in targets:
        abs_path = str((root / rel).resolve())
        try:
            raw = _read_file(root, rel, limit=MAX_SNAPSHOT_FILE_BYTES)
        except CollaborationError as exc:
            snapshots.append(
                {
                    "node_id": node_id,
                    "relative_path": rel,
                    "absolute_path": abs_path,
                    "available": False,
                    "error": exc.code,
                }
            )
            continue
        digest = _sha(raw)
        try:
            decoded = raw.decode("utf-8-sig")
        except UnicodeError:
            decoded = raw.decode("utf-8", errors="replace")
        clean_body = redact(decoded)
        lines = clean_body.splitlines()
        numbered_lines = [f"L{idx:04d}: {line}" for idx, line in enumerate(lines, 1)]
        joined = "\n".join(numbered_lines)
        budget = min(MAX_SNAPSHOT_FILE_CHARS, max(0, remaining_chars))
        truncated = len(joined) > budget
        excerpt = joined[:budget]
        if truncated and budget > 80:
            excerpt = excerpt.rstrip() + f"\n... [已按单次派发上限截断；完整文件共 {len(lines)} 行、{len(raw)} 字节]"
        remaining_chars = max(0, remaining_chars - len(excerpt))
        snapshots.append(
            {
                "node_id": node_id,
                "relative_path": rel,
                "absolute_path": abs_path,
                "available": True,
                "sha256": digest,
                "atlas_sha256_match": (digest == expected_sha) if expected_sha else None,
                "size_bytes": len(raw),
                "line_count": len(lines),
                "truncated": truncated,
                "numbered_content": excerpt,
            }
        )
    return snapshots


def build_quant_dispatch_prompt(
    *,
    project_root: Path,
    card: dict[str, Any],
    atlas: dict[str, Any],
    handoff_markdown: str,
    snapshots: list[dict[str, Any]],
    responsibility: str,
    instruction: str,
    dispatch_origin_cwd: str,
    managed_work_dir: str,
    route_label: str,
) -> str:
    """Build a self-contained, cross-directory grounded quant task prompt."""
    header = [
        "【Phoenix 量化任务卡受控派发】",
        f"- 项目根目录 (project_root): {project_root}",
        f"- 任务编号 (task_id): {card['id']}",
        f"- 所读修订 (read_revision): r{card['revision']}（状态：{card['status']}；最近提交者：{card['actor']}）",
        f"- 架构地图版本 (map_version): {card['map_version']}（当前 atlas：{atlas.get('version', 'unknown')}）",
        f"- 对应节点 (node_ids): {', '.join(card.get('node_ids') or [])}",
        f"- 本棒路由: {route_label}",
        f"- 本棒职责: {responsibility}",
        f"- 派发起点目录 (origin_cwd): {dispatch_origin_cwd}",
        f"- 受管执行工作区 (managed_work_dir): {managed_work_dir}",
        "- 权限边界: 只读核查并输出有定位依据的事实；不修改源码、不运行业务策略/回测、不触碰 M600 或生产发布。",
    ]
    if instruction.strip():
        header.append(f"- 本轮补充要求: {instruction.strip()}")

    file_sections = ["", "## 已核验的项目文件定位与带行号只读快照（按已登记根目录解析）"]
    for item in snapshots:
        if not item.get("available"):
            file_sections.append(
                f"\n### {item['relative_path']} (node={item.get('node_id') or '-'}) — 不可读 ({item.get('error')})"
            )
            continue
        match_note = (
            "与 atlas SHA-256 一致"
            if item.get("atlas_sha256_match") is True
            else "与 atlas SHA-256 不一致"
            if item.get("atlas_sha256_match") is False
            else "额外指定文件"
        )
        file_sections.append(
            f"\n### 文件: {item['relative_path']}\n"
            f"- 绝对路径: {item['absolute_path']}\n"
            f"- 节点: {item.get('node_id') or '额外定位文件'} | 行数: {item['line_count']} | 字节: {item['size_bytes']}\n"
            f"- SHA-256: {item['sha256']} ({match_note})\n"
            f"```text\n{item['numbered_content']}\n```"
        )

    footer = [
        "",
        "## 输出格式要求",
        f"1. 明确声明你读取的是 `{card['id']}` 的修订 `r{card['revision']}`，并针对指定文件给出精确路径、行号（如 `L0128-L0139`）与核对依据。",
        "2. 严格区分「源码/静态样本已核实事实」与「运行时未核实/未知事实」，禁止臆测或把静态结构升级为实盘/运行结论。",
        "3. 文末请附一个 ```json 代码块（包含 task_id、expected_revision、checkpoint、evidence、unknowns、next_step），便于 Phoenix 一次操作回写交接。",
    ]
    body = "\n".join(header) + "\n\n## 任务交接卡原文（architecture-task handoff）\n\n" + handoff_markdown.strip()
    body += "\n" + "\n".join(file_sections) + "\n" + "\n".join(footer)
    if len(body) > MAX_PROMPT_CHARS:
        body = body[: MAX_PROMPT_CHARS - 120] + "\n\n[上下文已按 Phoenix 讨论工作包上限截断；文件定位与元数据已完整保留]"
    return redact(body)


def build_manual_handoff_instruction(
    *,
    project_root: Path,
    task_db_path: Path,
    card: dict[str, Any],
    atlas: dict[str, Any],
    snapshots: list[dict[str, Any]],
    responsibility: str,
    instruction: str,
    target_label: str,
    actor_label: str,
) -> str:
    """Generate a ready-to-copy manual handoff instruction (e.g. for Antigravity)."""
    default_db = (project_root / "maintenance" / "architecture-v1" / "state" / "tasks.sqlite3").resolve()
    db_flag = f' --db "{task_db_path}"' if task_db_path.resolve() != default_db else ""
    read_cmd = f'{project_root}\\architecture-task.cmd{db_flag} handoff {card["id"]} --revision {card["revision"]}'
    file_lines = []
    for item in snapshots:
        sha = item.get("sha256", "未读取")
        file_lines.append(
            f"- {item.get('node_id') or '指定文件'}: `{item['relative_path']}` "
            f"(绝对路径: `{item['absolute_path']}`, SHA-256: `{sha}`)"
        )
    template = {
        "task_id": card["id"],
        "expected_revision": card["revision"],
        "actor": actor_label,
        "status": "review",
        "checkpoint": "<基于所读修订核实后的结论与定位依据>",
        "evidence": [*(card.get("evidence") or []), "<本次新增的文件路径、行号、SHA-256 或回执引用>"],
        "unknowns": card.get("unknowns") or "<尚待核实或未知项>",
        "next_step": "<下一棒应核对的具体动作>",
    }
    lines = [
        f"请以 {target_label} 身份接手以下量化架构任务卡（人工接手模式）：",
        "",
        f"- 项目根目录: `{project_root}`",
        f"- 任务编号: `{card['id']}`",
        f"- 所读修订: `r{card['revision']}`（当前状态：`{card['status']}`，上次提交者：`{card['actor']}`）",
        f"- 地图版本: `{card['map_version']}`（当前 atlas：`{atlas.get('version', 'unknown')}`）",
        f"- 对应节点: `{', '.join(card.get('node_ids') or [])}`",
        f"- 本棒职责: {responsibility}",
        *(["- 本轮补充要求: " + instruction.strip()] if instruction.strip() else []),
        "",
        "### 1. 读取准确修订命令（在任意目录均可运行）",
        "```powershell",
        read_cmd,
        "```",
        "",
        "### 2. 已登记的关联文件绝对路径",
        *(file_lines or ["- （无额外节点文件）"]),
        "",
        "### 3. 当前检查点与下一步",
        f"- 目标: {card.get('goal') or card.get('title')}",
        f"- 验收条件: {card.get('acceptance')}",
        f"- 修改边界: {card.get('boundaries') or '只读核对源码与记录，不修改业务策略或生产发布。'}",
        f"- 当前检查点: {card.get('checkpoint') or '尚未登记'}",
        f"- 下一步: {card.get('next_step')}",
        "",
        "### 4. 完成后请返回以下 JSON（可直接粘贴到 Phoenix 交接区提交）",
        "```json",
        json.dumps(template, ensure_ascii=False, indent=2),
        "```",
    ]
    return "\n".join(lines) + "\n"


class QuantTaskService:
    """Correlate Phoenix projects/dispatches/handoffs with the quant architecture task store."""

    def __init__(
        self,
        store,
        source_root: str | Path,
        *,
        allowed_project_roots: list[Path] | None = None,
        profile_loader=None,
        cli_factory=None,
    ):
        self.store = store
        self.source_root = Path(source_root).resolve()
        self.allowed_project_roots = (
            [Path(p).resolve() for p in allowed_project_roots]
            if allowed_project_roots is not None
            else [QUANT_DEFAULT_PROJECT.resolve()]
        )
        self._profile_loader = profile_loader
        self._cli_factory = cli_factory
        self._conversation_store = ConversationStore(store.project_root)
        self._conversation_service = ConversationService(self._conversation_store, self.source_root)
        if profile_loader is not None:
            self._conversation_service._profiles = lambda: list(profile_loader(self.source_root))

    def _profiles(self) -> list[dict[str, Any]]:
        if self._profile_loader is not None:
            return list(self._profile_loader(self.source_root))
        from runners.profiles import load_profiles

        return load_profiles(self.source_root)

    def _verification_files(self) -> list[Path]:
        paths = [self.store.root / "quant_route_verifications.json"]
        source_file = self.source_root / "collaboration_data" / "quant_route_verifications.json"
        if source_file.resolve() != paths[0].resolve():
            paths.append(source_file)
        return paths

    def _load_verifications(self) -> dict[str, dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        # Read source-root shared verifications first, then workspace-local overrides.
        for path in reversed(self._verification_files()):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and isinstance(data.get("routes"), dict):
                    merged.update(data["routes"])
            except (OSError, ValueError, UnicodeError):
                continue
        return merged

    def record_route_verification(
        self,
        *,
        route_id: str,
        profile_fingerprint: str,
        requested_model: str,
        actual_model: str | None,
        dispatch_id: str,
        run_id: str | None,
        job_id: str | None,
        external_task_id: str,
        read_revision: int,
        write_to_source_root: bool = False,
    ) -> dict[str, Any]:
        entry = redact(
            {
                "route_id": route_id,
                "status": "verified",
                "profile_fingerprint": profile_fingerprint,
                "requested_model": requested_model,
                "actual_model": actual_model,
                "actual_model_display": actual_model or "未确认",
                "dispatch_id": dispatch_id,
                "run_id": run_id,
                "job_id": job_id,
                "external_task_id": external_task_id,
                "read_revision": read_revision,
                "verified_at": _now(),
            }
        )
        targets = [self.store.root / "quant_route_verifications.json"]
        if write_to_source_root:
            source_target = self.source_root / "collaboration_data" / "quant_route_verifications.json"
            if source_target.resolve() != targets[0].resolve():
                targets.append(source_target)
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            existing = {"schema": "phoenix_quant_route_verifications_v1", "routes": {}}
            try:
                loaded = json.loads(target.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict) and isinstance(loaded.get("routes"), dict):
                    existing["routes"].update(loaded["routes"])
            except (OSError, ValueError, UnicodeError):
                pass
            existing["routes"][route_id] = entry
            target.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return entry

    def routes(self) -> dict[str, Any]:
        """Return the four-client capability matrix plus clearly separated alternate routes."""
        from runners.profiles import public_profile

        all_profiles = self._profiles()
        by_id = {item["profile_id"]: public_profile(item) for item in all_profiles}
        verifications = self._load_verifications()

        def describe(profile: dict[str, Any], *, primary_meta: dict[str, str] | None = None) -> dict[str, Any]:
            route_id = profile["profile_id"]
            receipt = verifications.get(route_id)
            fingerprint_matches = bool(receipt and receipt.get("profile_fingerprint") == profile.get("fingerprint"))
            is_manual = profile.get("dispatch_mode") == "manual_handoff" or profile.get("runner") == "manual_handoff"
            if is_manual:
                capability_status = "人工接手"
            elif profile.get("enabled") and fingerprint_matches and receipt.get("status") == "verified":
                capability_status = "实际完成自动派发并收回结果"
            else:
                capability_status = "未验证"
            needs_reverification = bool(receipt and not fingerprint_matches and not is_manual)
            resume_desc = {
                "phoenix_created_headless_only": "仅支持续接由 Phoenix 新建并记录 session_id 的无头会话；不接管已打开的交互窗口",
                "unsupported": "不支持自动续接原生会话",
            }.get(profile.get("resume_native_session"), "未确认")
            model_reporting_desc = {
                "reported_by_client": "客户端返回实际模型名",
                "unconfirmed_by_cli": "原生 CLI 事件未返回模型名（回执显示“未确认”）",
                "manual_report": "人工接手填报",
            }.get(profile.get("actual_model_reporting"), "未确认")
            return {
                "route_id": route_id,
                "label": profile.get("label") or route_id,
                "display_model": primary_meta["display_model"] if primary_meta else (profile.get("model") or "未配置"),
                "requested_model": profile.get("model"),
                "client_name": primary_meta["client_name"] if primary_meta else profile.get("client_name", "未知"),
                "runner": profile.get("runner"),
                "provider": profile.get("provider"),
                "route_group": "primary_four" if primary_meta else "alternate",
                "route_kind": profile.get("route_kind", "alternate_client"),
                "dispatch_mode": "manual_handoff" if is_manual else "automatic",
                "enabled": bool(profile.get("enabled")),
                "manual_handoff_supported": bool(is_manual or profile.get("manual_handoff_supported")),
                "capability_status": capability_status,
                "verification_valid": fingerprint_matches and not is_manual,
                "needs_reverification": needs_reverification,
                "verification_receipt": receipt if fingerprint_matches else None,
                "stale_verification_receipt": receipt if needs_reverification else None,
                "new_session_handoff": "优先支持（新会话读卡接手）" if not is_manual else "人工复制接手指令",
                "resume_native_session": resume_desc,
                "actual_model_reporting": model_reporting_desc,
                "blocked_reasons": list(profile.get("blocked_reasons") or []),
                "fingerprint": profile.get("fingerprint"),
                "v1_requirement": primary_meta["v1_requirement"] if primary_meta else "经其他客户端或直接 API 调用，记为另一条路线",
            }

        primary = []
        primary_ids = set()
        for meta in PRIMARY_FOUR_ROUTES:
            primary_ids.add(meta["route_id"])
            profile = by_id.get(meta["route_id"])
            if profile is None:
                profile = {
                    "profile_id": meta["route_id"],
                    "label": f"{meta['display_model']} · {meta['client_name']}",
                    "model": meta["requested_model"],
                    "client_name": meta["client_name"],
                    "runner": "unconfigured",
                    "route_kind": "native_client",
                    "dispatch_mode": "automatic",
                    "enabled": False,
                    "blocked_reasons": ["服务端未登记该路线"],
                }
            primary.append(describe(profile, primary_meta=meta))

        alternates = [
            describe(profile)
            for pid, profile in by_id.items()
            if pid not in primary_ids
        ]
        return {
            "primary_routes": primary,
            "alternate_routes": alternates,
            "worker": worker_status(self.store.project_root),
            "reverification_policy": "日常操作复用与当前指纹匹配的已验收回执；客户端、适配器或模型配置变更时仅需复验指纹失效的路线。",
        }

    def _validate_quant_root(self, project_root: str | Path) -> tuple[Path, dict[str, Any]]:
        candidate = Path(project_root).resolve()
        if not any(candidate == allowed for allowed in self.allowed_project_roots):
            raise _error(
                "unregistered_quant_root",
                "只能绑定服务端已登记的量化项目根目录（默认 D:\\quant_stock）。",
                422,
            )
        if not candidate.is_dir():
            raise _error("quant_root_unavailable", "已登记的量化项目根目录不可用。", 409)
        _no_links(candidate, candidate)
        files = {name: _read_file(candidate, rel) for name, rel in _QUANT_REL_FILES.items()}
        hashes = {name: _sha(raw) for name, raw in files.items()}
        return candidate, hashes

    def _validate_task_db_path(self, quant_root: Path, task_db_path: str | Path | None) -> Path:
        default_db = (quant_root / "maintenance" / "architecture-v1" / "state" / "tasks.sqlite3").resolve()
        if not task_db_path:
            return default_db
        candidate = Path(task_db_path)
        if not candidate.is_absolute():
            candidate = (self.store.project_root / candidate).resolve()
        else:
            candidate = candidate.resolve()
        allowed_parents = [
            self.store.project_root.resolve(),
            self.source_root.resolve(),
            quant_root.resolve(),
        ]
        if not any(candidate == default_db or candidate.is_relative_to(parent) for parent in allowed_parents):
            raise _error("unsafe_task_db_path", "隔离任务库路径必须位于 Phoenix 工作区或已登记量化项目目录内。", 422)
        if candidate.suffix.lower() not in {".sqlite3", ".sqlite", ".db"}:
            raise _error("invalid_task_db_path", "任务库路径必须是 .sqlite3 / .sqlite / .db 文件。", 422)
        return candidate

    def _cli(self, binding: dict[str, Any]) -> QuantCliClient:
        root = Path(binding["project_root"])
        db = Path(binding["task_db_path"])
        if self._cli_factory is not None:
            return self._cli_factory(root, db)
        return QuantCliClient(root, db)

    def get_binding(self, project_id: str) -> dict[str, Any] | None:
        with self.store._connection() as connection:
            self.store._read(connection, "projects", project_id)
            if not _has_table(connection, "quant_project_bindings"):
                return None
            row = connection.execute(
                "SELECT data_json FROM quant_project_bindings WHERE project_id=?", (project_id,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def _require_binding(self, project_id: str) -> dict[str, Any]:
        binding = self.get_binding(project_id)
        if binding is None:
            raise _error("quant_project_not_bound", "此 Phoenix 项目尚未登记绑定量化项目根目录。", 409)
        return binding

    def bind_project(
        self,
        project_id: str,
        *,
        project_root: str | Path = QUANT_DEFAULT_PROJECT,
        task_db_path: str | Path | None = None,
        read_only_db: bool = False,
        expected_version: int,
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        root_path, hashes = self._validate_quant_root(project_root)
        db_path = self._validate_task_db_path(root_path, task_db_path)

        def action(connection, actor, key):
            _ensure_schema(connection)
            project = self.store._read(connection, "projects", project_id)
            self.store._cas(project, expected_version)
            existing_row = connection.execute(
                "SELECT data_json FROM quant_project_bindings WHERE project_id=?", (project_id,)
            ).fetchone()
            now = _now()
            if existing_row:
                record = json.loads(existing_row[0])
                record.update(
                    project_root=str(root_path),
                    task_db_path=str(db_path),
                    read_only_db=bool(read_only_db),
                    registered_hashes=hashes,
                    version=record["version"] + 1,
                    updated_at=now,
                    updated_by=actor,
                )
                connection.execute(
                    "UPDATE quant_project_bindings SET version=?,data_json=? WHERE project_id=?",
                    (record["version"], canonical_json(record), project_id),
                )
            else:
                record = {
                    "binding_id": _id("qbind"),
                    "project_id": project_id,
                    "adapter_id": QUANT_ADAPTER_ID,
                    "project_root": str(root_path),
                    "cli_entry": str(root_path / "architecture-task.cmd"),
                    "task_db_path": str(db_path),
                    "read_only_db": bool(read_only_db),
                    "registered_hashes": hashes,
                    "version": 1,
                    "created_at": now,
                    "updated_at": now,
                    "created_by": actor,
                }
                connection.execute(
                    "INSERT INTO quant_project_bindings VALUES(?,?,?,?)",
                    (record["binding_id"], project_id, 1, canonical_json(record)),
                )
            self.store._bump(project)
            self.store._save(connection, "projects", project)
            self.store._event(
                connection,
                "quant.project_bound",
                record,
                actor,
                key,
                project_id=project_id,
                aggregate_type="project",
                version=project["version"],
            )
            return {"binding": record, "project": self.store._get_project(connection, project_id)}

        return self.store._write(
            "quant.bind_project",
            {
                "project_id": project_id,
                "project_root": str(root_path),
                "task_db_path": str(db_path),
                "read_only_db": bool(read_only_db),
                "expected_version": expected_version,
            },
            actor,
            idempotency_key,
            action,
        )

    def _sync_dispatch_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """Project live Phoenix ConversationStore job/run state onto a quant dispatch receipt."""
        projected = dict(record)
        if projected.get("dispatch_mode") == "manual_handoff":
            projected.setdefault("actual_model", None)
            projected["actual_model_display"] = projected.get("actual_model") or "未确认"
            return projected
        job_id = projected.get("phoenix_job_id")
        if not job_id:
            projected["actual_model_display"] = projected.get("actual_model") or "未确认"
            return projected
        try:
            job = self._conversation_store.get_conversation_job(job_id)
        except CollaborationError:
            projected["actual_model_display"] = projected.get("actual_model") or "未确认"
            return projected
        run = job.get("run") or {}
        session = job.get("session") or {}
        actual_model = run.get("actual_model") or session.get("actual_model")
        response_text = run.get("text") or projected.get("response_text") or ""
        status = job.get("status") or projected.get("status")
        projected.update(
            {
                "status": status,
                "phoenix_run_id": job.get("run_id") or projected.get("phoenix_run_id"),
                "native_session_id": run.get("native_session_id") or session.get("native_session_id"),
                "actual_model": actual_model,
                "actual_model_display": actual_model or "未确认",
                "usage": run.get("usage"),
                "elapsed_seconds": run.get("elapsed_seconds"),
                "executed": job.get("executed"),
                "response_text": response_text,
                "suggested_update": _extract_json_suggestion(response_text),
                "error": run.get("error") or job.get("reason") or projected.get("error") or "",
                "finished_at": job.get("finished_at") or run.get("finished_at"),
                "updated_at": job.get("updated_at") or projected.get("updated_at"),
            }
        )
        # Persist synced terminal status back to quant_dispatches and record verified route receipt.
        if status != record.get("status") or response_text != record.get("response_text") or actual_model != record.get("actual_model"):
            try:
                with self.store._connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    _ensure_schema(connection)
                    connection.execute(
                        "UPDATE quant_dispatches SET status=?,data_json=? WHERE dispatch_id=?",
                        (status, canonical_json(redact(projected)), projected["dispatch_id"]),
                    )
                    connection.commit()
            except sqlite3.Error:
                pass
        if status == "completed" and response_text.strip() and projected.get("profile_fingerprint"):
            verifications = self._load_verifications()
            existing = verifications.get(projected["route_id"])
            if not existing or existing.get("profile_fingerprint") != projected["profile_fingerprint"] or existing.get("run_id") != projected.get("phoenix_run_id"):
                self.record_route_verification(
                    route_id=projected["route_id"],
                    profile_fingerprint=projected["profile_fingerprint"],
                    requested_model=projected["requested_model"],
                    actual_model=actual_model,
                    dispatch_id=projected["dispatch_id"],
                    run_id=projected.get("phoenix_run_id"),
                    job_id=job_id,
                    external_task_id=projected["external_task_id"],
                    read_revision=projected["read_revision"],
                )
        return projected

    def list_dispatches(self, project_id: str, external_task_id: str | None = None) -> list[dict[str, Any]]:
        with self.store._connection() as connection:
            if not _has_table(connection, "quant_dispatches"):
                return []
            if external_task_id:
                rows = connection.execute(
                    "SELECT data_json FROM quant_dispatches WHERE project_id=? AND external_task_id=? ORDER BY rowid DESC",
                    (project_id, external_task_id),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT data_json FROM quant_dispatches WHERE project_id=? ORDER BY rowid DESC",
                    (project_id,),
                ).fetchall()
        return [self._sync_dispatch_record(json.loads(row[0])) for row in rows]

    def list_handoffs(self, project_id: str, external_task_id: str | None = None) -> list[dict[str, Any]]:
        with self.store._connection() as connection:
            if not _has_table(connection, "quant_handoffs"):
                return []
            if external_task_id:
                rows = connection.execute(
                    "SELECT data_json FROM quant_handoffs WHERE project_id=? AND external_task_id=? ORDER BY rowid DESC",
                    (project_id, external_task_id),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT data_json FROM quant_handoffs WHERE project_id=? ORDER BY rowid DESC",
                    (project_id,),
                ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def project_overview(self, project_id: str) -> dict[str, Any]:
        """Return project binding, live quant cards correlated with Phoenix dispatches/handoffs."""
        project = self.store.get_project(project_id)
        binding = self.get_binding(project_id)
        routes_info = self.routes()
        if binding is None:
            return {
                "project": project,
                "bound": False,
                "binding": None,
                "atlas": None,
                "cards": [],
                "routes": routes_info,
                "worker": routes_info["worker"],
            }
        cli = self._cli(binding)
        atlas = cli.atlas()
        cards = cli.list_cards()
        dispatches = self.list_dispatches(project_id)
        handoffs = self.list_handoffs(project_id)
        latest_dispatch_by_card: dict[str, dict[str, Any]] = {}
        dispatch_count_by_card: dict[str, int] = {}
        for item in dispatches:
            ext_id = item["external_task_id"]
            dispatch_count_by_card[ext_id] = dispatch_count_by_card.get(ext_id, 0) + 1
            if ext_id not in latest_dispatch_by_card:
                latest_dispatch_by_card[ext_id] = item
        latest_handoff_by_card: dict[str, dict[str, Any]] = {}
        for item in handoffs:
            ext_id = item["external_task_id"]
            if ext_id not in latest_handoff_by_card:
                latest_handoff_by_card[ext_id] = item

        correlated_cards = []
        for card in cards:
            ext_id = card["id"]
            latest_dispatch = latest_dispatch_by_card.get(ext_id)
            latest_handoff = latest_handoff_by_card.get(ext_id)
            correlated_cards.append(
                {
                    **card,
                    "phoenix_dispatch_count": dispatch_count_by_card.get(ext_id, 0),
                    "latest_dispatch": latest_dispatch,
                    "latest_handoff": latest_handoff,
                    "next_assignee": (
                        latest_dispatch.get("route_label")
                        if latest_dispatch and latest_dispatch.get("read_revision") == card["revision"]
                        else latest_handoff.get("target_route_label")
                        if latest_handoff and latest_handoff.get("saved_revision") == card["revision"]
                        else None
                    ),
                }
            )
        return {
            "project": project,
            "bound": True,
            "binding": binding,
            "atlas": {
                "version": atlas.get("version"),
                "chains": atlas.get("chains", []),
            },
            "cards": correlated_cards,
            "routes": routes_info,
            "worker": routes_info["worker"],
        }

    def card_detail(self, project_id: str, external_task_id: str, *, revision: int | None = None) -> dict[str, Any]:
        ext_id = _validate_external_task_id(external_task_id)
        project = self.store.get_project(project_id)
        binding = self._require_binding(project_id)
        cli = self._cli(binding)
        atlas = cli.atlas()
        card = cli.show_card(ext_id, revision=revision)
        handoff_md = cli.handoff_markdown(ext_id, revision=card["revision"])
        dispatches = self.list_dispatches(project_id, ext_id)
        handoffs = self.list_handoffs(project_id, ext_id)
        # Identify previous route (for 「交还上一位补充」) and suggested next route (for 「提交下一位复核」).
        previous_dispatch = dispatches[1] if len(dispatches) >= 2 else (dispatches[0] if dispatches else None)
        latest_dispatch = dispatches[0] if dispatches else None
        return {
            "project": project,
            "binding": binding,
            "atlas": atlas,
            "card": card,
            "handoff_markdown": handoff_md,
            "dispatches": dispatches,
            "handoffs": handoffs,
            "latest_dispatch": latest_dispatch,
            "previous_dispatch": previous_dispatch,
            "routes": self.routes(),
            "worker": worker_status(self.store.project_root),
        }

    def create_card(
        self,
        project_id: str,
        payload: dict[str, Any],
        *,
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        binding = self._require_binding(project_id)
        if binding.get("read_only_db"):
            raise _error("quant_db_read_only", "当前绑定为只读参照任务库，不能新建或修改正式任务卡。", 409)
        cli = self._cli(binding)
        atlas = cli.atlas()
        card_request_id = payload.get("request_id") or f"phoenix-create-{idempotency_key}"
        card_payload = {
            "request_id": card_request_id,
            "actor": normalize_text(payload.get("actor") or actor, "actor", max_length=256),
            "title": normalize_text(payload.get("title"), "title", max_length=512),
            "goal": normalize_text(payload.get("goal") or payload.get("title"), "goal", required=False, max_length=8000),
            "map_version": payload.get("map_version") or atlas["version"],
            "node_ids": list(payload.get("node_ids") or []),
            "boundaries": normalize_text(payload.get("boundaries") or "", "boundaries", required=False, max_length=8000),
            "checkpoint": normalize_text(payload.get("checkpoint") or "", "checkpoint", required=False, max_length=20000),
            "unknowns": normalize_text(payload.get("unknowns") or "", "unknowns", required=False, max_length=8000),
            "next_step": normalize_text(payload.get("next_step"), "next_step", max_length=4000),
            "acceptance": normalize_text(payload.get("acceptance"), "acceptance", max_length=4000),
            **({"evidence": list(payload["evidence"])} if payload.get("evidence") else {}),
        }
        created = cli.create_card(card_payload)
        return {"data": {"card": created, "request_id": card_request_id}, "replayed": False}

    def _ensure_correlated_phoenix_task(
        self,
        project_id: str,
        card: dict[str, Any],
        binding: dict[str, Any],
        *,
        actor: str,
        idempotency_key: str,
    ) -> str:
        with self.store._connection() as connection:
            _ensure_schema(connection)
            row = connection.execute(
                "SELECT phoenix_task_id FROM quant_task_links WHERE project_id=? AND external_task_id=?",
                (project_id, card["id"]),
            ).fetchone()
            if row:
                return row[0]
        project = self.store.get_project(project_id)
        if not project.get("approved_goal"):
            raise _error(
                "approved_goal_required",
                "请先在 Phoenix 为该项目批准目标基线，再向模型客户端派发量化任务卡。",
                409,
            )
        created = self.store.create_task(
            project_id,
            {
                "title": f"[{card['id']}] {card['title']}"[:200],
                "description": (
                    f"关联量化架构任务卡 {card['id']}（项目根目录：{binding['project_root']}）。"
                    "卡片正文与修订历史以量化任务库为准；Phoenix 仅保存目标绑定、派发与执行回执。"
                ),
            },
            actor=actor,
            idempotency_key=f"qlink-{project_id}-{card['id']}-{idempotency_key}"[:120],
        )
        phoenix_task_id = created["data"]["task"]["task_id"]
        with self.store._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _ensure_schema(connection)
            existing = connection.execute(
                "SELECT phoenix_task_id FROM quant_task_links WHERE project_id=? AND external_task_id=?",
                (project_id, card["id"]),
            ).fetchone()
            if existing:
                connection.commit()
                return existing[0]
            link = {
                "link_id": _id("qtlink"),
                "project_id": project_id,
                "external_task_id": card["id"],
                "phoenix_task_id": phoenix_task_id,
                "project_root": binding["project_root"],
                "created_at": _now(),
                "created_by": actor,
            }
            connection.execute(
                "INSERT INTO quant_task_links VALUES(?,?,?,?,?)",
                (link["link_id"], project_id, card["id"], phoenix_task_id, canonical_json(link)),
            )
            connection.commit()
        return phoenix_task_id

    def _find_profile(self, route_id: str) -> dict[str, Any]:
        profile = next((item for item in self._profiles() if item.get("profile_id") == route_id), None)
        if profile is None:
            raise _error("route_not_found", f"未找到已登记的客户端路线：{route_id}。", 404)
        return profile

    def dispatch_card(
        self,
        project_id: str,
        external_task_id: str,
        *,
        route_id: str,
        role: str = "reviewer",
        responsibility: str,
        read_revision: int | None = None,
        instruction: str = "",
        target_files: list[str] | None = None,
        dispatch_origin_cwd: str | None = None,
        session_mode: str = "new_session",
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        ext_id = _validate_external_task_id(external_task_id)
        if role not in ROLES:
            raise _error("invalid_role", "角色不受支持，请使用 planner/implementer/reviewer/acceptor。", 422)
        responsibility = normalize_text(responsibility, "responsibility", max_length=4000)
        instruction = normalize_text(instruction, "instruction", required=False, max_length=16000)
        origin_cwd = normalize_text(dispatch_origin_cwd or str(Path.cwd()), "dispatch_origin_cwd", max_length=1024)
        if session_mode not in {"new_session", "resume_phoenix_session"}:
            raise _error("invalid_session_mode", "session_mode 必须是 new_session 或 resume_phoenix_session。", 422)

        replay_req = {
            "project_id": project_id,
            "external_task_id": ext_id,
            "route_id": route_id,
            "role": role,
            "responsibility": responsibility,
            "read_revision": read_revision,
            "instruction": instruction,
            "target_files": list(target_files or []),
            "dispatch_origin_cwd": origin_cwd,
            "session_mode": session_mode,
        }
        replay = self._conversation_store.replay_command(
            "quant.dispatch_card", replay_req, actor=actor, idempotency_key=idempotency_key
        )
        if replay is not None:
            if isinstance(replay.get("data"), dict) and isinstance(replay["data"].get("dispatch"), dict):
                replay["data"]["dispatch"] = self._sync_dispatch_record(replay["data"]["dispatch"])
            return replay

        binding = self._require_binding(project_id)
        project = self.store.get_project(project_id)
        if not project.get("approved_goal"):
            raise _error("approved_goal_required", "请先批准该 Phoenix 项目的目标基线，再派发任务卡。", 409)
        profile = self._find_profile(route_id)
        cli = self._cli(binding)
        atlas = cli.atlas()
        card = cli.show_card(ext_id, revision=read_revision)
        handoff_md = cli.handoff_markdown(ext_id, revision=card["revision"])
        quant_root = Path(binding["project_root"]).resolve()
        snapshots = read_quant_source_snapshots(quant_root, card, atlas, extra_files=target_files)
        dispatch_id = _id("qdsp")
        now = _now()

        # Manual handoff route (e.g. Gemini 4 Neon + Antigravity)
        if profile.get("dispatch_mode") == "manual_handoff" or profile.get("runner") == "manual_handoff":
            manual_instruction = build_manual_handoff_instruction(
                project_root=quant_root,
                task_db_path=Path(binding["task_db_path"]),
                card=card,
                atlas=atlas,
                snapshots=snapshots,
                responsibility=responsibility,
                instruction=instruction,
                target_label=profile.get("label") or route_id,
                actor_label=f"{profile.get('model') or 'Gemini 4 Neon'} ({profile.get('client_name') or 'Antigravity'})",
            )
            record = {
                "dispatch_id": dispatch_id,
                "project_id": project_id,
                "external_task_id": ext_id,
                "read_revision": card["revision"],
                "map_version": card["map_version"],
                "node_ids": list(card.get("node_ids") or []),
                "project_root": str(quant_root),
                "task_db_path": binding["task_db_path"],
                "dispatch_origin_cwd": origin_cwd,
                "managed_work_dir": None,
                "responsibility": responsibility,
                "instruction": instruction,
                "role": role,
                "session_mode": "manual_handoff",
                "route_id": route_id,
                "route_label": profile.get("label") or route_id,
                "client_name": profile.get("client_name") or "Antigravity",
                "route_kind": profile.get("route_kind") or "manual_handoff",
                "dispatch_mode": "manual_handoff",
                "requested_model": profile.get("model"),
                "actual_model": None,
                "actual_model_display": "未确认",
                "profile_fingerprint": profile.get("fingerprint"),
                "phoenix_task_id": None,
                "phoenix_session_id": None,
                "phoenix_job_id": None,
                "phoenix_run_id": None,
                "native_session_id": None,
                "status": "manual_handoff",
                "executed": False,
                "response_text": "",
                "manual_instruction": manual_instruction,
                "blocked_reasons": list(profile.get("blocked_reasons") or []),
                "verified_files": [
                    {key: item.get(key) for key in ("node_id", "relative_path", "absolute_path", "sha256", "atlas_sha256_match", "line_count", "available")}
                    for item in snapshots
                ],
                "error": "",
                "created_at": now,
                "updated_at": now,
                "created_by": actor,
            }

            def save_manual(connection, actor_name, key):
                _ensure_schema(connection)
                connection.execute(
                    "INSERT INTO quant_dispatches VALUES(?,?,?,?,?,?,?)",
                    (dispatch_id, project_id, ext_id, None, None, "manual_handoff", canonical_json(redact(record))),
                )
                self.store._event(
                    connection,
                    "quant.manual_handoff_prepared",
                    {"dispatch_id": dispatch_id, "external_task_id": ext_id, "read_revision": card["revision"], "route_id": route_id},
                    actor_name,
                    key,
                    project_id=project_id,
                    aggregate_type="project",
                    version=project["version"],
                )
                return {"dispatch": record, "card": card}

            return self.store._write("quant.dispatch_card", replay_req, actor, idempotency_key, save_manual)

        # Automatic native or alternate route via Phoenix's managed ConversationService & Worker
        if not profile.get("enabled"):
            raise _error(
                "route_unavailable",
                f"路线 {profile.get('label') or route_id} 当前不可自动派发：{'；'.join(profile.get('blocked_reasons') or ['未通过离线核验'])}",
                409,
                {"route_id": route_id, "blocked_reasons": profile.get("blocked_reasons", [])},
            )
        if role not in profile.get("roles", []):
            role = profile["roles"][0]
        phoenix_task_id = self._ensure_correlated_phoenix_task(
            project_id, card, binding, actor=actor, idempotency_key=idempotency_key
        )
        conversation = self._conversation_store.get_conversation(phoenix_task_id)
        active_for_role = [
            item for item in conversation["sessions"] if item["role"] == role and item["state"] != "replaced"
        ]
        # Prefer a fresh session reading the exact card revision on every turn unless explicitly resuming.
        can_resume = (
            session_mode == "resume_phoenix_session"
            and active_for_role
            and active_for_role[-1]["state"] == "active"
            and active_for_role[-1]["profile_id"] == route_id
            and active_for_role[-1].get("fingerprint") == profile.get("fingerprint")
            and bool(active_for_role[-1].get("native_session_id"))
        )
        if can_resume:
            session = active_for_role[-1]
        elif active_for_role:
            previous_session = active_for_role[-1]
            # Check if previous session has an active turn in flight.
            if any(job["session_id"] == previous_session["session_id"] and job.get("active") for job in conversation["jobs"]):
                raise _error(
                    "role_turn_in_flight",
                    "该任务当前角色仍有在途或待核查的执行轮次，请先等待结束或核查后再派发新棒。",
                    409,
                )
            replaced = self._conversation_service.recover(
                phoenix_task_id,
                previous_session["session_id"],
                route_id,
                reason=f"新会话读卡接手 {ext_id} r{card['revision']}（{profile.get('label') or route_id}）",
                expected_version=self.store.get_task(phoenix_task_id)["version"],
                actor=actor,
                idempotency_key=f"qrec-{idempotency_key}"[:120],
            )
            session = replaced["data"]["session"]
        else:
            created_session = self._conversation_service.create_session(
                phoenix_task_id,
                role,
                route_id,
                expected_version=self.store.get_task(phoenix_task_id)["version"],
                actor=actor,
                idempotency_key=f"qses-{idempotency_key}"[:120],
            )
            session = created_session["data"]["session"]

        managed_work_dir = str((self.store.root / "agent_workspaces" / session["session_id"]).resolve())
        prompt = build_quant_dispatch_prompt(
            project_root=quant_root,
            card=card,
            atlas=atlas,
            handoff_markdown=handoff_md,
            snapshots=snapshots,
            responsibility=responsibility,
            instruction=instruction,
            dispatch_origin_cwd=origin_cwd,
            managed_work_dir=managed_work_dir,
            route_label=profile.get("label") or route_id,
        )
        sent = self._conversation_service.send(
            phoenix_task_id,
            session["session_id"],
            prompt,
            expected_version=self.store.get_task(phoenix_task_id)["version"],
            actor=actor,
            idempotency_key=f"qmsg-{idempotency_key}"[:120],
        )
        job = sent["data"]["job"]
        record = {
            "dispatch_id": dispatch_id,
            "project_id": project_id,
            "external_task_id": ext_id,
            "read_revision": card["revision"],
            "map_version": card["map_version"],
            "node_ids": list(card.get("node_ids") or []),
            "project_root": str(quant_root),
            "task_db_path": binding["task_db_path"],
            "dispatch_origin_cwd": origin_cwd,
            "managed_work_dir": managed_work_dir,
            "responsibility": responsibility,
            "instruction": instruction,
            "role": role,
            "session_mode": "resume_phoenix_session" if can_resume else "new_session",
            "route_id": route_id,
            "route_label": profile.get("label") or route_id,
            "client_name": profile.get("client_name") or profile.get("runner"),
            "route_kind": profile.get("route_kind") or "native_client",
            "dispatch_mode": "automatic",
            "requested_model": profile.get("model"),
            "actual_model": None,
            "actual_model_display": "未确认",
            "profile_fingerprint": profile.get("fingerprint"),
            "phoenix_task_id": phoenix_task_id,
            "phoenix_session_id": session["session_id"],
            "phoenix_job_id": job["job_id"],
            "phoenix_run_id": job.get("run_id"),
            "native_session_id": session.get("native_session_id"),
            "status": job["status"],
            "executed": job.get("executed", False),
            "response_text": "",
            "suggested_update": None,
            "manual_instruction": None,
            "verified_files": [
                {key: item.get(key) for key in ("node_id", "relative_path", "absolute_path", "sha256", "atlas_sha256_match", "line_count", "available")}
                for item in snapshots
            ],
            "error": "",
            "created_at": now,
            "updated_at": now,
            "created_by": actor,
        }

        def save_dispatch(connection, actor_name, key):
            _ensure_schema(connection)
            connection.execute(
                "INSERT INTO quant_dispatches VALUES(?,?,?,?,?,?,?)",
                (
                    dispatch_id,
                    project_id,
                    ext_id,
                    phoenix_task_id,
                    job["job_id"],
                    job["status"],
                    canonical_json(redact(record)),
                ),
            )
            self.store._event(
                connection,
                "quant.card_dispatched",
                {
                    "dispatch_id": dispatch_id,
                    "external_task_id": ext_id,
                    "read_revision": card["revision"],
                    "route_id": route_id,
                    "requested_model": profile.get("model"),
                    "phoenix_job_id": job["job_id"],
                    "dispatch_origin_cwd": origin_cwd,
                    "project_root": str(quant_root),
                },
                actor_name,
                key,
                project_id=project_id,
                task_id=phoenix_task_id,
                version=self.store._read(connection, "tasks", phoenix_task_id)["version"],
            )
            return {"dispatch": record, "card": card, "job": job}

        return self.store._write("quant.dispatch_card", replay_req, actor, idempotency_key, save_dispatch)

    def handoff_card(
        self,
        project_id: str,
        external_task_id: str,
        *,
        action: str,
        expected_revision: int,
        card_actor: str,
        checkpoint: str,
        evidence: list[str] | None = None,
        unknowns: str = "",
        next_step: str,
        target_route_id: str | None = None,
        next_role: str | None = None,
        next_responsibility: str | None = None,
        next_instruction: str = "",
        target_files: list[str] | None = None,
        source_dispatch_id: str | None = None,
        card_request_id: str | None = None,
        dispatch_origin_cwd: str | None = None,
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """One-action handoff: save card revision with enforced status, then dispatch next turn."""
        ext_id = _validate_external_task_id(external_task_id)
        if action not in HANDOFF_ACTIONS:
            raise _error("invalid_handoff_action", "仅支持 return_to_previous（交还上一位补充）或 submit_for_review（提交下一位复核）。", 422)
        if type(expected_revision) is not int or expected_revision < 1:
            raise _error("invalid_revision", "expected_revision 必须是所读修订的正整数版本号。", 422)
        card_actor = normalize_text(card_actor, "card_actor", max_length=256)
        checkpoint = normalize_text(checkpoint, "checkpoint", max_length=40000)
        next_step = normalize_text(next_step, "next_step", max_length=4000)
        unknowns = normalize_text(unknowns, "unknowns", required=False, max_length=8000)
        clean_evidence = [normalize_text(item, "evidence", max_length=4000) for item in (evidence or []) if str(item).strip()]
        action_spec = HANDOFF_ACTIONS[action]
        enforced_status = action_spec["card_status"]
        resolved_next_role = next_role or action_spec["default_next_role"]
        resolved_responsibility = normalize_text(
            next_responsibility or action_spec["default_next_responsibility"], "next_responsibility", max_length=4000
        )
        resolved_request_id = normalize_text(
            card_request_id or f"phoenix-handoff-{idempotency_key}", "card_request_id", max_length=256
        )

        replay_req = {
            "project_id": project_id,
            "external_task_id": ext_id,
            "action": action,
            "expected_revision": expected_revision,
            "card_actor": card_actor,
            "checkpoint": checkpoint,
            "evidence": clean_evidence,
            "unknowns": unknowns,
            "next_step": next_step,
            "target_route_id": target_route_id,
            "next_role": resolved_next_role,
            "next_responsibility": resolved_responsibility,
            "next_instruction": next_instruction,
            "target_files": list(target_files or []),
            "source_dispatch_id": source_dispatch_id,
            "card_request_id": resolved_request_id,
        }
        replay = self._conversation_store.replay_command(
            "quant.handoff_card", replay_req, actor=actor, idempotency_key=idempotency_key
        )
        if replay is not None:
            return replay

        binding = self._require_binding(project_id)
        if binding.get("read_only_db"):
            raise _error("quant_db_read_only", "当前项目绑定的是只读参照库（例如正式任务库），不能执行回写交接。", 409)
        project = self.store.get_project(project_id)
        cli = self._cli(binding)

        # Step A: Save card update to quant task store with strict revision check & idempotent request_id.
        quant_payload: dict[str, Any] = {
            "task_id": ext_id,
            "actor": card_actor,
            "request_id": resolved_request_id,
            "expected_revision": expected_revision,
            "status": enforced_status,
            "checkpoint": checkpoint,
            "unknowns": unknowns,
            "next_step": next_step,
        }
        if evidence is not None:
            quant_payload["evidence"] = clean_evidence
        saved_card = cli.update_card(ext_id, quant_payload)
        if saved_card.get("status") != enforced_status:
            raise _error(
                "quant_status_mismatch",
                f"任务卡回执状态为 {saved_card.get('status')}，与交接要求的 {enforced_status} 不一致，未确认交接成功。",
                502,
            )

        # Step B: Dispatch next turn if target_route_id is specified; keep Step A receipt even if Step B fails!
        handoff_id = _id("qhof")
        now = _now()
        target_label = None
        if target_route_id:
            found_profile = next((item for item in self._profiles() if item.get("profile_id") == target_route_id), None)
            target_label = found_profile.get("label") if found_profile else target_route_id

        dispatch_record: dict[str, Any] | None = None
        dispatch_status = "not_requested"
        dispatch_error = ""
        dispatch_error_code = ""
        handoff_status = "completed"
        can_retry_dispatch_only = False

        if target_route_id:
            try:
                dispatched = self.dispatch_card(
                    project_id,
                    ext_id,
                    route_id=target_route_id,
                    role=resolved_next_role,
                    responsibility=resolved_responsibility,
                    read_revision=saved_card["revision"],
                    instruction=next_instruction,
                    target_files=target_files,
                    dispatch_origin_cwd=dispatch_origin_cwd,
                    session_mode="new_session",
                    actor=actor,
                    idempotency_key=f"qhof-dsp-{idempotency_key}"[:120],
                )
                dispatch_record = dispatched["data"]["dispatch"]
                dispatch_status = dispatch_record["status"]
                handoff_status = (
                    "manual_handoff_ready" if dispatch_record.get("dispatch_mode") == "manual_handoff" else "completed"
                )
            except (CollaborationError, ValueError, OSError) as exc:
                dispatch_status = "dispatch_failed"
                dispatch_error = redact(getattr(exc, "message", str(exc)))
                dispatch_error_code = getattr(exc, "code", "dispatch_failed")
                handoff_status = "saved_dispatch_failed"
                can_retry_dispatch_only = True

        handoff_record = {
            "handoff_id": handoff_id,
            "project_id": project_id,
            "external_task_id": ext_id,
            "action": action,
            "action_label": action_spec["label"],
            "expected_revision": expected_revision,
            "card_saved": True,
            "saved_revision": saved_card["revision"],
            "saved_status": saved_card["status"],
            "saved_actor": saved_card["actor"],
            "card_request_id": resolved_request_id,
            "source_dispatch_id": source_dispatch_id,
            "target_route_id": target_route_id,
            "target_route_label": target_label,
            "next_role": resolved_next_role,
            "next_responsibility": resolved_responsibility,
            "next_instruction": next_instruction,
            "target_files": list(target_files or []),
            "dispatch_origin_cwd": dispatch_origin_cwd or str(Path.cwd()),
            "dispatch_id": dispatch_record["dispatch_id"] if dispatch_record else None,
            "dispatch_status": dispatch_status,
            "dispatch_error": dispatch_error,
            "dispatch_error_code": dispatch_error_code,
            "dispatch_retry_count": 0,
            "handoff_status": handoff_status,
            "can_retry_dispatch_only": can_retry_dispatch_only,
            "created_at": now,
            "updated_at": now,
            "created_by": actor,
        }

        def save_handoff(connection, actor_name, key):
            _ensure_schema(connection)
            connection.execute(
                "INSERT INTO quant_handoffs VALUES(?,?,?,?,?)",
                (handoff_id, project_id, ext_id, handoff_status, canonical_json(redact(handoff_record))),
            )
            self.store._event(
                connection,
                "quant.card_handoff",
                {
                    "handoff_id": handoff_id,
                    "external_task_id": ext_id,
                    "action": action,
                    "saved_revision": saved_card["revision"],
                    "saved_status": saved_card["status"],
                    "card_request_id": resolved_request_id,
                    "handoff_status": handoff_status,
                    "dispatch_id": handoff_record["dispatch_id"],
                    "dispatch_error": dispatch_error,
                },
                actor_name,
                key,
                project_id=project_id,
                aggregate_type="project",
                version=project["version"],
            )
            return {"handoff": handoff_record, "card": saved_card, "dispatch": dispatch_record}

        return self.store._write("quant.handoff_card", replay_req, actor, idempotency_key, save_handoff)

    def retry_handoff_dispatch(
        self,
        project_id: str,
        handoff_id: str,
        *,
        override_route_id: str | None = None,
        dispatch_origin_cwd: str | None = None,
        actor: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Retry ONLY the dispatch step for an already-saved card revision; never re-save the card."""
        replay_req = {
            "project_id": project_id,
            "handoff_id": handoff_id,
            "override_route_id": override_route_id,
            "dispatch_origin_cwd": dispatch_origin_cwd,
        }
        replay = self._conversation_store.replay_command(
            "quant.retry_handoff_dispatch", replay_req, actor=actor, idempotency_key=idempotency_key
        )
        if replay is not None:
            return replay

        with self.store._connection() as connection:
            if not _has_table(connection, "quant_handoffs"):
                raise _error("quant_handoff_not_found", "未找到该交接记录。", 404)
            row = connection.execute(
                "SELECT data_json FROM quant_handoffs WHERE handoff_id=? AND project_id=?",
                (handoff_id, project_id),
            ).fetchone()
            if not row:
                raise _error("quant_handoff_not_found", "未找到该交接记录。", 404)
            handoff = json.loads(row[0])

        if not handoff.get("card_saved"):
            raise _error("card_not_saved", "该交接尚未保存任务卡修订，请重新提交交接。", 409)
        if handoff.get("handoff_status") != "saved_dispatch_failed":
            raise _error("dispatch_retry_not_needed", "该交接的派发已成功或无需重试派发。", 409)

        route_id = override_route_id or handoff.get("target_route_id")
        if not route_id:
            raise _error("route_required", "请选择要重试派发的客户端路线。", 422)

        dispatched = self.dispatch_card(
            project_id,
            handoff["external_task_id"],
            route_id=route_id,
            role=handoff.get("next_role") or "reviewer",
            responsibility=handoff.get("next_responsibility") or "继续接手已保存修订",
            read_revision=handoff["saved_revision"],
            instruction=handoff.get("next_instruction") or "",
            target_files=handoff.get("target_files") or [],
            dispatch_origin_cwd=dispatch_origin_cwd or handoff.get("dispatch_origin_cwd"),
            session_mode="new_session",
            actor=actor,
            idempotency_key=f"qretry-{idempotency_key}"[:120],
        )
        dispatch_record = dispatched["data"]["dispatch"]
        now = _now()
        updated_handoff = {
            **handoff,
            "target_route_id": route_id,
            "target_route_label": dispatch_record.get("route_label") or route_id,
            "dispatch_id": dispatch_record["dispatch_id"],
            "dispatch_status": dispatch_record["status"],
            "dispatch_error": "",
            "dispatch_error_code": "",
            "dispatch_retry_count": int(handoff.get("dispatch_retry_count", 0)) + 1,
            "handoff_status": (
                "manual_handoff_ready" if dispatch_record.get("dispatch_mode") == "manual_handoff" else "completed"
            ),
            "can_retry_dispatch_only": False,
            "updated_at": now,
        }
        project = self.store.get_project(project_id)

        def save_retry(connection, actor_name, key):
            _ensure_schema(connection)
            connection.execute(
                "UPDATE quant_handoffs SET status=?,data_json=? WHERE handoff_id=?",
                (updated_handoff["handoff_status"], canonical_json(redact(updated_handoff)), handoff_id),
            )
            self.store._event(
                connection,
                "quant.handoff_dispatch_retried",
                {
                    "handoff_id": handoff_id,
                    "external_task_id": handoff["external_task_id"],
                    "saved_revision": handoff["saved_revision"],
                    "route_id": route_id,
                    "dispatch_id": dispatch_record["dispatch_id"],
                },
                actor_name,
                key,
                project_id=project_id,
                aggregate_type="project",
                version=project["version"],
            )
            return {"handoff": updated_handoff, "dispatch": dispatch_record, "card": dispatched["data"]["card"]}

        return self.store._write("quant.retry_handoff_dispatch", replay_req, actor, idempotency_key, save_retry)
