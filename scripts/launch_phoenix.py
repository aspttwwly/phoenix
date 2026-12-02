"""One local entry for the current Web board, with an explicit sample and desktop fallback."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class LaunchTarget:
    project_root: Path
    data_root: Path
    port: int
    mode: str
    board_path: str
    workers_enabled: bool
    project_id: str = ""
    task_id: str = ""

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def url(self):
        return self.base_url + self.board_path

    @property
    def identity(self):
        def digest(path):
            return hashlib.sha256(str(path).casefold().encode()).hexdigest()

        return {
            "product": "phoenix-local-launcher-v1",
            "project_key": digest(self.project_root),
            "data_key": digest(self.data_root),
            "mode": self.mode,
            "workers_enabled": self.workers_enabled,
        }


def configured_board_entry(root: Path):
    """Select an existing local board only; this file grants no task authority."""
    config = root / "phoenix_board.json"
    try:
        info = config.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError("Invalid phoenix_board.json; no fallback board was selected. " + str(exc)) from exc
    try:
        if (
            not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_nlink != 1
            or info.st_size > 65536
        ):
            raise ValueError("The board entry must be a small, unlinked JSON file.")
        with config.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("The board entry is too large.")
        entry = json.loads(raw.decode("utf-8-sig"))
        if (
            not isinstance(entry, dict)
            or set(entry) != {"schema", "data_root", "port"}
            or entry.get("schema") != "phoenix_board_entry_v1"
            or type(entry.get("port")) is not int
            or not 1 <= entry["port"] <= 65535
        ):
            raise ValueError("The board entry schema or port is invalid.")
        relative = entry["data_root"]
        if (
            not isinstance(relative, str)
            or not relative
            or len(relative) > 2048
            or relative != relative.strip()
            or any(character in relative for character in ("\\", ":", "\x00"))
            or Path(relative).is_absolute()
            or any(part in {"", ".."} for part in relative.split("/"))
        ):
            raise ValueError("The board data root must use a confined relative path with forward slashes.")
        data_root = root / relative
        database = data_root / "collaboration_data/phoenix.sqlite3"
        current = root
        for part in database.relative_to(root).parts:
            current = current / part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("The board data path cannot contain links or junctions.")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("The board data root must contain an unlinked existing database.")
        data_root = data_root.resolve()
        data_root.relative_to(root)
        return {"data_root": data_root, "port": entry["port"]}
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise ValueError("Invalid phoenix_board.json; no fallback board was selected. " + str(exc)) from exc


def launch_target(project_root: Path, *, demo=False, pilot=False, studio=False, port=None, no_workers=False, data_root=None):
    root = project_root.resolve()
    if (demo and pilot) or ((demo or pilot) and data_root is not None):
        raise ValueError("Choose only one of --demo, --pilot or --data-root.")
    entry = configured_board_entry(root) if not demo and not pilot and data_root is None else None
    if entry:
        data_root = entry["data_root"]
        if port is None:
            port = entry["port"]
    if pilot:
        data_root = root / ".model_committee_backups/p5_preview"
    data_root = (root / Path(data_root)).resolve() if data_root is not None else ((root / ".model_committee_backups/p3_preview").resolve() if demo else root)
    if not data_root.is_relative_to(root):
        raise ValueError("The sample data directory must remain inside this Phoenix folder.")
    isolated = not demo and data_root != root
    if isolated and not (data_root / "collaboration_data" / "phoenix.sqlite3").is_file():
        raise ValueError("The selected data root must contain an existing collaboration database.")
    from collaboration.recovery_guard import recovery_status

    workers_allowed = recovery_status(data_root)["workers_allowed"]
    selected_port = port if port is not None else (8782 if pilot else 8769 if demo else 8780 if isolated else 8000)
    if type(selected_port) is not int or not 1 <= selected_port <= 65535:
        raise ValueError("Port must be an integer between 1 and 65535.")
    project_id, task_id = "", ""
    pointer = data_root / "seed-receipt.json" if pilot else root / ".model_committee_backups/p3_verification/sample.json"
    if (demo or pilot) and pointer.is_file() and not pointer.is_symlink() and pointer.stat().st_size <= 131072:
        try:
            sample = json.loads(pointer.read_text(encoding="utf-8-sig"))
            if (
                isinstance(sample, dict)
                and (not pilot or sample.get("schema") == "phoenix_p5_preparation_seed_receipt_v1")
                and (not pilot or sample.get("adapter_id") == "research_integrity_pilot_v1")
                and re.fullmatch(r"prj_[a-f0-9]{32}", str(sample.get("project_id", "")))
                and re.fullmatch(r"task_[a-f0-9]{32}", str(sample.get("task_id", "")))
            ):
                project_id, task_id = sample["project_id"], sample["task_id"]
        except (OSError, ValueError):
            pass
    if pilot and not task_id:
        raise ValueError("Prepared pilot registration is missing or invalid. No task or approval was created; check the saved P5 preparation receipt.")
    query = "?" + urllib.parse.urlencode({"project_id": project_id, "task_id": task_id}) if task_id else ""
    board_path = "/studio" if (studio and not demo and not pilot) else (
        "/tasks" + query if pilot or entry else "/operations" if isolated else "/tasks" + query
    )
    return LaunchTarget(
        root,
        data_root,
        selected_port,
        "demo" if demo else "isolated" if isolated else "daily",
        board_path,
        not no_workers and workers_allowed,
        project_id,
        task_id,
    )


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def read_local_json(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password:
        return None
    headers = {"Accept": "application/json"}
    if parsed.path.startswith("/api/collaboration/") and os.environ.get("PHOENIX_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["PHOENIX_API_KEY"]
    request = urllib.request.Request(url, headers=headers)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args, **_kwargs):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=1) as response:
            raw = response.read(2_097_153)
        return json.loads(raw) if len(raw) <= 2_097_152 else None
    except (OSError, ValueError):
        return None


_FINGERPRINT_FILES = (
    "web/api/app.py",
    "web/api/routers/studio.py",
    "collaboration/studio_service.py",
    "collaboration/strategy_factory.py",
    "collaboration/studio_verifiers.py",
    "web/frontend/dist/index.html",
)


def compute_code_fingerprint(root: Path) -> str:
    """Fast mtime+size fingerprint of key backend/frontend build artifacts to detect stale running servers."""
    h = hashlib.sha256()
    found = 0
    for rel in _FINGERPRINT_FILES:
        fp = root / rel
        if fp.is_file():
            st = fp.stat()
            h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
            found += 1
    assets_dir = root / "web/frontend/dist/assets"
    if assets_dir.is_dir():
        for pattern in ("index-*.js", "StudioView-*.js", "StudioView-*.css"):
            for fp in sorted(assets_dir.glob(pattern)):
                if fp.is_file():
                    st = fp.stat()
                    h.update(f"assets/{fp.name}:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
                    found += 1
    return h.hexdigest()[:16] if found else "none"


def existing_instance(target, read_json=None):
    read_json = read_json or read_local_json
    identity = read_json(target.base_url + "/api/launcher/status")
    fields = ("product", "project_key", "data_key", "mode")
    if isinstance(identity, dict) and all(identity.get(field) == target.identity[field] for field in fields):
        return True
    # The saved pair identifies the running P3 preview predating this marker.
    if target.mode == "demo" and target.task_id:
        task = read_json(target.base_url + "/api/collaboration/tasks/" + target.task_id)
        return (
            isinstance(task, dict)
            and task.get("task_id") == target.task_id
            and task.get("project_id") == target.project_id
        )
    return False


def instance_is_stale(target, read_json=None) -> bool:
    """Return True if a running verified instance predates current code_fingerprint on disk."""
    read_json = read_json or read_local_json
    runtime = read_json(target.base_url + "/api/launcher/runtime")
    if not isinstance(runtime, dict):
        return True
    running_fp = str(runtime.get("code_fingerprint") or "")
    current_fp = compute_code_fingerprint(target.project_root)
    return running_fp != current_fp


def _find_listening_pid_windows(port: int) -> int | None:
    try:
        proc = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except OSError:
        return None
    needle = f"127.0.0.1:{port}"
    any_needle = f"0.0.0.0:{port}"
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            if parts[1] in (needle, any_needle) and parts[4].isdigit():
                pid = int(parts[4])
                if pid > 0 and pid != os.getpid():
                    return pid
    return None


def stop_verified_instance(target, read_json=None, *, timeout: float = 6.0) -> bool:
    """Safely terminate ONLY an already-verified matching Phoenix instance on target.port and wait for port release."""
    read_json = read_json or read_local_json
    runtime = read_json(target.base_url + "/api/launcher/runtime")
    pid = runtime.get("pid") if isinstance(runtime, dict) and isinstance(runtime.get("pid"), int) else None
    if (pid is None or pid <= 0 or pid == os.getpid()) and os.name == "nt":
        pid = _find_listening_pid_windows(target.port)
    if pid is None or pid <= 0 or pid == os.getpid():
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=6, check=False)
        else:
            import signal

            os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.monotonic() + max(0.5, float(timeout))
    while time.monotonic() < deadline:
        if not port_in_use(target.port):
            return True
        time.sleep(0.15)
    return not port_in_use(target.port)


def missing_requirements(root, *, desktop=False):
    required = ("tkinter",) if desktop else ("fastapi", "uvicorn")
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if desktop:
        if not (root / "model_committee_gui.py").is_file():
            missing.append("model_committee_gui.py")
    elif not (root / "web/frontend/dist/index.html").is_file():
        missing.append("web/frontend/dist/index.html (run the frontend build first)")
    return missing


def configure_app(target):
    if str(target.project_root) not in sys.path:
        sys.path.insert(0, str(target.project_root))
    from fastapi.responses import JSONResponse

    from web.api.app import app

    app.state.conversation_data_root = target.data_root
    app.state.conversation_worker_enabled = target.workers_enabled
    app.state.engineering_worker_enabled = target.workers_enabled
    if target.data_root != target.project_root:
        from collaboration.engineering_store import EngineeringStore
        from web.api.routers.collaboration import get_collaboration_store

        store = EngineeringStore(target.data_root)
        app.dependency_overrides[get_collaboration_store] = lambda: store

    boot_fingerprint = compute_code_fingerprint(target.project_root)

    @app.middleware("http")
    async def launcher_identity(request, call_next):
        if request.method == "GET" and request.url.path == "/api/launcher/status":
            return JSONResponse(target.identity)
        if request.method == "GET" and request.url.path == "/api/launcher/runtime":
            return JSONResponse(
                {
                    "pid": os.getpid(),
                    "code_fingerprint": boot_fingerprint,
                }
            )
        if (
            target.mode != "daily"
            and request.method not in {"GET", "HEAD", "OPTIONS"}
            and not request.url.path.startswith("/api/collaboration/")
        ):
            return JSONResponse(
                status_code=403,
                content={
                    "detail": {
                        "code": "restricted_sample",
                        "message": "独立入口仅开放协作记录、讨论和已登记工程适配；不会合并日常数据。",
                    }
                },
            )
        return await call_next(request)

    return app


def open_when_ready(target):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if existing_instance(target):
            webbrowser.open(target.url)
            return
        time.sleep(0.25)


def main(argv=None, *, project_root=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--demo", action="store_true", help="Open the separate saved P3 sample (default port 8769)")
    modes.add_argument("--pilot", action="store_true", help="Open the prepared P5 engineering pilot without approving or dispatching anything (default port 8782)")
    modes.add_argument("--desktop", action="store_true", help="Open the legacy desktop interface as a fallback")
    parser.add_argument("--studio", action="store_true", help="Open the Phoenix Research Studio (/studio) directly")
    parser.add_argument("--restart", action="store_true", help="Safely restart an existing verified Phoenix instance on the same port")
    parser.add_argument("--restart-if-stale", action="store_true", help="Automatically restart a verified Phoenix instance only when code on disk changed")
    parser.add_argument("--port", type=int, help="Web port (default daily: 8000; sample: 8769)")
    parser.add_argument("--no-workers", action="store_true", help="Do not start model/engineering queue workers")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser automatically")
    parser.add_argument("--data-root", type=Path, help="Open an existing isolated/restored data directory inside this project")
    parser.add_argument(
        "--check", action="store_true", help="Only inspect dependencies and port; never start a server or queue"
    )
    args = parser.parse_args(argv)
    root = Path(project_root or ROOT).resolve()
    missing = missing_requirements(root, desktop=args.desktop)
    if missing:
        print("Phoenix could not start. Missing: " + ", ".join(missing))
        return 2
    if args.desktop:
        if args.check:
            print("Desktop fallback is available; no interface or job was started.")
            return 0
        return subprocess.run(
            [sys.executable, "-B", str(root / "model_committee_gui.py")], cwd=root, check=False
        ).returncode
    try:
        target = launch_target(root, demo=args.demo, pilot=args.pilot, studio=args.studio, port=args.port, no_workers=args.no_workers, data_root=args.data_root)
    except ValueError as error:
        print(str(error))
        return 2
    occupied = port_in_use(target.port)
    reusable = existing_instance(target) if occupied else False
    print("Phoenix prepared engineering pilot (data isolated; stages remain manual)" if args.pilot else "Phoenix daily board" if target.mode == "daily" else "Phoenix isolated workspace (daily data is not merged)")
    print("  Data: " + str(target.data_root))
    print("  Board: " + target.url)
    print(
        "  Queue workers: "
        + (
            "enabled; stages still require explicit owner requests"
            if target.workers_enabled
            else "not started by this launcher"
        )
    )
    if args.check:
        print("Check only: no server, worker, model or engineering command was started.")
    if occupied and not reusable:
        print(
            f"Port {target.port} is occupied by an unverified service. No process was stopped. Close that service or choose --port."
        )
        return 2
    if args.check:
        print("Existing matching instance can be reused." if reusable else "The selected port is available.")
        return 0
    if reusable:
        should_restart = bool(args.restart) or (bool(args.restart_if_stale) and instance_is_stale(target))
        if should_restart:
            reason = "--restart" if args.restart else "code updated on disk"
            print(f"Stopping stale verified Phoenix instance on port {target.port} ({reason})...")
            if not stop_verified_instance(target):
                print(f"Could not release port {target.port}; please close the existing Phoenix window and retry.")
                return 2
        else:
            print("Reusing the existing instance; its current worker settings remain unchanged.")
            if not args.no_browser:
                webbrowser.open(target.url)
            return 0
    app = configure_app(target)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(target,), daemon=True).start()
    import uvicorn

    worker_variables = ("PHOENIX_CONVERSATION_WORKER", "PHOENIX_ENGINEERING_WORKER")
    previous = {name: os.environ.get(name) for name in worker_variables}
    for name in worker_variables:
        os.environ[name] = "1" if target.workers_enabled else "0"
    try:
        uvicorn.run(app, host="127.0.0.1", port=target.port, proxy_headers=False)
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
