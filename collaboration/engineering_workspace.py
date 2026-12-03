"""Managed, recoverable sample workspaces; arbitrary project execution is disabled."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from model_committee_patch import ControlledPatchWorkflow, native_io_path
from model_committee_patch_engine import PatchEngineRouter

from .recovery_guard import map_recovery_path

ADAPTER_ID = "recoverable_sample_v1"
SAMPLE_FILES = ("strategy.py", "test_strategy.py", "run_checks.py", "data.json", "config.json", "README.md")
ALLOWED_PATHS = ("strategy.py",)
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
DELIVERY_BUNDLE_FIELDS = (
    "delivery_id",
    "task_id",
    "parent_delivery_id",
    "baseline_commit",
    "tree_hash",
    "manifest_hash",
    "code_hash",
    "data_hash",
    "config_hash",
    "environment_hash",
    "command_registry_hash",
    "approval_binding",
    "patch_sha256",
)


def delivery_bundle_hash(delivery: dict) -> str:
    return digest({key: delivery.get(key) for key in DELIVERY_BUNDLE_FIELDS})


def command_registry_hash() -> str:
    return digest(
        {
            name: [str(Path(sys.executable).resolve()), "-I", "-B", "run_checks.py", name, "<strategy_sha256>"]
            for name in ("unit_tests_v1", "synthetic_backtest_v1")
        }
    )


def environment_hash() -> str:
    return digest(
        {
            "python_executable_sha256": file_hash(Path(sys.executable)),
            "python_version": sys.version,
            "platform": sys.platform,
            "adapter_id": ADAPTER_ID,
            "credentials_inherited": False,
        }
    )


class EngineeringError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def file_hash(path: Path) -> str:
    value = hashlib.sha256()
    with native_io_path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            value.update(chunk)
    return value.hexdigest()


def workspace_id_for(task_id: str) -> str:
    if not isinstance(task_id, str) or not IDENTIFIER.fullmatch(task_id):
        raise EngineeringError("invalid_task_id", "任务标识无效。")
    return "ews_" + hashlib.sha256(task_id.encode()).hexdigest()[:24]


def is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def validate_pure_strategy(source: str) -> None:
    """A narrow sample language, not a general Python or OS isolation boundary."""
    if len(source.encode("utf-8")) > 32768:
        raise EngineeringError("strategy_restricted", "样例纯函数超过大小限制。")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise EngineeringError("strategy_restricted", "样例策略语法无效。") from exc
    body = list(tree.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body.pop(0)
    if len(body) != 1 or not isinstance(body[0], ast.FunctionDef) or body[0].name != "positions":
        raise EngineeringError("strategy_restricted", "只能修改 positions(prices) 单一纯函数。")
    function = body[0]
    args = function.args
    if (
        [arg.arg for arg in args.args] != ["prices"]
        or args.posonlyargs
        or args.kwonlyargs
        or args.vararg
        or args.kwarg
        or args.defaults
        or args.kw_defaults
        or function.decorator_list
        or function.returns
        or any(arg.annotation for arg in args.args)
    ):
        raise EngineeringError("strategy_restricted", "纯函数签名必须是 positions(prices)。")
    allowed = (
        ast.Module,
        ast.FunctionDef,
        ast.arguments,
        ast.arg,
        ast.Expr,
        ast.Constant,
        ast.Assign,
        ast.AugAssign,
        ast.For,
        ast.If,
        ast.Return,
        ast.Name,
        ast.Load,
        ast.Store,
        ast.List,
        ast.Tuple,
        ast.Subscript,
        ast.Slice,
        ast.Call,
        ast.BinOp,
        ast.UnaryOp,
        ast.BoolOp,
        ast.Compare,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.FloorDiv,
        ast.Mod,
        ast.UAdd,
        ast.USub,
        ast.Not,
        ast.And,
        ast.Or,
        ast.Eq,
        ast.NotEq,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
        ast.IfExp,
        ast.Pass,
    )
    builtins = {"len", "range", "sum", "abs", "min", "max"}
    docstrings = {
        id(node.value)
        for node in (tree.body[:1] + function.body[:1])
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    }
    nodes = list(ast.walk(tree))
    if len(nodes) > 800:
        raise EngineeringError("strategy_restricted", "纯函数复杂度超过本阶段限制。")
    for node in nodes:
        if not isinstance(node, allowed):
            raise EngineeringError("strategy_restricted", f"样例不允许语法 {type(node).__name__}。")
        if isinstance(node, ast.FunctionDef) and node is not function:
            raise EngineeringError("strategy_restricted", "样例不允许嵌套函数。")
        if isinstance(node, ast.Constant) and not (
            type(node.value) in (int, float, bool, type(None)) or id(node) in docstrings
        ):
            raise EngineeringError("strategy_restricted", "纯函数只能使用数值常量和说明文档。")
        if isinstance(node, ast.Name) and (
            node.id.startswith("_") or node.id in {"eval", "exec", "open", "globals", "locals"}
        ):
            raise EngineeringError("strategy_restricted", "纯函数包含不允许的名称。")
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id in builtins | {"positions"}:
            raise EngineeringError("strategy_restricted", "不能覆盖受控函数名称。")
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name) or node.func.id not in builtins or node.keywords
        ):
            raise EngineeringError("strategy_restricted", "纯函数只允许 len/range/sum/abs/min/max 调用。")


class EngineeringWorkspace:
    adapter_id = ADAPTER_ID
    allowed_paths = ALLOWED_PATHS
    files = SAMPLE_FILES
    code_path = "strategy.py"
    validate_source = staticmethod(validate_pure_strategy)
    environment_hash = staticmethod(environment_hash)
    command_registry_hash = staticmethod(command_registry_hash)

    def __init__(self, data_root: str | Path, source_root: str | Path, *, command_runner=None):
        self.source_root = Path(source_root).resolve()
        self.data_root = Path(data_root).resolve()
        try:
            self.data_root.relative_to(self.source_root)
        except ValueError as exc:
            raise EngineeringError("invalid_data_root", "工程数据必须保存在当前授权目录内。") from exc
        self.directory = self.data_root / "collaboration_data" / "engineering_workspaces"
        self.evidence_root = self.data_root / "collaboration_data" / "engineering_evidence"
        self.preview_root = self.evidence_root / "proposal_previews"
        self.fixture = self.source_root / "fixtures" / "engineering_sample"
        self.command_runner = command_runner
        self.git = shutil.which("git")
        if not self.git:
            raise EngineeringError("git_unavailable", "未发现 Git；工程执行保持关闭。")

    def _managed(self, path: Path) -> Path:
        try:
            path.resolve().relative_to(self.data_root)
        except ValueError as exc:
            raise EngineeringError("unsafe_path", "工程路径越出受管数据目录。") from exc
        current = path
        while current != self.data_root:
            if current.exists() and is_link(current):
                raise EngineeringError("unsafe_path", "受管工程路径不能包含符号链接或目录联接。")
            current = current.parent
        return path

    def _paths(self, task_id: str) -> tuple[str, Path, Path]:
        identity = workspace_id_for(task_id)
        return identity, self._managed(self.directory / identity), self._managed(self.evidence_root / identity)

    def _record(self, workspace: dict) -> tuple[Path, Path, dict]:
        identity, root, evidence = self._paths(workspace.get("task_id", ""))
        if workspace.get("workspace_id") != identity or map_recovery_path(self.data_root, workspace.get("root", "")).resolve() != root.resolve():
            raise EngineeringError("unsafe_workspace", "工作区身份或受管路径不匹配。")
        path = self._managed(evidence / "workspace.json")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EngineeringError("workspace_unavailable", "工作区登记不存在或损坏；禁止自动重建。") from exc
        if record.get("workspace_id") != identity or record.get("adapter_id") != self.adapter_id:
            raise EngineeringError("workspace_unavailable", "工作区登记身份不匹配。")
        return root, evidence, record

    def _git(self, root: Path, *args: str) -> subprocess.CompletedProcess:
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT"}
        }
        env.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
            }
        )
        hooks = self._managed(self.evidence_root / "empty_hooks")
        if "init" in args:
            hooks.mkdir(parents=True, exist_ok=True)
        runner = self.command_runner or subprocess.run
        return runner(
            [
                self.git,
                "--no-optional-locks",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.filemode=false",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=" + str(hooks),
                *args,
            ],
            cwd=root,
            env=env,
            shell=False,
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    def _git_ok(self, root: Path, *args: str) -> bytes:
        result = self._git(root, *args)
        if result.returncode:
            raise EngineeringError("git_failed", "受管样例 Git 操作失败；现场保留。")
        return result.stdout

    @staticmethod
    def _write_new(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")

    def prepare(self, task_id: str) -> dict:
        identity, root, evidence = self._paths(task_id)
        if root.exists() or (evidence / "workspace.json").exists():
            raise EngineeringError("workspace_exists", "工作区已存在；请检查现有状态，不自动重复初始化。")
        evidence.mkdir(parents=True, exist_ok=True)
        root.mkdir(parents=True)
        for name in self.files:
            source = self.fixture / name
            if is_link(source):
                raise EngineeringError("fixture_changed", "固定样例不能包含链接。")
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, root / name)
        (root / ".gitignore").write_text(".model_committee_backups/\n", encoding="utf-8")
        self._git_ok(root, "init", "--quiet", "--template=" + str(self.evidence_root / "empty_hooks"))
        self._git_ok(root, "add", "--", *self.files, ".gitignore")
        self._git_ok(
            root,
            "-c",
            "user.name=Phoenix Synthetic Fixture",
            "-c",
            "user.email=fixture@localhost",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "-m",
            "Initialize recoverable synthetic fixture",
        )
        commit = self._git_ok(root, "rev-parse", "HEAD").decode().strip()
        manifest = self._scan(root)
        record = {
            "workspace_id": identity,
            "task_id": task_id,
            "root": str(root.resolve()),
            "adapter_id": self.adapter_id,
            "baseline_commit": commit,
            "tree_hash": manifest["tree_hash"],
            "manifest": manifest["files"],
            "allowed_paths": list(self.allowed_paths),
            "write_mode": "proposal_apply",
            "agent_workspace_enabled": False,
            "git_config_hash": file_hash(root / ".git" / "config"),
            "fixture_hash": digest({name: file_hash(self.fixture / name) for name in self.files}),
        }
        self._write_new(evidence / "workspace.json", record)
        return record

    def _scan(self, root: Path) -> dict:
        files, errors = {}, []
        for directory, dirs, names in os.walk(root, followlinks=False):
            parent = Path(directory)
            for name in list(dirs):
                child = parent / name
                relative = child.relative_to(root).as_posix()
                if is_link(child):
                    errors.append("link:" + relative)
                    files[relative] = {"kind": "link"}
                    dirs.remove(name)
                elif parent == root and name in {".git", ".model_committee_backups"}:
                    dirs.remove(name)
            for name in names:
                child = parent / name
                relative = child.relative_to(root).as_posix()
                if is_link(child) or not child.is_file():
                    files[relative] = {"kind": "link_or_special"}
                    errors.append("link_or_special:" + relative)
                    continue
                if child.stat().st_size > 16_777_216:
                    files[relative] = {"kind": "oversize", "size": child.stat().st_size, "sha256": file_hash(child)}
                    errors.append("oversize:" + relative)
                    continue
                content = child.read_bytes()
                binary = b"\x00" in content
                try:
                    content.decode("utf-8")
                except UnicodeError:
                    binary = True
                files[relative] = {
                    "kind": "file",
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size": len(content),
                    "binary": binary,
                }
        return {"files": files, "tree_hash": digest(files), "scan_errors": errors}

    def inspect(self, workspace: dict) -> dict:
        root, _, record = self._record(workspace)
        scan = self._scan(root)
        errors = list(scan["scan_errors"])
        baseline = record["manifest"]
        changed = sorted(
            path for path in set(baseline) | set(scan["files"]) if baseline.get(path) != scan["files"].get(path)
        )
        for path in changed:
            if path not in self.allowed_paths:
                errors.append("outside_scope:" + path)
            if path not in scan["files"]:
                errors.append("deleted:" + path)
            elif scan["files"][path].get("binary"):
                errors.append("binary:" + path)
        if is_link(root / ".git") or is_link(root / ".git" / "config"):
            raise EngineeringError("scope_violation", "Git 元数据包含链接，禁止继续。")
        if file_hash(root / ".git" / "config") != record["git_config_hash"]:
            raise EngineeringError("scope_violation", "Git 配置变化，禁止继续并保留现场。")
        head = self._git_ok(root, "rev-parse", "HEAD").decode().strip()
        if head != record["baseline_commit"]:
            errors.append("baseline_commit_changed")
        diff = self._git_ok(
            root, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--no-renames", "HEAD", "--"
        ).decode("utf-8", errors="replace")
        numstat = self._git_ok(root, "diff", "--no-ext-diff", "--no-textconv", "--numstat", "HEAD", "--").decode(
            "utf-8", errors="replace"
        )
        if any(line.startswith("-\t-\t") for line in numstat.splitlines()):
            errors.append("git_binary_diff")
        untracked = (
            self._git_ok(root, "ls-files", "--others", "--exclude-standard", "-z")
            .decode("utf-8", errors="replace")
            .strip("\0")
            .split("\0")
        )
        untracked = [path for path in untracked if path]
        errors.extend("untracked:" + path for path in untracked)
        return {
            **scan,
            "manifest": scan["files"],
            "baseline_commit": head,
            "changed_paths": changed,
            "diff": diff,
            "diff_hash": hashlib.sha256(diff.encode()).hexdigest(),
            "untracked_paths": untracked,
            "scope_ok": not errors,
            "blockers": sorted(set(errors)),
            "data_hash": scan["files"].get("data.json", {}).get("sha256"),
            "config_hash": scan["files"].get("config.json", {}).get("sha256"),
        }

    @staticmethod
    def _require_scope(inspection: dict) -> None:
        if not inspection["scope_ok"]:
            raise EngineeringError(
                "scope_violation", "检测到越界、删除、二进制、未跟踪文件或基线变化；保留现场并阻止后续执行。"
            )

    def _workflow(self, root: Path) -> ControlledPatchWorkflow:
        temporary = self._managed(self.data_root / "collaboration_data" / "engineering_temp")
        return ControlledPatchWorkflow(root, command_runner=self.command_runner, temp_root=temporary)

    def materialize_proposal(self, workspace: dict, patch_text: str, allowed_paths: list[str]) -> dict:
        root, _, _ = self._record(workspace)
        before = self.inspect(workspace)
        self._require_scope(before)
        if sorted(set(allowed_paths)) != list(self.allowed_paths):
            raise EngineeringError("scope_restricted", "本阶段仅允许 strategy.py；测试、数据和执行器不可修改。")
        if not isinstance(patch_text, str) or not patch_text.strip() or len(patch_text.encode()) > 131072:
            raise EngineeringError("invalid_proposal", "补丁提案为空或超过限制。")
        materialized = PatchEngineRouter(root).materialize_from_text(patch_text, allowed_paths=self.allowed_paths)
        if materialized.ok:
            patch = materialized.diff
        elif patch_text.lstrip().startswith("diff --git "):
            # Text fields preserve the approved proposal content but the public
            # store trims terminal whitespace. A unified diff needs a final LF
            # to delimit its final hunk line; reconstruct only that delimiter.
            patch = patch_text if patch_text.endswith("\n") else patch_text + "\n"
        else:
            raise EngineeringError("invalid_proposal", "现有补丁引擎无法物化提案。")
        if any(
            value in patch
            for value in (
                "GIT binary patch",
                "Binary files ",
                "deleted file mode",
                "rename from ",
                "rename to ",
                "new file mode",
                "+++ /dev/null",
            )
        ):
            raise EngineeringError("scope_restricted", "样例仅接受现有纯函数的文本修改。")
        check = self._workflow(root).check_patch(patch, allowed_paths=self.allowed_paths)
        if not check.ok or set(check.touched_files or []) != set(self.allowed_paths):
            raise EngineeringError("invalid_proposal", "补丁检查未通过或范围不是 strategy.py。")
        # Reuse the existing applicator in a disposable proposal preview, never
        # let materialization write the actual task source.
        preview_root = self._managed(self.preview_root)
        preview_root.mkdir(parents=True, exist_ok=True)
        self._managed(preview_root)
        with tempfile.TemporaryDirectory(dir=preview_root) as temporary:
            preview = Path(temporary)
            (preview / self.code_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / self.code_path, preview / self.code_path)
            self._git_ok(preview, "init", "--quiet", "--template=" + str(self.evidence_root / "empty_hooks"))
            result = self._workflow(preview).apply_patch(patch, approved=True, allowed_paths=self.allowed_paths)
            if not result.ok:
                raise EngineeringError("invalid_proposal", "提案预览无法应用；目标工作区未修改。")
            candidate = (preview / self.code_path).read_text(encoding="utf-8")
            self.validate_source(candidate)
            candidate_hash = file_hash(preview / self.code_path)
        if self.inspect(workspace)["tree_hash"] != before["tree_hash"]:
            raise EngineeringError("workspace_changed", "物化期间工作区变化；不应用提案。")
        return {
            "diff": patch,
            "patch_hash": hashlib.sha256(patch.encode()).hexdigest(),
            "source_tree_hash": before["tree_hash"],
            "proposed_source_hash": candidate_hash,
            "allowed_paths": list(self.allowed_paths),
            "write_mode": "proposal_apply",
        }

    def apply(
        self,
        workspace: dict,
        proposal: dict,
        lease: dict,
        assert_lease_callback,
        *,
        approval_binding=None,
        parent_delivery_id=None,
    ) -> dict:
        root, evidence, record = self._record(workspace)
        if self.command_runner is None:
            raise EngineeringError("managed_runner_required", "真实应用必须经受管进程树执行器。")
        assert_lease_callback(lease)
        before = self.inspect(workspace)
        self._require_scope(before)
        if proposal.get("source_tree_hash") != before["tree_hash"] or hashlib.sha256(
            proposal.get("diff", "").encode()
        ).hexdigest() != proposal.get("patch_hash"):
            raise EngineeringError("proposal_stale", "提案与当前代码版本不匹配。")
        # Revalidate the entire proposal rather than trusting caller-supplied hashes.
        checked = self.materialize_proposal(workspace, proposal["diff"], list(self.allowed_paths))
        if checked != proposal:
            raise EngineeringError("proposal_changed", "提案字段或候选文件哈希不匹配。")
        assert_lease_callback(lease)
        result = self._workflow(root).apply_patch(proposal["diff"], approved=True, allowed_paths=self.allowed_paths)
        assert_lease_callback(lease)
        after = self.inspect(workspace)
        self._require_scope(after)
        if not result.ok or after["manifest"][self.code_path]["sha256"] != proposal["proposed_source_hash"]:
            raise EngineeringError("apply_failed", "应用失败或实际文件与批准候选不一致；保留现场。")
        backup = Path(result.backup_dir).resolve()
        backup.relative_to((root / ".model_committee_backups").resolve())
        physical_backup = native_io_path(backup)
        backup_files = {
            path.relative_to(physical_backup).as_posix(): file_hash(path) for path in physical_backup.rglob("*") if path.is_file()
        }
        delivery = {
            "delivery_id": "edel_" + uuid.uuid4().hex,
            "workspace_id": record["workspace_id"],
            "task_id": record["task_id"],
            "adapter_id": self.adapter_id,
            "write_mode": "proposal_apply",
            "baseline_commit": record["baseline_commit"],
            "tree_hash": after["tree_hash"],
            "base_tree_hash": before["tree_hash"],
            "before_manifest": before["manifest"],
            "after_manifest": after["manifest"],
            "diff": after["diff"],
            "diff_hash": after["diff_hash"],
            "changed_paths": after["changed_paths"],
            "patch_hash": proposal["patch_hash"],
            "data_hash": after["data_hash"],
            "config_hash": after["config_hash"],
            "backup_ref": str(backup),
            "backup_files": backup_files,
            "engineering_result": "unverified",
            "research_result": "unknown",
            "parent_delivery_id": parent_delivery_id,
            "manifest": after["manifest"],
            "manifest_hash": digest(after["manifest"]),
            "code_hash": after["manifest"][self.code_path]["sha256"],
            "environment_hash": self.environment_hash(),
            "command_registry_hash": self.command_registry_hash(),
            "approval_binding": approval_binding or {},
            "patch_sha256": proposal["patch_hash"],
            "backup_dir": str(backup),
        }
        delivery["delivery_bundle_hash"] = delivery_bundle_hash(delivery)
        self._write_new(evidence / "deliveries" / (delivery["delivery_id"] + ".json"), delivery)
        return delivery

    def rollback(
        self, workspace: dict, delivery: dict, lease: dict, assert_lease_callback, *, approval_binding=None
    ) -> dict:
        root, evidence, record = self._record(workspace)
        assert_lease_callback(lease)
        saved_path = self._managed(evidence / "deliveries" / (str(delivery.get("delivery_id", "")) + ".json"))
        if not IDENTIFIER.fullmatch(str(delivery.get("delivery_id", ""))):
            raise EngineeringError("invalid_delivery", "交付标识无效。")
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        if (
            delivery_bundle_hash(delivery) != saved["delivery_bundle_hash"]
            or saved.get("workspace_id") != record["workspace_id"]
        ):
            raise EngineeringError("invalid_delivery", "交付与受管记录不一致。")
        current = self.inspect(workspace)
        self._require_scope(current)
        if current["tree_hash"] != saved["tree_hash"]:
            raise EngineeringError("rollback_stale", "工作区已有后续变化；禁止回滚覆盖。")
        backup = map_recovery_path(self.data_root, saved["backup_ref"])
        backup.resolve().relative_to((root / ".model_committee_backups").resolve())
        self._managed(backup)
        actual = {}
        from .recovery_backup import _io

        physical_backup = _io(backup)
        for path in physical_backup.rglob("*"):
            if is_link(path):
                raise EngineeringError("backup_changed", "备份包含链接，禁止回滚。")
            if path.is_file():
                actual[path.relative_to(physical_backup).as_posix()] = file_hash(path)
        if actual != saved["backup_files"]:
            raise EngineeringError("backup_changed", "备份内容指纹不匹配，禁止回滚。")
        manifest = json.loads(_io(backup / "manifest.json").read_text(encoding="utf-8"))
        if (
            len(manifest) != 1
            or manifest[0].get("relative_path") != self.code_path
            or manifest[0].get("existed") is not True
        ):
            raise EngineeringError("backup_changed", "备份清单不是批准范围。")
        backup_file = map_recovery_path(self.data_root, manifest[0]["backup_path"])
        backup_file.resolve().relative_to(backup.resolve())
        assert_lease_callback(lease)
        if backup != Path(saved["backup_ref"]).absolute():
            # The immutable old manifest contains absolute source paths. Restore
            # only its already-verified strategy.py into this mapped workspace;
            # never hand those original paths to the legacy rollback routine.
            from model_committee_patch import PatchApplyResult

            original = _io(backup_file).read_bytes()
            self.validate_source(original.decode("utf-8"))
            temporary = self._managed(root / (".restore-" + uuid.uuid4().hex))
            with _io(temporary).open("xb") as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
            assert_lease_callback(lease)
            os.replace(_io(temporary), _io(self._managed(root / self.code_path)))
            result = PatchApplyResult(True, "Restored the verified relocated sample backup.", str(backup), [self.code_path])
        else:
            result = self._workflow(root).rollback(backup)
        assert_lease_callback(lease)
        after = self.inspect(workspace)
        if not result.ok or not after["scope_ok"] or after["tree_hash"] != saved["base_tree_hash"]:
            raise EngineeringError("rollback_failed", "恢复后指纹不匹配；现场保留待核查。")
        restored = self.snapshot_delivery(
            workspace,
            approval_binding=approval_binding or saved["approval_binding"],
            parent_delivery_id=saved["delivery_id"],
        )
        restored["rolled_back_delivery_id"] = saved["delivery_id"]
        return restored

    def snapshot_delivery(self, workspace: dict, *, approval_binding: dict, parent_delivery_id=None) -> dict:
        root, evidence, record = self._record(workspace)
        inspection = self.inspect(workspace)
        self._require_scope(inspection)
        self.validate_source((root / self.code_path).read_text(encoding="utf-8"))
        delivery = {
            "delivery_id": "edel_" + uuid.uuid4().hex,
            "workspace_id": record["workspace_id"],
            "task_id": record["task_id"],
            "adapter_id": self.adapter_id,
            "write_mode": "proposal_apply",
            "parent_delivery_id": parent_delivery_id,
            "baseline_commit": record["baseline_commit"],
            "tree_hash": inspection["tree_hash"],
            "manifest": inspection["manifest"],
            "manifest_hash": digest(inspection["manifest"]),
            "code_hash": inspection["manifest"][self.code_path]["sha256"],
            "data_hash": inspection["data_hash"],
            "config_hash": inspection["config_hash"],
            "environment_hash": self.environment_hash(),
            "command_registry_hash": self.command_registry_hash(),
            "approval_binding": approval_binding,
            "patch_sha256": None,
            "diff": inspection["diff"],
            "diff_hash": inspection["diff_hash"],
            "changed_paths": inspection["changed_paths"],
            "engineering_result": "unverified",
            "research_result": "unknown",
        }
        delivery["delivery_bundle_hash"] = delivery_bundle_hash(delivery)
        self._write_new(evidence / "deliveries" / (delivery["delivery_id"] + ".json"), delivery)
        return delivery

    def verify_delivery(self, workspace: dict, delivery: dict) -> dict:
        root, evidence, record = self._record(workspace)
        identity = str(delivery.get("delivery_id", ""))
        if not IDENTIFIER.fullmatch(identity):
            raise EngineeringError("invalid_delivery", "交付标识无效。")
        saved = json.loads(self._managed(evidence / "deliveries" / (identity + ".json")).read_text(encoding="utf-8"))
        if (
            delivery_bundle_hash(delivery) != delivery.get("delivery_bundle_hash")
            or saved["delivery_bundle_hash"] != delivery["delivery_bundle_hash"]
        ):
            raise EngineeringError("invalid_delivery", "交付包指纹或受管记录不一致。")
        inspection = self.inspect(workspace)
        self._require_scope(inspection)
        if inspection["tree_hash"] != delivery.get("tree_hash") or digest(inspection["manifest"]) != delivery.get(
            "manifest_hash"
        ):
            raise EngineeringError("delivery_stale", "当前完整代码树与交付包不匹配。")
        if self.environment_hash() != delivery.get("environment_hash") or self.command_registry_hash() != delivery.get(
            "command_registry_hash"
        ):
            raise EngineeringError("delivery_stale", "执行环境或命令登记版本已变化。")
        if record["task_id"] != delivery.get("task_id"):
            raise EngineeringError("invalid_delivery", "交付所属任务不匹配。")
        self.validate_source((root / self.code_path).read_text(encoding="utf-8"))
        return inspection

    def method_spec(self, workspace: dict, delivery: dict) -> dict:
        self.verify_delivery(workspace, delivery)
        root = self._record(workspace)[0]
        data = json.loads((root / "data.json").read_text(encoding="utf-8"))
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        return {
            "hypothesis": config["hypothesis"],
            "data_hash": delivery["data_hash"],
            "config_hash": delivery["config_hash"],
            "fee_rate": config["fee_per_turnover"],
            "random_seed": data["seed"],
            "train_validation_split": data["split"],
            "parameters_locked": True,
        }

    def build_delivery_context(self, workspace: dict, delivery: dict) -> dict:
        self.verify_delivery(workspace, delivery)
        root = self._record(workspace)[0]
        return {
            "adapter_id": self.adapter_id,
            "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "approval_binding": delivery["approval_binding"],
            "manifest": delivery["manifest"],
            "method_spec": self.method_spec(workspace, delivery),
            "files": {name: (root / name).read_text(encoding="utf-8") for name in self.files},
            "diff": delivery.get("diff", ""),
            "execution_mode": "proposal_apply",
            "agent_workspace_enabled": False,
            "boundary": "Fixed synthetic sample and restricted pure function only; no general Python or native writing permission.",
        }

    def verify_artifacts(self, artifacts: list[dict]) -> bool:
        for artifact in artifacts:
            relative = artifact.get("path")
            if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
                raise EngineeringError("invalid_artifact", "证据路径不是受管相对路径。")
            path = self._managed(self.data_root / relative)
            if (
                not path.is_file()
                or file_hash(path) != artifact.get("sha256")
                or path.stat().st_size != artifact.get("size_bytes")
            ):
                raise EngineeringError("invalid_artifact", "证据文件不存在或指纹/大小不匹配。")
        return True
