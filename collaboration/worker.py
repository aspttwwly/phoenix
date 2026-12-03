"""Persistent, discussion-only worker. Run separately from the HTTP request loop."""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import signal
import threading
import time
import uuid
from pathlib import Path

from .redaction import redact
from .worker_runtime import WorkerLock, process_identity, write_worker_status


class ConversationWorker:
    def __init__(self, store, source_root: str | Path, *, runner_factory=None, profile_loader=None):
        self.store = store
        self.source_root = Path(source_root).resolve()
        self.runner_factory = runner_factory
        self.profile_loader = profile_loader
        self.worker_id = "worker_" + uuid.uuid4().hex
        self.identity = process_identity()
        self.started_at = dt.datetime.now(dt.timezone.utc).isoformat()
        self.stop_requested = threading.Event()
        self.active_job_id = None
        self.heartbeat_stop = threading.Event()

    def _status(self, status: str) -> None:
        write_worker_status(self.store.project_root, {
            **self.identity, "worker_id": self.worker_id, "started_at": self.started_at,
            "active_job_id": self.active_job_id, "status": status, "scope": "discussion_only",
        })

    def _heartbeat(self) -> None:
        while not self.heartbeat_stop.wait(2):
            try:
                self._status("busy" if self.active_job_id else "idle")
            except OSError:
                self.stop_requested.set()

    def request_stop(self, *_args) -> None:
        self.stop_requested.set()

    def _profile(self, job):
        from runners.profiles import load_profiles

        loader = self.profile_loader or load_profiles
        snapshot = job["session"]["profile_snapshot"]
        profile = next(
            (item for item in loader(self.source_root) if item.get("profile_id") == snapshot["profile_id"]), None
        )
        if profile is None or not profile.get("enabled"):
            raise ValueError("Discussion profile is unavailable; no model was dispatched.")
        if profile.get("fingerprint") != snapshot.get("fingerprint"):
            raise ValueError("Discussion profile changed; create an explicit replacement session.")
        if profile.get("capabilities", {}).get("read_only") != "supported":
            raise ValueError("Discussion-only permission verification is missing.")
        if job["session"]["role"] not in profile.get("roles", []):
            raise ValueError("Discussion profile no longer matches this role.")
        return profile

    def run_once(self) -> bool:
        from runners.base import RunnerRequest
        from runners.factory import create_runner

        job = self.store.claim_next(self.worker_id, process_info=self.identity)
        if not job:
            return False
        self.active_job_id = job["job_id"]
        self._status("busy")
        started = time.monotonic()
        dispatched = False
        try:
            profile = self._profile(job)
            packet = self.store.build_work_package(job["job_id"])
            session_id = job["session_id"]
            if not session_id or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for character in session_id):
                raise ValueError("Invalid managed discussion workspace.")
            work_dir = self.store.root / "agent_workspaces" / session_id
            work_dir.resolve().relative_to(self.store.root.resolve())
            work_dir.mkdir(parents=True, exist_ok=True)
            evidence_dir = self.store.root / "conversation_evidence"
            evidence_dir.mkdir(parents=True, exist_ok=True)
            evidence = evidence_dir / (job["run_id"] + ".input.json")
            evidence.resolve().relative_to(evidence_dir.resolve())
            evidence.write_text(json.dumps(redact(packet), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            request = RunnerRequest(
                run_id=job["run_id"], task_id=job["task_id"], session_id=session_id,
                role=job["session"]["role"], profile=profile,
                native_session_id=job["session"].get("native_session_id"),
                prompt=packet["prompt"], messages=packet["messages"], work_dir=work_dir,
                timeout_seconds=int(job.get("timeout_seconds", 120)),
                max_output_bytes=1_048_576 if str(job["message"].get("actor", "")).startswith("engineering-worker:") else 262144,
                data_root=self.store.project_root,
            )
            runner = (self.runner_factory or create_runner)(profile, self.source_root)

            def cancelled():
                current = self.store.get_conversation_job(job["job_id"])
                return self.stop_requested.is_set() or current["status"] == "cancel_requested"

            def emit(event):
                if not isinstance(event, dict):
                    return
                # Adapter-defined structured fields only; no prompt or credential environments.
                allowed = {
                    "type", "text", "error", "native_session_id", "actual_model", "provider", "usage",
                    "pid", "executable", "started_at", "start_token", "exit_code", "status", "reason",
                    "message_id", "event_id", "native_event_id",
                    "tree_stopped", "tree_control", "tree_owner", "stdout_bytes", "stderr_bytes",
                    "assignment_before_resume", "process_created_at", "owner_process_created_at",
                }
                filtered = {key: value for key, value in event.items() if key in allowed}
                if filtered.get("type") == "native_session":
                    filtered["type"] = "session.bound"
                elif filtered.get("type") == "assistant_delta":
                    filtered["type"] = "output.delta"
                elif filtered.get("type") == "process_started" and type(filtered.get("pid")) is int:
                    filtered["start_token"] = process_identity(filtered["pid"]).get("start_token")
                self.store.append_runner_event(job["job_id"], redact(filtered))

            if cancelled():
                result = {"status": "cancelled", "text": "", "error": "Cancelled before model dispatch.", "executed": False}
            else:
                # This write precedes the external effect. A crash after it is never retried automatically.
                self.store.mark_dispatched(job["job_id"], process_info=self.identity)
                dispatched = True
                outcome = runner.run(request, emit, cancelled)
                result = dataclasses.asdict(outcome) if dataclasses.is_dataclass(outcome) else dict(outcome)
            self.store.finish_job(job["job_id"], redact(result), time.monotonic() - started)
        except Exception as exc:
            # Losing the external result is different from a known rejection before dispatch.
            cancelled_before_dispatch = False
            if not dispatched:
                current = self.store.get_conversation_job(job["job_id"])
                cancelled_before_dispatch = current["status"] == "cancel_requested"
            self.store.finish_job(job["job_id"], {
                "status": "dispatch_unknown" if dispatched else ("cancelled" if cancelled_before_dispatch else "failed"),
                "text": "",
                "error": redact(str(exc))[:2000], "executed": None if dispatched else False,
            }, time.monotonic() - started)
        finally:
            self.active_job_id = None
            self._status("idle")
        return True

    def run(self, *, once: bool = False) -> int:
        lock = WorkerLock(self.store.project_root)
        if not lock.acquire():
            return 0
        heartbeat = threading.Thread(target=self._heartbeat, name="conversation-heartbeat", daemon=True)
        try:
            # The kernel lock proves no other worker owns the queue. Old external calls may
            # still exist, so interrupted dispatches become unknown instead of being replayed.
            self.store.recover_interrupted()
            self._status("idle")
            heartbeat.start()
            while not self.stop_requested.is_set():
                processed = self.run_once()
                if once:
                    break
                if not processed:
                    self.stop_requested.wait(0.5)
            return 0
        finally:
            self.heartbeat_stop.set()
            if heartbeat.is_alive():
                heartbeat.join(timeout=3)
            self._status("stopped")
            lock.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Collaboration data project root.")
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    source = args.source_root.resolve(strict=True)
    data_root = args.root.resolve()
    data_root.relative_to(source)
    # The standalone discussion process must use the same policy-aware store
    # as the HTTP and engineering processes. Its engineering parent/lease
    # checks keep larger code packets bounded without widening ordinary chats.
    from .engineering_store import EngineeringStore

    worker = ConversationWorker(EngineeringStore(data_root), source)
    signal.signal(signal.SIGINT, worker.request_stop)
    signal.signal(signal.SIGTERM, worker.request_stop)
    raise SystemExit(worker.run(once=args.once))


if __name__ == "__main__":
    main()
