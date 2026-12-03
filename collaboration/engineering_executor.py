"""Manually dispatched, fenced operations for the fixed recoverable sample."""

from __future__ import annotations

import ctypes
import datetime as dt
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from ctypes import wintypes
from pathlib import Path

from runners.process import ProcessTree

from .engineering_oracle import ORACLE_METHOD, verify_backtest_output
from .engineering_workspace import (
    ADAPTER_ID,
    IDENTIFIER,
    EngineeringError,
    EngineeringWorkspace,
    digest,
)
from .recovery_guard import assert_workspace_writable, map_recovery_path
from .redaction import redact
from .worker_runtime import process_identity


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


class EngineeringExecutor:
    def __init__(self, store, source_root: str | Path):
        self.store = store
        self.source_root = Path(source_root).resolve()
        self._lease = None
        self._trees_confirmed = True
        self._validation_started = False
        self._stage_deadline = None
        self._emit = lambda value: None
        self.workspaces = EngineeringWorkspace(store.project_root, self.source_root, command_runner=self._managed_git)

    @staticmethod
    def _kill_on_close(tree):
        if os.name != "nt":
            return

        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("process_time", ctypes.c_longlong),
                ("job_time", ctypes.c_longlong),
                ("flags", wintypes.DWORD),
                ("minimum", ctypes.c_size_t),
                ("maximum", ctypes.c_size_t),
                ("active", wintypes.DWORD),
                ("affinity", ctypes.c_size_t),
                ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")
            ]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("basic", BasicLimit),
                ("io", IoCounters),
                ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t),
                ("peak_process", ctypes.c_size_t),
                ("peak_job", ctypes.c_size_t),
            ]

        limits = ExtendedLimit()
        # Git for Windows may launch its bundled core executable. Bound the
        # entire owned tree; this does not provide a general OS sandbox.
        limits.basic.flags = 0x2000 | 0x100 | 0x200
        limits.process_memory = 134217728
        limits.job_memory = 268435456
        tree.kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        tree.kernel.SetInformationJobObject.restype = wintypes.BOOL
        if not tree.kernel.SetInformationJobObject(tree.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise EngineeringError("process_ownership_failed", "无法设置父进程退出即终止受管子树；执行关闭。")

    def _start_owned(self, command, cwd, environment, lease, emit):
        self.store.assert_lease(lease)
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            start_new_session=os.name != "nt",
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | 0x4)
            if os.name == "nt"
            else 0,
        )
        tree = ProcessTree(process)
        self._trees_confirmed = False
        try:
            if not tree.owned:
                raise EngineeringError("process_ownership_failed", "无法建立受管进程树，执行关闭。")
            self._kill_on_close(tree)
            identity = {
                **process_identity(process.pid),
                "started_at": now(),
                "executable": str(command[0]),
                "tree_control": "windows_job_kill_on_close_v1" if os.name == "nt" else "process_group_v1",
                "tree_owner": process_identity(),
            }
            if not identity.get("start_token"):
                raise EngineeringError("process_identity_failed", "无法核实进程启动身份。")
            # Windows processes are suspended until both kernel ownership and
            # durable fencing identity exist. No git apply can race this write.
            self.store.bind_lease_process(lease, identity)
            self.store.assert_lease(lease)
            emit({"type": "process_started", **identity})
            if os.name == "nt":
                native = ctypes.WinDLL("ntdll")
                native.NtResumeProcess.argtypes = [wintypes.HANDLE]
                native.NtResumeProcess.restype = ctypes.c_long
                if native.NtResumeProcess(wintypes.HANDLE(int(process._handle))) != 0:
                    raise EngineeringError("process_resume_failed", "受管进程无法启动。")
            return process, tree, identity
        except BaseException:
            self._trees_confirmed = tree.stop()
            tree.close()
            process.stdout.close()
            process.stderr.close()
            raise

    def _remaining_timeout(self, timeout):
        if self._stage_deadline is None:
            return timeout
        remaining = self._stage_deadline - time.monotonic()
        if remaining <= 0:
            raise EngineeringError("stage_budget_exhausted", "本阶段累计时间预算已耗尽，现场保留。")
        return min(timeout, remaining)

    def _managed_git(self, command, *, cwd, text=False, capture_output=True, timeout=30, **unused):
        timeout = self._remaining_timeout(timeout)
        root = self.workspaces._managed(Path(cwd))
        if command[0] not in {"git", self.workspaces.git}:
            raise EngineeringError("command_unavailable", "只接受固定 Git 执行器。")
        args = list(command[1:])
        index = 0
        while index < len(args) and args[index] in {"--no-optional-locks", "-c"}:
            index += 2 if args[index] == "-c" else 1
        if index >= len(args) or args[index] not in {"init", "add", "commit", "rev-parse", "diff", "ls-files", "apply"}:
            raise EngineeringError("command_unavailable", "Git 子命令未登记。")
        if self._lease is None and args[index] not in {"rev-parse", "diff", "ls-files"}:
            raise EngineeringError("lease_required", "Git 写入和物化检查需要有效工程租约。")
        environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "PATHEXT"}
        }
        temporary = self.workspaces._managed(self.workspaces.data_root / "collaboration_data" / "engineering_temp")
        if self._lease is not None:
            temporary.mkdir(parents=True, exist_ok=True)
        environment.update(
            {
                "TEMP": str(temporary),
                "TMP": str(temporary),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
            }
        )
        if self._lease is None:
            return subprocess.run(
                [self.workspaces.git, *args],
                cwd=root,
                env=environment,
                shell=False,
                capture_output=capture_output,
                text=text,
                timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        process, tree, _ = self._start_owned([self.workspaces.git, *args], root, environment, self._lease, self._emit)
        try:
            try:
                stdout, stderr = process.communicate(timeout=min(timeout, 30))
            except subprocess.TimeoutExpired as exc:
                self._trees_confirmed = tree.stop()
                raise EngineeringError("git_state_unknown", "Git 命令超时，现场保留且不自动重放。") from exc
            self._trees_confirmed = tree.empty() or tree.stop()
            if not self._trees_confirmed:
                raise EngineeringError("git_state_unknown", "Git 子进程树退出未核实。")
            self.store.assert_lease(self._lease)
            return subprocess.CompletedProcess(
                command,
                process.returncode,
                stdout.decode("utf-8", errors="replace") if text else stdout,
                stderr.decode("utf-8", errors="replace") if text else stderr,
            )
        finally:
            if process.poll() is None or not tree.empty():
                self._trees_confirmed = tree.stop()
            tree.close()
            process.stdout.close()
            process.stderr.close()

    def _artifact(self, directory: Path, name: str, kind: str, content: bytes) -> dict:
        path = self.workspaces._managed(directory / name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)
        return {
            "artifact_id": "eart_" + uuid.uuid4().hex,
            "kind": kind,
            "path": path.relative_to(self.workspaces.data_root).as_posix(),
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }

    def _json_artifact(self, directory: Path, name: str, kind: str, value: dict) -> dict:
        return self._artifact(
            directory, name, kind, (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
        )

    def _run_process(self, command, directory, lease, emit, cancelled, timeout=30, output_limit=524288):
        timeout = self._remaining_timeout(timeout)
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "PATHEXT"}
        }
        temporary = directory / "temporary"
        temporary.mkdir()
        env.update(
            {"TEMP": str(temporary), "TMP": str(temporary), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        )
        process, tree, identity = self._start_owned(command, Path(command[3]).parent, env, lease, emit)
        self._validation_started = True
        events = queue.Queue(maxsize=64)
        stopping = threading.Event()
        output = {"stdout": bytearray(), "stderr": bytearray()}
        complete = set()
        started = time.monotonic()
        reason = ""

        def read(stream, channel):
            try:
                while chunk := stream.read1(4096):
                    while not stopping.is_set():
                        try:
                            events.put((channel, chunk), timeout=0.05)
                            break
                        except queue.Full:
                            pass
            finally:
                while not stopping.is_set():
                    try:
                        events.put((channel, None), timeout=0.05)
                        break
                    except queue.Full:
                        pass

        try:
            if not tree.owned or not identity.get("start_token"):
                reason = "未建立可核查进程树身份，已停止启动。"
                stopped = tree.stop()
                return {
                    "status": "state_unknown",
                    "reason": reason,
                    "process_info": identity,
                    "tree_stopped": stopped,
                    "exit_code": process.poll(),
                    "stdout": b"",
                    "stderr": b"",
                    "finished_at": now(),
                }
            for channel in output:
                threading.Thread(target=read, args=(getattr(process, channel), channel), daemon=True).start()
            while True:
                try:
                    self.store.assert_lease(lease)
                except Exception:
                    reason = "工程租约或批准已变化，停止当前执行并保留现场。"
                    break
                if cancelled():
                    reason = "人工取消了本次固定命令。"
                    break
                if time.monotonic() - started >= timeout:
                    reason = "固定命令超时；不会自动重跑。"
                    break
                try:
                    channel, chunk = events.get(timeout=0.05)
                except queue.Empty:
                    if process.poll() is not None and {"stdout", "stderr"} <= complete:
                        break
                    continue
                if chunk is None:
                    complete.add(channel)
                else:
                    remaining = output_limit - sum(len(value) for value in output.values())
                    output[channel].extend(chunk[: max(0, remaining)])
                    if len(chunk) > remaining:
                        reason = "固定命令输出达到限制，已停止；证据明确标记不完整。"
                        break
            stopped = tree.empty() or tree.stop()
            self._trees_confirmed = stopped
            # Drain already received data, including the failing unittest report.
            while not events.empty():
                channel, chunk = events.get_nowait()
                if chunk:
                    remaining = output_limit - sum(len(value) for value in output.values())
                    output[channel].extend(chunk[: max(0, remaining)])
            return {
                "status": "failed"
                if reason and stopped
                else "state_unknown"
                if not stopped
                else "succeeded"
                if process.poll() == 0
                else "failed",
                "reason": reason,
                "process_info": identity,
                "tree_stopped": stopped,
                "exit_code": process.poll(),
                "stdout": bytes(output["stdout"]),
                "stderr": bytes(output["stderr"]),
                "finished_at": now(),
                "output_complete": not reason,
            }
        except Exception:
            stopped = tree.stop()
            self._trees_confirmed = stopped
            return {
                "status": "state_unknown",
                "reason": "执行中断，保留可核查日志且不自动重跑。",
                "tree_stopped": stopped,
                "exit_code": process.poll(),
                "stdout": bytes(output["stdout"]),
                "stderr": bytes(output["stderr"]),
                "process_info": identity,
                "finished_at": now(),
                "output_complete": False,
            }
        finally:
            stopping.set()
            if process.poll() is None or not tree.empty():
                self._trees_confirmed = tree.stop()
            tree.close()
            process.stdout.close()
            process.stderr.close()

    def run_validation(
        self, workspace, delivery, command_id, experiment, lease, *, emit=None, cancelled=None, directory=None
    ):
        from .pilot_registry import is_engineering_pilot
        if is_engineering_pilot(workspace):
            if command_id != "unit_tests_v1":
                raise EngineeringError("backtest_not_applicable", "该工程试点不适用研究回测。")
            return self._run_pilot_validation(workspace, delivery, lease, emit=emit, cancelled=cancelled, directory=directory)
        if command_id not in {"unit_tests_v1", "synthetic_backtest_v1"}:
            raise EngineeringError("command_unavailable", "命令未登记；不接受客户端命令或参数。")
        emit, cancelled = emit or (lambda value: None), cancelled or (lambda: False)
        self.store.assert_lease(lease)
        before = self.workspaces.verify_delivery(workspace, delivery)
        if command_id == "synthetic_backtest_v1":
            if (
                not isinstance(experiment, dict)
                or not experiment.get("experiment_id")
                or experiment.get("method_spec") != self.workspaces.method_spec(workspace, delivery)
            ):
                raise EngineeringError("experiment_unavailable", "回测需要与固定数据及配置匹配的已登记实验。")
        validation_id = "eval_" + uuid.uuid4().hex
        directory = (
            directory or self.workspaces.evidence_root / workspace["workspace_id"] / "validations" / validation_id
        )
        directory.mkdir(parents=True, exist_ok=True)
        root = map_recovery_path(self.store.project_root, workspace["root"])
        command = [sys.executable, "-I", "-B", str(root / "run_checks.py"), command_id, delivery["code_hash"]]
        argv_fingerprint = digest(command)
        started_at = now()
        # Popen receives an argv array; no shell or supplier credentials are inherited.
        result = self._run_process(command, directory, lease, emit, cancelled)
        after = self.workspaces.inspect(workspace)
        same_tree = after["scope_ok"] and before["tree_hash"] == after["tree_hash"]
        artifacts = [
            self._artifact(
                directory, "stdout.txt", "stdout", redact(result["stdout"].decode("utf-8", errors="replace")).encode()
            ),
            self._artifact(
                directory, "stderr.txt", "stderr", redact(result["stderr"].decode("utf-8", errors="replace")).encode()
            ),
        ]
        parsed = None
        try:
            parsed = json.loads(result["stdout"].decode("utf-8").strip())
        except (ValueError, UnicodeError):
            pass
        result_artifact = None
        if isinstance(parsed, dict):
            result_artifact = self._json_artifact(directory, "result.json", "command_result", parsed)
            artifacts.append(result_artifact)
        oracle = oracle_artifact = None
        if command_id == "synthetic_backtest_v1":
            oracle = verify_backtest_output(
                parsed,
                json.loads((root / "data.json").read_text(encoding="utf-8")),
                json.loads((root / "config.json").read_text(encoding="utf-8")),
                data_hash=delivery["data_hash"],
                config_hash=delivery["config_hash"],
                objective_sha256=(result_artifact or artifacts[0])["sha256"],
            )
            oracle_artifact = self._json_artifact(directory, "oracle.json", "backtest_oracle", oracle)
            artifacts.append(oracle_artifact)
        trustworthy = (
            result["tree_stopped"]
            and same_tree
            and result.get("output_complete") is True
            and result["exit_code"] is not None
        )
        validation = {
            "validation_id": validation_id,
            "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "kind": "tests" if command_id == "unit_tests_v1" else "backtest",
            "command_id": command_id,
            "argv_fingerprint": argv_fingerprint,
            "command_registry_hash": delivery["command_registry_hash"],
            "exit_code": result["exit_code"],
            "stdout": artifacts[0],
            "stderr": artifacts[1],
            "result_artifact": result_artifact,
            "before_tree_hash": before["tree_hash"],
            "after_tree_hash": after["tree_hash"],
            "tree_stopped": result["tree_stopped"],
            "started_at": started_at,
            "finished_at": result["finished_at"],
            "summary": parsed or {},
            "verification_status": "verified" if trustworthy else "unverified",
            "output_complete": result.get("output_complete") is True,
            "process_info": result["process_info"],
            "data_hash": delivery["data_hash"],
            "config_hash": delivery["config_hash"],
            "environment_hash": delivery["environment_hash"],
        }
        if command_id == "synthetic_backtest_v1":
            validation["experiment_id"] = experiment["experiment_id"]
            validation["oracle_artifact"] = oracle_artifact
            validation["oracle_status"] = "passed" if oracle["matched"] else "failed"
            validation["oracle_method"] = ORACLE_METHOD
        status = result["status"]
        if not same_tree:
            status = "state_unknown"
        elif not trustworthy and status == "succeeded":
            status = "failed"
        if oracle is not None and not oracle["matched"] and status != "state_unknown":
            status = "failed"
        evidence = self._json_artifact(directory, "validation.json", "validation", validation)
        artifacts.append(evidence)
        return {
            "status": status,
            "executed": True,
            "reason": "独立数学核对发现回测指标或方法与批准的延迟信号/固定费用规则不符；真实退出码保留。"
            if oracle is not None and not oracle["matched"] and same_tree
            else result.get("reason", "")
            if same_tree
            else "执行期间完整树变化，结论不可接受。",
            "validation": validation,
            "artifacts": artifacts,
            "process_info": result["process_info"],
            "tree_stopped": result["tree_stopped"],
        }

    def _run_pilot_validation(self, workspace, delivery, lease, *, emit=None, cancelled=None, directory=None):
        from .pilot_isolation import IsolationUnavailable, PilotIsolation
        from .pilot_registry import engineering_pilot_policy
        from .pilot_validation import check_pilot_result

        policy = engineering_pilot_policy(workspace["adapter_id"])
        emit, cancelled = emit or (lambda event: None), cancelled or (lambda: False)
        self.store.assert_lease(lease)
        before = self.workspaces.verify_delivery(workspace, delivery)
        validation_id = "eval_" + uuid.uuid4().hex
        directory = directory or self.workspaces.evidence_root / workspace["workspace_id"] / "validations" / validation_id
        directory.mkdir(parents=True, exist_ok=True)
        # Windows app-data virtualization appends a package/profile subtree.
        # Keep its writable root short and separate from source and evidence.
        output = self.workspaces._managed(self.store.project_root / "collaboration_data" / "po" / uuid.uuid4().hex[:16])
        output.mkdir(parents=True)
        isolation = PilotIsolation(self.store.project_root, self.source_root)
        try:
            runtime = isolation.prepare_runtime()
        except (IsolationUnavailable, OSError) as error:
            raise EngineeringError("pilot_isolation_unavailable", "受控执行环境未就绪，未启动检查：" + str(error)) from error
        root = self.workspaces._record(workspace)[0]
        command = [runtime["python"], "-I", "-B", str(root / "run_pilot_checks.py"), policy["command_id"], delivery["code_hash"], str(output)]
        started_at = now()

        def bind(identity):
            self.store.assert_lease(lease)
            self.store.bind_lease_process(lease, identity)
            self.store.assert_lease(lease)
            self._validation_started = True
            self._trees_confirmed = False

        def interrupted():
            if cancelled():
                return True
            try:
                self.store.assert_lease(lease)
                return False
            except Exception:
                return True

        result = isolation.run(command, workspace=root, output=output, timeout=self._remaining_timeout(120),
                               cancelled=interrupted, before_resume=bind, emit=emit)
        self._trees_confirmed = result.get("tree_stopped") is True
        after = self.workspaces.inspect(workspace)
        same_tree = after["scope_ok"] and before["tree_hash"] == after["tree_hash"]
        artifacts = [self._artifact(directory, channel + ".txt", channel,
                                   redact(result.get(channel, b"").decode("utf-8", errors="replace")).encode())
                     for channel in ("stdout", "stderr")]
        objective = None
        result_artifact = isolation_artifact = None
        valid_result = False
        try:
            parsed = json.loads(result["stdout"].decode("utf-8"))
            objective = json.loads((output / policy["result_file"]).read_text(encoding="utf-8"))
            if parsed != objective:
                raise ValueError("Pilot stdout and output receipt disagree.")
            valid_result = check_pilot_result(objective, delivery=delivery, exit_code=result["exit_code"], adapter_id=workspace["adapter_id"])
            result_artifact = self._json_artifact(directory, "result.json", "command_result", objective)
            artifacts.append(result_artifact)
        except (OSError, ValueError, UnicodeError, KeyError):
            pass
        receipt = result.get("isolation_receipt")
        if receipt:
            isolation_artifact = self._json_artifact(directory, "isolation.json", "execution_isolation", receipt)
            artifacts.append(isolation_artifact)
        resumed = result.get("code_resumed")
        if resumed is not True:
            definitely_not_dispatched = resumed is False and self._trees_confirmed and same_tree
            return {
                "status": "blocked" if definitely_not_dispatched else "state_unknown",
                "executed": False if resumed is False else None,
                "reason": result.get("reason") or ("受控执行在派发前被阻断，检查未运行。" if definitely_not_dispatched
                                                   else "无法确认检查是否已启动，保留现场，先核查再继续。"),
                "artifacts": artifacts, "process_info": result.get("process_info", {}),
                "tree_stopped": self._trees_confirmed,
            }
        trustworthy = (same_tree and result.get("tree_stopped") is True and result.get("output_complete") is True
                       and type(result.get("exit_code")) is int and result_artifact is not None and isolation_artifact is not None
                       and receipt.get("native_token_verified") is True and receipt.get("profile_cleanup_confirmed") is True
                       and receipt.get("runtime_fingerprint") == runtime["fingerprint"])
        validation = {
            "validation_id": validation_id, "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"], "kind": "tests", "command_id": policy["command_id"],
            "argv_fingerprint": digest(command), "command_registry_hash": delivery["command_registry_hash"],
            "exit_code": result.get("exit_code"), "stdout": artifacts[0], "stderr": artifacts[1],
            "result_artifact": result_artifact, "isolation_artifact": isolation_artifact, "isolation_receipt": receipt,
            "before_tree_hash": before["tree_hash"], "after_tree_hash": after["tree_hash"],
            "tree_stopped": result.get("tree_stopped") is True, "started_at": started_at, "finished_at": result["finished_at"],
            "summary": objective or {}, "verification_status": "verified" if trustworthy else "unverified",
            "output_complete": result.get("output_complete") is True, "process_info": result.get("process_info", {}),
            "data_hash": delivery["data_hash"], "config_hash": delivery["config_hash"], "environment_hash": delivery["environment_hash"],
            "backtest_applicable": False,
            "native_output_path": output.relative_to(self.store.project_root).as_posix(),
        }
        artifacts.append(self._json_artifact(directory, "validation.json", "validation", validation))
        status = "state_unknown" if not same_tree or not self._trees_confirmed else "succeeded" if trustworthy and valid_result else "failed"
        return {"status": status, "executed": self._validation_started, "validation": validation, "artifacts": artifacts,
                "process_info": result.get("process_info", {}), "tree_stopped": self._trees_confirmed,
                "reason": result.get("reason", "") or ("固定工程检查未全部通过，等待人工修改。" if not valid_result else "")}

    def execute(self, job, emit=None, cancelled=None):
        emit, cancelled = emit or (lambda value: None), cancelled or (lambda: False)
        lease = None
        self._trees_confirmed = True
        self._validation_started = False
        self._emit = emit
        stopped = True
        executed = False
        artifacts = []
        try:
            assert_workspace_writable(self.store.project_root)
            self._stage_deadline = time.monotonic() + max(0.0, float(job.get("timeout_seconds", 360)))
            action = job.get("action")
            from .workspace_factory import workspace_manager
            selected = (job.get("payload") or {}).get("adapter_id") if action == "prepare_workspace" else None
            self.workspaces = workspace_manager(self.store.project_root, self.source_root, job.get("workspace"), adapter_id=selected, command_runner=self._managed_git)
            if action not in {"prepare_workspace", "apply_proposal", "run_tests", "run_backtest", "rollback"}:
                raise EngineeringError("action_unavailable", "此执行器只接受固定样例的人工工程阶段。")
            if cancelled():
                raise EngineeringError("cancelled", "启动前已取消。")
            binding = job.get("approval_binding")
            if not isinstance(binding, dict) or set(binding) != {
                "goal_revision_id",
                "goal_hash",
                "plan_revision_id",
                "plan_hash",
            }:
                raise EngineeringError("approval_missing", "缺少当前目标与计划的批准绑定。")
            for name in ("job_id", "task_id"):
                if not IDENTIFIER.fullmatch(str(job.get(name, ""))):
                    raise EngineeringError("invalid_job", "工程作业标识无效。")
            lease = self.store.acquire_lease(
                job["task_id"], job["job_id"], "engineering_executor", process_info=process_identity()
            )
            self._lease = lease
            _, _, evidence = self.workspaces._paths(job["task_id"])
            directory = self.workspaces._managed(evidence / "jobs" / job["job_id"])
            if directory.exists():
                return {
                    "status": "state_unknown",
                    "executed": False,
                    "reason": "本作业已有派发记录，禁止自动重放。",
                    "artifacts": [],
                    "tree_stopped": True,
                }
            directory.mkdir(parents=True)
            artifacts.append(
                self._json_artifact(
                    directory,
                    "dispatch.json",
                    "dispatch",
                    {"job_id": job["job_id"], "action": action, "approval_binding": binding, "started_at": now()},
                )
            )
            self.store.assert_lease(lease)
            payload = job.get("payload") or {}
            workspace = job.get("workspace")
            current = job.get("current_delivery")
            if action == "prepare_workspace":
                if payload.get("adapter_id", ADAPTER_ID) != self.workspaces.adapter_id:
                    raise EngineeringError("adapter_unavailable", "仅开放固定可恢复样例。")
                executed = True
                workspace = self.workspaces.prepare(job["task_id"])
                self.store.assert_lease(lease)
                delivery = self.workspaces.snapshot_delivery(workspace, approval_binding=binding)
                result = {
                    "status": "succeeded",
                    "executed": True,
                    "workspace": workspace,
                    "delivery": delivery,
                    "tree_stopped": True,
                }
            elif not isinstance(workspace, dict) or not isinstance(current, dict):
                raise EngineeringError("workspace_missing", "缺少受管工作区或当前交付。")
            elif action == "apply_proposal":
                self.workspaces.verify_delivery(workspace, current)
                proposal = payload.get("proposal") or {}
                if (
                    proposal.get("approval_binding") != binding
                    or proposal.get("base_delivery_id") != current["delivery_id"]
                ):
                    raise EngineeringError("proposal_stale", "批准的提案不属于当前交付和计划。")
                materialized = self.workspaces.materialize_proposal(
                    workspace, proposal.get("patch_text", ""), list(self.workspaces.allowed_paths)
                )
                self.store.assert_lease(lease)
                executed = True
                delivery = self.workspaces.apply(
                    workspace,
                    materialized,
                    lease,
                    self.store.assert_lease,
                    approval_binding=binding,
                    parent_delivery_id=current["delivery_id"],
                )
                result = {"status": "succeeded", "executed": True, "delivery": delivery, "tree_stopped": True}
            elif action == "rollback":
                executed = True
                target = payload.get("delivery") or current
                delivery = self.workspaces.rollback(
                    workspace, target, lease, self.store.assert_lease, approval_binding=binding
                )
                result = {"status": "succeeded", "executed": True, "delivery": delivery, "tree_stopped": True}
            else:
                experiment = payload.get("experiment") or job.get("experiment")
                result = self.run_validation(
                    workspace,
                    current,
                    "unit_tests_v1" if action == "run_tests" else "synthetic_backtest_v1",
                    experiment,
                    lease,
                    emit=emit,
                    cancelled=cancelled,
                    directory=directory,
                )
                stopped = result["tree_stopped"]
            self.store.assert_lease(lease)
            result["artifacts"] = artifacts + result.get("artifacts", [])
            result["artifacts"].append(
                self._json_artifact(
                    directory,
                    "result-envelope.json",
                    "execution_result",
                    {key: value for key, value in result.items() if key != "artifacts"},
                )
            )
            self.workspaces.verify_artifacts(result["artifacts"])
            return result
        except Exception as exc:
            executed = executed or self._validation_started
            if isinstance(locals().get("result"), dict):
                known = {item.get("path") for item in artifacts}
                artifacts += [item for item in result.get("artifacts", []) if item.get("path") not in known]
            return {
                "status": "state_unknown" if executed else "blocked",
                "executed": executed,
                "reason": str(exc)
                if isinstance(exc, EngineeringError)
                else "工程阶段被拒绝或状态需要核查；未自动重跑。",
                "artifacts": artifacts,
                "tree_stopped": stopped and self._trees_confirmed,
            }
        finally:
            if lease is not None:
                self.store.release_lease(lease, confirmed_stopped=stopped and self._trees_confirmed)
            self._lease = None


EngineExecutor = EngineeringExecutor
