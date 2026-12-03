"""A single local worker lock, process identity, and lightweight supervision."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_status_write_lock = threading.Lock()


def process_identity(pid: int | None = None) -> dict[str, Any]:
    pid = os.getpid() if pid is None else pid
    identity: dict[str, Any] = {"pid": pid, "start_token": None, "exists": None}
    if type(pid) is not int or pid <= 0:
        return identity
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                exit_code = wintypes.DWORD()
                if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return identity
                if exit_code.value != 259:
                    identity["exists"] = False
                    return identity
                identity["exists"] = True
                creation, exit_time, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
                if kernel.GetProcessTimes(
                    handle,
                    ctypes.byref(creation),
                    ctypes.byref(exit_time),
                    ctypes.byref(kernel_time),
                    ctypes.byref(user_time),
                ):
                    identity["start_token"] = str((creation.dwHighDateTime << 32) | creation.dwLowDateTime)
            finally:
                kernel.CloseHandle(handle)
        elif ctypes.get_last_error() in {87, 1168}:
            identity["exists"] = False
    else:
        try:
            if not Path("/proc").is_dir():
                # On non-Linux POSIX, signal zero only checks existence. We
                # still cannot prove a reusable start identity on this path.
                os.kill(pid, 0)
                identity["exists"] = True
                return identity
            # Linux starttime is the field following a potentially space-containing comm.
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            identity["start_token"] = fields[19]
            identity["exists"] = True
        except FileNotFoundError:
            identity["exists"] = False
        except ProcessLookupError:
            identity["exists"] = False
        except (OSError, IndexError):
            pass
    return identity


def recorded_process_check(recorded, observed=None) -> dict[str, Any]:
    """Distinguish positive absence/PID reuse from an unreadable process.

    Access denied, malformed identities and failed OS queries never prove that
    an earlier process stopped. A recorded start token is needed to use PID
    reuse as positive evidence; an absent PID is sufficient on its own.
    """
    if not isinstance(recorded, dict) or type(recorded.get("pid")) is not int or recorded["pid"] <= 0:
        return {"recorded": recorded, "observed": {}, "stopped": False, "reason": "recorded_identity_missing"}
    if observed is None:
        observed = process_identity(recorded["pid"])
    if not isinstance(observed, dict):
        observed = {}
    def valid_token(value):
        return isinstance(value, str) and value.isascii() and value.isdecimal()

    token = next((value for value in (recorded.get("start_token"), recorded.get("process_created_at"))
                  if valid_token(value)), None)
    current = observed.get("start_token")
    if observed.get("pid") != recorded["pid"]:
        stopped, reason = False, "process_identity_unverified"
    elif observed.get("exists") is False:
        stopped, reason = True, "pid_absent"
    elif observed.get("exists") is True and valid_token(current) and valid_token(token):
        stopped, reason = current != token, "pid_reused" if current != token else "same_process_alive"
    else:
        stopped, reason = False, "process_identity_unverified"
    return {"recorded": recorded, "observed": observed, "stopped": stopped, "reason": reason}


def worker_directory(project_root: str | Path) -> Path:
    return Path(project_root).resolve() / "collaboration_data"


def _namespace(value: str) -> str:
    if value not in {"conversation", "engineering"}:
        raise ValueError("Unknown local worker namespace.")
    return value


class WorkerLock:
    """Kernel-held lock; a PID text file alone never grants worker ownership."""

    def __init__(self, project_root: str | Path, *, namespace: str = "conversation"):
        self.path = worker_directory(project_root) / f"{_namespace(namespace)}_worker.lock"
        self.stream = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            stream.close()
            return False
        self.stream = stream
        return True

    def close(self) -> None:
        stream, self.stream = self.stream, None
        if stream is None:
            return
        try:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()


def write_worker_status(project_root: str | Path, value: dict[str, Any], *, namespace: str = "conversation") -> bool:
    root = worker_directory(project_root)
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / f".worker-status-{uuid.uuid4().hex}.json"
    value = {**value, "heartbeat_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=True) + "\n", encoding="utf-8")
        with _status_write_lock:
            for attempt in range(8):
                try:
                    os.replace(temporary, root / f"{_namespace(namespace)}_worker.json")
                    return True
                except PermissionError:
                    # Windows readers may briefly hold a handle without delete sharing.
                    # This heartbeat is advisory; never lose an active model result over it.
                    if attempt == 7:
                        return False
                    time.sleep(0.02)
    finally:
        temporary.unlink(missing_ok=True)


def worker_status(project_root: str | Path, *, namespace: str = "conversation") -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "status": "offline",
        "scope": "manual_restricted_sample" if _namespace(namespace) == "engineering" else "discussion_only",
    }
    try:
        recorded = json.loads(
            (worker_directory(project_root) / f"{_namespace(namespace)}_worker.json").read_text(encoding="utf-8")
        )
        current = process_identity(int(recorded["pid"]))
        age = time.time() - dt.datetime.fromisoformat(recorded["heartbeat_at"]).timestamp()
        alive = current["start_token"] is not None and current["start_token"] == recorded.get("start_token")
        result.update(
            {
                key: recorded[key]
                for key in ("worker_id", "pid", "started_at", "heartbeat_at", "active_job_id", "status")
                if key in recorded
            }
        )
        result["available"] = alive and -5 <= age <= 20 and recorded.get("status") not in {"stopped", "error"}
        if not result["available"]:
            result["status"] = "offline"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return result


class WorkerSupervisor:
    """Launch a separate worker process; closing a browser has no effect on it."""

    def __init__(self, project_root: str | Path, source_root: str | Path, *, namespace: str = "conversation"):
        self.project_root = Path(project_root).resolve()
        self.source_root = Path(source_root).resolve()
        self.namespace = _namespace(namespace)
        self.process = None
        self.log = None

    def start(self) -> None:
        if worker_status(self.project_root, namespace=self.namespace)["available"]:
            return
        directory = worker_directory(self.project_root)
        directory.mkdir(parents=True, exist_ok=True)
        self.log = (directory / f"{self.namespace}_worker.log").open("ab")
        module = "collaboration.engineering_worker" if self.namespace == "engineering" else "collaboration.worker"
        command = [
            sys.executable,
            "-B",
            "-m",
            module,
            "--root",
            str(self.project_root),
            "--source-root",
            str(self.source_root),
        ]
        try:
            self.process = subprocess.Popen(
                command,
                cwd=self.source_root,
                stdin=subprocess.DEVNULL,
                stdout=self.log,
                stderr=self.log,
                shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except BaseException:
            self.log.close()
            self.log = None
            raise

    def close(self) -> None:
        # Graceful server shutdown leaves a busy worker to finish its bounded turn.
        # A subsequent server reuses its verified heartbeat, rather than spawning a second owner.
        if self.process is not None and self.process.poll() is not None:
            self.process.wait()
        if self.log is not None:
            self.log.close()
            self.log = None
