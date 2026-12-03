"""Bounded, shell-free CLI transport with process-tree ownership."""

from __future__ import annotations

import ctypes
import os
import queue
import signal
import subprocess
import threading
import time
from ctypes import wintypes

from collaboration.worker_runtime import process_identity

from .base import RunnerRequest, utc_now


class ProcessTree:
    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.handle = None
        self.owned = os.name != "nt"
        self.kill_on_close = False
        if os.name == "nt":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel.CreateJobObjectW.restype = wintypes.HANDLE
            kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel.TerminateJobObject.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            kernel.QueryInformationJobObject.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.c_void_p,
            ]
            kernel.QueryInformationJobObject.restype = wintypes.BOOL
            kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            kernel.SetInformationJobObject.restype = wintypes.BOOL
            self.kernel = kernel
            self.handle = kernel.CreateJobObjectW(None, None)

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
            # No breakaway flags: descendants remain in this non-inheritable job.
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            self.kill_on_close = bool(
                self.handle
                and kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            )
            self.owned = bool(
                self.kill_on_close
                and kernel.AssignProcessToJobObject(self.handle, wintypes.HANDLE(int(process._handle)))
            )

    def resume(self) -> bool:
        """Resume exactly the initial suspended thread after durable ownership."""
        if os.name != "nt":
            return self.owned
        if not self.owned or not self.kill_on_close:
            return False

        class ThreadEntry(ctypes.Structure):
            _fields_ = [
                ("size", wintypes.DWORD),
                ("usage", wintypes.DWORD),
                ("thread_id", wintypes.DWORD),
                ("process_id", wintypes.DWORD),
                ("base_priority", wintypes.LONG),
                ("delta_priority", wintypes.LONG),
                ("flags", wintypes.DWORD),
            ]

        kernel = self.kernel
        kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]
        kernel.Thread32First.restype = wintypes.BOOL
        kernel.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]
        kernel.Thread32Next.restype = wintypes.BOOL
        kernel.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenThread.restype = wintypes.HANDLE
        kernel.ResumeThread.argtypes = [wintypes.HANDLE]
        kernel.ResumeThread.restype = wintypes.DWORD
        snapshot = kernel.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
        if snapshot in (None, ctypes.c_void_p(-1).value):
            return False
        identifiers = []
        try:
            entry = ThreadEntry()
            entry.size = ctypes.sizeof(entry)
            available = kernel.Thread32First(snapshot, ctypes.byref(entry))
            while available:
                if entry.process_id == self.process.pid:
                    identifiers.append(entry.thread_id)
                available = kernel.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snapshot)
        if len(identifiers) != 1:
            return False
        thread = kernel.OpenThread(0x2, False, identifiers[0])  # THREAD_SUSPEND_RESUME
        if not thread:
            return False
        try:
            return kernel.ResumeThread(thread) == 1
        finally:
            kernel.CloseHandle(thread)

    def empty(self) -> bool:
        if not self.owned:
            return False
        if os.name == "nt":

            class Accounting(ctypes.Structure):
                _fields_ = [
                    ("User", ctypes.c_longlong),
                    ("Kernel", ctypes.c_longlong),
                    ("PeriodUser", ctypes.c_longlong),
                    ("PeriodKernel", ctypes.c_longlong),
                    ("Faults", wintypes.DWORD),
                    ("Total", wintypes.DWORD),
                    ("Active", wintypes.DWORD),
                    ("Terminated", wintypes.DWORD),
                ]

            info = Accounting()
            return (
                bool(
                    self.kernel.QueryInformationJobObject(self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None)
                )
                and info.Active == 0
            )
        try:
            os.killpg(self.process.pid, 0)
            return False
        except ProcessLookupError:
            return True
        except OSError:
            return False

    def stop(self) -> bool:
        if self.owned:
            if os.name == "nt":
                self.kernel.TerminateJobObject(self.handle, 1)
            else:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        else:
            try:
                self.process.kill()
            except OSError:
                pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            return False
        if not self.owned:
            return False
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.empty():
                return True
            time.sleep(0.02)
        return False

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def run_process(
    command: list[str], environment: dict[str, str], request: RunnerRequest, input_text: str, consume, emit, cancelled
) -> dict:
    if cancelled():
        emit({"type": "process_tree.stopped", "pid": None, "tree_stopped": True, "status": "not_started"})
        return {"status": "cancelled", "exit_code": None, "reason": "启动前已取消。"}
    try:
        request.work_dir.mkdir(parents=True, exist_ok=True)
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=request.work_dir,
            env=environment,
            shell=False,
            creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | 0x4)
            if os.name == "nt"
            else 0,
            start_new_session=os.name != "nt",
        )
    except OSError:
        emit({"type": "process_tree.stopped", "pid": None, "tree_stopped": True, "status": "not_started"})
        return {"status": "failed", "exit_code": None, "reason": "原生讨论程序未能启动。"}
    tree = None
    tree_identity = {}
    events = queue.Queue(maxsize=64)
    stopping = threading.Event()
    started = time.monotonic()
    stderr = bytearray()
    output_size = 0
    channel_bytes = {"stdout": 0, "stderr": 0}
    stdout_pending = bytearray()
    readers_done = set()

    def put(item):
        while not stopping.is_set():
            try:
                events.put(item, timeout=0.05)
                return
            except queue.Full:
                pass

    def read(stream, name):
        try:
            while chunk := stream.read1(4096):
                put((name, chunk))
        finally:
            put((name, None))

    def write():
        try:
            process.stdin.write(input_text.encode("utf-8"))
            process.stdin.close()
        except (OSError, ValueError):
            put(("input_error", None))

    try:
        tree = ProcessTree(process)
        if not tree.owned:
            tree.stop()
            return {
                "status": "dispatch_unknown",
                "exit_code": process.poll(),
                "reason": "无法建立进程树控制，未发送讨论内容。",
            }
        owner, identity = process_identity(), process_identity(process.pid)
        if not owner.get("start_token") or not identity.get("start_token"):
            return {
                "status": "dispatch_unknown",
                "exit_code": process.poll(),
                "reason": "无法核实受管进程启动身份，未发送讨论内容。",
            }
        # Technical process times deliberately avoid secret-like *_token keys.
        tree_identity = {
            "process_created_at": identity["start_token"],
            "tree_owner": {"pid": owner["pid"], "process_created_at": owner["start_token"]},
            "owner_process_created_at": owner["start_token"],
            "tree_control": "windows_job_kill_on_close_v1" if os.name == "nt" else "process_group_v1",
            "assignment_before_resume": os.name == "nt" and tree.kill_on_close,
        }
        # Persistence must succeed while the Windows main thread is still suspended.
        emit(
            {
                "type": "process_started",
                "pid": process.pid,
                "executable": command[0],
                "started_at": utc_now(),
                **tree_identity,
            }
        )
        if os.name == "nt" and not tree.resume():
            return {
                "status": "dispatch_unknown",
                "exit_code": process.poll(),
                "reason": "受管进程无法安全恢复主线程，未发送讨论内容。",
            }
        for stream, name in ((process.stdout, "stdout"), (process.stderr, "stderr")):
            threading.Thread(target=read, args=(stream, name), daemon=True).start()
        threading.Thread(target=write, daemon=True).start()
        while True:
            if cancelled():
                confirmed = tree.stop()
                return {
                    "status": "cancelled" if confirmed else "dispatch_unknown",
                    "exit_code": process.poll(),
                    "reason": "受管讨论进程树已退出。" if confirmed else "进程树停止状态未能确认。",
                }
            if time.monotonic() - started >= request.timeout_seconds:
                confirmed = tree.stop()
                return {
                    "status": "dispatch_unknown",
                    "exit_code": process.poll(),
                    "tree_stopped": confirmed,
                    "reason": "讨论超时，远端是否完成未知，未自动重试。",
                }
            try:
                name, chunk = events.get(timeout=0.05)
            except queue.Empty:
                if process.poll() is not None and {"stdout", "stderr"} <= readers_done:
                    break
                continue
            if name == "input_error":
                tree.stop()
                return {
                    "status": "dispatch_unknown",
                    "exit_code": process.poll(),
                    "reason": "讨论输入中断，接收情况未知。",
                }
            if chunk is None:
                readers_done.add(name)
                continue
            channel_bytes[name] += len(chunk)
            output_size += len(chunk)
            if output_size > request.max_output_bytes:
                tree.stop()
                return {
                    "status": "dispatch_unknown",
                    "exit_code": process.poll(),
                    "reason": "讨论输出达到上限，已停止本地接收，远端结果未知。",
                }
            if name == "stderr":
                stderr.extend(chunk)
                continue
            stdout_pending.extend(chunk)
            while b"\n" in stdout_pending:
                line, _, remainder = stdout_pending.partition(b"\n")
                stdout_pending = bytearray(remainder)
                if not consume(line.decode("utf-8", errors="replace")):
                    confirmed = tree.stop()
                    return {
                        "status": "failed" if confirmed else "dispatch_unknown",
                        "exit_code": process.poll(),
                        "tree_stopped": confirmed,
                        "reason": "检测到不允许的工具请求或配置，讨论已停止。"
                        if confirmed
                        else "工具请求已阻断，但进程树退出未确认。",
                    }
        if stdout_pending and not consume(stdout_pending.decode("utf-8", errors="replace")):
            tree.stop()
            return {"status": "failed", "exit_code": process.poll(), "reason": "检测到不允许的工具请求，讨论已停止。"}
        clean_tree = tree.empty() or tree.stop()
        if not clean_tree:
            return {
                "status": "dispatch_unknown",
                "exit_code": process.poll(),
                "reason": "原生主进程退出，但子进程状态未确认。",
            }
        return {"status": "exited", "exit_code": process.wait(timeout=1), "stderr": bytes(stderr), "tree_stopped": True}
    finally:
        stopping.set()
        confirmed = False
        try:
            if tree is not None:
                confirmed = tree.empty() or tree.stop()
            else:
                process.kill()
                process.wait(timeout=3)
        finally:
            if tree is not None:
                tree.close()
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
            emit(
                {
                    "type": "process_tree.stopped",
                    "pid": process.pid,
                    "tree_stopped": confirmed,
                    "status": "stopped" if confirmed else "unknown",
                    "stdout_bytes": channel_bytes["stdout"],
                    "stderr_bytes": channel_bytes["stderr"],
                    **tree_identity,
                }
            )
