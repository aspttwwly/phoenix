"""Separate durable worker for one explicitly requested engineering stage at a time."""

from __future__ import annotations

import argparse
import signal
import threading
import time
from pathlib import Path

from .engineering_model_jobs import ROLES, EngineeringModelJobs
from .worker import ConversationWorker
from .worker_runtime import WorkerLock, write_worker_status


class EngineeringWorker(ConversationWorker):
    def _status(self, status):
        write_worker_status(
            self.store.project_root,
            {
                **self.identity,
                "worker_id": self.worker_id,
                "started_at": self.started_at,
                "active_job_id": self.active_job_id,
                "status": status,
                "scope": "manual_restricted_sample",
            },
            namespace="engineering",
        )

    def run_once(self):
        from .engineering_executor import EngineeringExecutor

        job = self.store.claim_engineering_job(self.worker_id, process_info=self.identity)
        if not job:
            return False
        self.active_job_id = job["job_id"]
        self._status("busy")
        started = time.monotonic()
        timeout = max(0.0, float(job.get("timeout_seconds", 360)))
        deadline = started + timeout
        try:
            executor = (
                EngineeringModelJobs(self.store, self.source_root, timeout_seconds=min(360, timeout))
                if job["action"] in ROLES
                else EngineeringExecutor(self.store, self.source_root)
            )
            result = executor.execute(
                job,
                emit=lambda event: self.store.append_engineering_event(job["job_id"], event),
                cancelled=lambda: self.stop_requested.is_set() or time.monotonic() >= deadline,
            )
            result = {**result, "elapsed_seconds": round(time.monotonic() - started, 6)}
            self.store.finish_engineering_job(job["job_id"], result)
        except Exception as exc:
            self.store.finish_engineering_job(
                job["job_id"],
                {
                    "status": "state_unknown",
                    "executed": None,
                    "reason": str(exc)[:1500],
                    "tree_stopped": False,
                    "artifacts": [],
                    "elapsed_seconds": round(time.monotonic() - started, 6),
                },
            )
        finally:
            self.active_job_id = None
            self._status("idle")
        return True

    def run(self, *, once=False):
        lock = WorkerLock(self.store.project_root, namespace="engineering")
        if not lock.acquire():
            return 0
        heartbeat = threading.Thread(target=self._heartbeat, daemon=True)
        try:
            self.store.recover_engineering_jobs()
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
            heartbeat.join(timeout=3)
            self._status("stopped")
            lock.close()


def main():
    from .engineering_store import EngineeringStore

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    source, root = args.source_root.resolve(strict=True), args.root.resolve()
    root.relative_to(source)
    worker = EngineeringWorker(EngineeringStore(root), source)
    signal.signal(signal.SIGINT, worker.request_stop)
    signal.signal(signal.SIGTERM, worker.request_stop)
    raise SystemExit(worker.run(once=args.once))


if __name__ == "__main__":
    main()
