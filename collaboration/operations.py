"""Owner-triggered P4 operations; reads never recover, import, or dispatch."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path

from .domain import CollaborationError, canonical_json, content_hash, text
from .recovery_guard import _safe_path, activate_restored_workspace, recovery_status
from .redaction import redact
from .store import _now
from .worker_runtime import worker_status


class OperationsService:
    def __init__(self, store, source_root):
        self.store = store
        self.source_root = Path(source_root).resolve()
        self.store.project_root.relative_to(self.source_root)

    def status(self, task_id=None):
        tasks = self.store.list_tasks()
        if task_id:
            tasks = [self.store.get_task(task_id)]
        budgets = []
        for task in tasks:
            discussion = self.store.get_conversation(task["task_id"])
            engineering = self.store.get_engineering(task["task_id"])
            budgets.append({"task_id": task["task_id"], "project_id": task["project_id"], "title": task["title"],
                            "discussion": discussion["budget"], "engineering": engineering.get("budget"),
                            "unknown_discussions": [job["job_id"] for job in discussion["jobs"]
                                                    if job["status"] == "dispatch_unknown" and not job.get("resolved_at")],
                            "unknown_engineering": [job["job_id"] for job in engineering["jobs"]
                                                    if job["status"] == "state_unknown" and not job.get("resolved_at")]})
        return {"data_root": str(self.store.project_root), "recovery": recovery_status(self.store.project_root),
                "workers": {name: worker_status(self.store.project_root, namespace=name)
                            for name in ("conversation", "engineering")},
                "budgets": budgets, "manual_trigger_required": True,
                "external_execution_enabled": False, "deployment": "loopback_only",
                "source_root": str(self.source_root)}

    def packages(self):
        with self.store._connection() as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_packages'").fetchone():
                return []
            return [json.loads(row[0]) for row in connection.execute(
                "SELECT data_json FROM recovery_packages ORDER BY rowid DESC")]

    def _package(self, connection, package_id):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_packages'").fetchone():
            raise CollaborationError("backup_not_found", "未找到当前工作空间登记的备份。", 404)
        row = connection.execute("SELECT data_json FROM recovery_packages WHERE package_id=?", (package_id,)).fetchone()
        if not row:
            raise CollaborationError("backup_not_found", "未找到当前工作空间登记的备份。", 404)
        return json.loads(row[0])

    def _location(self, package):
        directory = Path(package["directory"])
        expected = self.source_root / ".model_committee_backups" / "recovery_packages" / package["package_id"]
        if directory != expected or directory.resolve() != expected.absolute():
            raise CollaborationError("backup_path_unsafe", "备份登记路径不匹配。", 409)
        return directory

    def _io_once(self, operation, request, identity, destination, perform, verify):
        """A durable receipt bridges completed file I/O and a lost SQL commit.

        An incomplete package without a pinned receipt stays unknown. It is
        never deleted or overwritten to manufacture a successful retry.
        """
        directory = _safe_path(self.source_root / ".model_committee_backups" / "recovery_operation_intents", self.source_root)
        directory.mkdir(parents=True, exist_ok=True)
        path = _safe_path(directory / (identity + ".json"), self.source_root)
        binding = content_hash({"operation": operation, "request": request,
                                "data_root": str(self.store.project_root), "destination": str(destination)})
        intent = None
        if path.exists():
            if path.stat().st_nlink != 1 or path.stat().st_size > 1048576:
                raise CollaborationError("recovery_intent_invalid", "恢复操作凭据损坏，现场已保留。", 409)
            try:
                intent = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise CollaborationError("recovery_intent_invalid", "恢复操作凭据无法核查。", 409) from exc
            if intent.get("binding") != binding:
                raise CollaborationError("idempotency_conflict", "该操作编号属于不同的恢复请求。", 409)
            if intent.get("phase") == "completed":
                verify(intent["receipt"])
                return intent["receipt"]
        elif destination.exists():
            raise CollaborationError("recovery_operation_unknown", "目标目录已有内容且缺少本次操作凭据，禁止覆盖。", 409)

        def save(value):
            temporary = path.with_name(".intent-" + uuid.uuid4().hex + ".json")
            with temporary.open("x", encoding="utf-8") as stream:
                stream.write(canonical_json(value))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)

        if intent is None:
            intent = {"schema": "phoenix_recovery_io_v1", "binding": binding,
                      "operation": operation, "destination": str(destination), "phase": "started", "started_at": _now()}
            save(intent)
        if destination.exists():
            raise CollaborationError("recovery_operation_unknown",
                                     "上次文件操作结果未完整登记，目录已保留。请先按操作编号核查，不会自动覆盖或重做。", 409,
                                     {"operation_id": identity, "directory": str(destination)})
        receipt = perform()
        save({**intent, "phase": "completed", "receipt": receipt, "completed_at": _now()})
        return receipt

    def create_backup(self, reason, *, actor, idempotency_key):
        from .recovery_backup import create_backup

        reason = text(reason, "reason", max_length=2000)
        request = {"reason": reason}
        package_id = "bkp_" + hashlib.sha256((actor + ":" + idempotency_key).encode()).hexdigest()[:32]
        directory = self.source_root / ".model_committee_backups" / "recovery_packages" / package_id

        def apply(connection, actual_actor, key):
            connection.execute("CREATE TABLE IF NOT EXISTS recovery_packages(package_id TEXT PRIMARY KEY,data_json TEXT NOT NULL)")
            # Keep one SQLite write reservation while copying. Competing manual
            # writes/worker claims cannot change the authority beneath the backup.
            from .recovery_backup import verify_backup

            receipt = self._io_once("backup", request, package_id, directory,
                lambda: create_backup(self.store.project_root, directory,
                                      allowed_root=self.source_root, source_root=self.source_root),
                lambda receipt: verify_backup(directory, expected_manifest_sha256=receipt["manifest_sha256"],
                                             allowed_root=self.source_root))
            package = {"package_id": package_id, "directory": str(directory),
                       "manifest_sha256": receipt["manifest_sha256"], "created_at": _now(),
                       "source_data_root": str(self.store.project_root), "reason": redact(reason),
                       "receipt": receipt}
            connection.execute("INSERT INTO recovery_packages VALUES(?,?)", (package_id, canonical_json(package)))
            self.store._event(connection, "recovery.backup_created", {"package_id": package_id,
                             "manifest_sha256": package["manifest_sha256"]}, actual_actor, key,
                             aggregate_type="recovery", aggregate_id=package_id)
            return {"package": package}
        return self.store._write("p4.create_backup", request, actor, idempotency_key, apply)

    def verify_package(self, package_id):
        from .recovery_backup import verify_backup

        with self.store._connection() as connection:
            package = self._package(connection, package_id)
        manifest = verify_backup(self._location(package), expected_manifest_sha256=package["manifest_sha256"],
                                 allowed_root=self.source_root)
        return {"package_id": package_id, "manifest_sha256": package["manifest_sha256"],
                "verified": True, "manifest": manifest}

    def restore(self, package_id, manifest_sha256, reason, *, actor, idempotency_key):
        from .recovery_backup import restore_backup

        reason = text(reason, "reason", max_length=2000)
        request = {"package_id": package_id, "manifest_sha256": manifest_sha256, "reason": reason}
        identity = "restore_" + hashlib.sha256((actor + ":" + idempotency_key).encode()).hexdigest()[:32]
        target = self.source_root / ".model_committee_backups" / "r" / identity.removeprefix("restore_")

        def apply(connection, actual_actor, key):
            package = self._package(connection, package_id)
            if manifest_sha256 != package["manifest_sha256"]:
                raise CollaborationError("backup_anchor_mismatch", "所选备份指纹不匹配，请刷新核对。", 409)
            from .recovery_backup import verify_restored

            receipt = self._io_once("restore", request, identity, target,
                lambda: restore_backup(self._location(package), target,
                                       expected_manifest_sha256=manifest_sha256, allowed_root=self.source_root),
                lambda receipt: verify_restored(target, expected_manifest_sha256=manifest_sha256,
                                                allowed_root=self.source_root))
            self.store._event(connection, "recovery.restored_to_new_directory", {"restore_id": identity,
                             "package_id": package_id, "target": str(target), "reason": redact(reason)},
                             actual_actor, key, aggregate_type="recovery", aggregate_id=identity)
            return {"recovery": receipt, "target_root": str(target),
                    "launch_arguments": ["--data-root", str(target), "--port", "8781", "--no-workers"],
                    "automatic_replay": False}
        return self.store._write("p4.restore_backup", request, actor, idempotency_key, apply)

    def activate(self, manifest_sha256, reason, *, actor, idempotency_key):
        request = {"manifest_sha256": manifest_sha256, "reason": text(reason, "reason", max_length=2000)}

        def apply(connection, actual_actor, key):
            result = activate_restored_workspace(self.store.project_root, allowed_root=self.source_root,
                                                expected_manifest_sha256=manifest_sha256,
                                                actor=actual_actor, reason=request["reason"])
            self.store._event(connection, "recovery.activated_manually", {
                "manifest_sha256": manifest_sha256, "automatic_replay": False}, actual_actor, key,
                aggregate_type="recovery", aggregate_id=manifest_sha256)
            return {"recovery": result, "restart_required_for_workers": True}
        return self.store._write("p4.activate_recovery", request, actor, idempotency_key, apply)
