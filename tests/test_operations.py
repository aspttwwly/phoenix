"""P4 owner operations with real SQLite, private temporary files and no models."""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError, canonical_json
from collaboration.engineering_store import EngineeringStore
from collaboration.operations import OperationsService
from collaboration.recovery_backup import database_fingerprint
from collaboration.recovery_guard import map_recovery_path, recovery_status
from collaboration.worker_runtime import WorkerLock
from scripts.launch_phoenix import launch_target

SOURCE = Path(__file__).resolve().parents[1]


class OperationFixture(unittest.TestCase):
    def setUp(self):
        parent = SOURCE / ".model_committee_backups/p4_operations_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = EngineeringStore(self.root)
        self.manager = OperationsService(self.store, self.root)
        self.count = 0
        project = self.store.create_project({"name": "P4 local recovery fixture"}, **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Preserve one manual task", "success_criteria": ["No hidden execution"],
        }}, expected_version=project["version"], **self.write())["data"]
        self.project = self.store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
            expected_version=goal["project"]["version"], **self.write())["data"]["project"]
        self.task = self.store.create_task(self.project["project_id"], {"title": "Keep the authority"}, **self.write())["data"]["task"]

    def write(self, key=None):
        self.count += 1
        return {"actor": "local_owner", "idempotency_key": key or f"p4-operation-{self.count}"}

    def fingerprint(self, store=None):
        with (store or self.store)._connection() as connection:
            return database_fingerprint(connection)

    def backup(self, key=None):
        return self.manager.create_backup("Manual consistent backup", **self.write(key))["data"]["package"]

    def restore(self, package, key=None):
        return self.manager.restore(package["package_id"], package["manifest_sha256"],
            "Restore into a new isolated directory", **self.write(key))["data"]

    def seed_message(self, store=None, body="Preserved manual discussion"):
        store = store or self.store
        return store.add_message(self.task["task_id"], {"role": "planner", "text": body},
            expected_version=store.get_task(self.task["task_id"])["version"], **self.write())


class OperationsTests(OperationFixture):
    def test_status_and_empty_catalog_are_logically_read_only(self):
        before = self.fingerprint()
        self.assertEqual(OperationsService(self.store, self.root).packages(), [])
        result = self.manager.status()
        self.assertTrue(result["manual_trigger_required"])
        self.assertFalse(result["external_execution_enabled"])
        self.assertEqual(len(result["budgets"]), 1)
        self.assertEqual(self.fingerprint(), before)

    def test_backup_under_writer_reservation_and_same_key_replay_have_one_package(self):
        arguments = self.write("backup-once")
        result = self.manager.create_backup("Manual backup", **arguments)
        package = result["data"]["package"]
        self.assertTrue(self.manager.verify_package(package["package_id"])["verified"])
        replay = self.manager.create_backup("Manual backup", **arguments)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["data"]["package"]["manifest_sha256"], package["manifest_sha256"])
        self.assertEqual(len(self.manager.packages()), 1)
        self.assertEqual(len(list((self.root / ".model_committee_backups/recovery_packages").iterdir())), 1)

    def test_restore_is_quarantined_until_manual_activation_and_records_survive_reopen(self):
        self.seed_message()
        self.store.create_inbox_item({"text": "An idea remains separate", "project_id": self.project["project_id"]}, **self.write())
        package = self.backup()
        receipt = self.restore(package)
        target = Path(receipt["target_root"])
        restored = EngineeringStore(target)
        self.assertEqual(recovery_status(target)["state"], "quarantined")
        source_before = self.fingerprint()
        restored_before = self.fingerprint(restored)
        for operation in (lambda: self.seed_message(restored), lambda: restored.claim_next("must-not-start"),
                          lambda: restored.claim_engineering_job("must-not-start")):
            with self.assertRaises(CollaborationError) as error:
                operation()
            self.assertEqual(error.exception.code, "recovery_quarantined")
        self.assertEqual(self.fingerprint(restored), restored_before)
        restored_manager = OperationsService(restored, self.root)
        active = restored_manager.activate(package["manifest_sha256"], "Owner verified this isolated recovery", **self.write())["data"]
        self.assertEqual(active["recovery"]["state"], "active")
        self.assertFalse(active["recovery"]["activation"]["automatic_replay"])
        self.seed_message(restored, "A new message after manual activation")
        restarted = EngineeringStore(target)
        self.assertEqual(len(restarted.get_task(self.task["task_id"])["messages"]), 2)
        self.assertEqual(len(restarted.list_inbox()), 1)
        self.assertEqual(restarted.recover_interrupted(), [])
        self.assertEqual(restarted.recover_engineering_jobs(), [])
        self.assertIsNone(restarted.claim_next("after-explicit-restart"))
        self.assertIsNone(restarted.claim_engineering_job("after-explicit-restart"))
        self.assertEqual(self.fingerprint(), source_before)

    def test_unknown_discussion_and_cumulative_reservation_are_restored_without_requeue(self):
        profile = {"profile_id": "fixture", "runner": "api_chat", "model": "fixture-model", "provider": "fixture",
            "roles": ["planner"], "fingerprint": "a" * 64, "capabilities": {"read_only": "supported"}}
        session = self.store.create_agent_session(self.task["task_id"], "planner", profile,
            expected_version=self.store.get_task(self.task["task_id"])["version"], **self.write())["data"]["session"]
        queued = self.store.enqueue_message(self.task["task_id"], session["session_id"], "Uncertain API-only response",
            expected_version=self.store.get_task(self.task["task_id"])["version"], **self.write())["data"]["job"]
        self.store.claim_next("offline-fixture")
        self.store.mark_dispatched(queued["job_id"])
        self.store.finish_job(queued["job_id"], {"status": "dispatch_unknown", "error": "Fixture result lost"}, .1)
        package = self.backup()
        receipt = self.restore(package)
        restored = EngineeringStore(receipt["target_root"])
        OperationsService(restored, self.root).activate(package["manifest_sha256"], "Retain the unresolved attempt", **self.write())
        restarted = EngineeringStore(receipt["target_root"])
        self.assertEqual(restarted.recover_interrupted(), [])
        self.assertIsNone(restarted.claim_next("new-worker"))
        snapshot = restarted.get_conversation(self.task["task_id"])
        self.assertEqual(snapshot["jobs"][0]["status"], "dispatch_unknown")
        self.assertEqual(len(snapshot["runs"]), 1)
        self.assertEqual(snapshot["budget"]["runs_used"], 1)
        self.assertEqual(snapshot["budget"]["reserved_seconds"], 120)

    def test_precondition_rejection_retains_authority_and_can_retry_after_queue_cancel(self):
        profile = {"profile_id": "fixture", "runner": "api_chat", "model": "fixture-model", "provider": "fixture",
            "roles": ["planner"], "fingerprint": "a" * 64, "capabilities": {"read_only": "supported"}}
        session = self.store.create_agent_session(self.task["task_id"], "planner", profile,
            expected_version=self.store.get_task(self.task["task_id"])["version"], **self.write())["data"]["session"]
        queued = self.store.enqueue_message(self.task["task_id"], session["session_id"], "Do not dispatch in backup test",
            expected_version=self.store.get_task(self.task["task_id"])["version"], **self.write())["data"]["job"]
        before = self.fingerprint()
        arguments = self.write("not-quiescent")
        with self.assertRaises(CollaborationError) as error:
            self.manager.create_backup("Wait for the pending job", **arguments)
        self.assertEqual(error.exception.code, "recovery_not_quiescent")
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual(self.manager.packages(), [])
        self.store.cancel_job(queued["job_id"], expected_version=self.store.get_task(self.task["task_id"])["version"], **self.write())
        result = self.manager.create_backup("Wait for the pending job", **arguments)
        self.assertTrue(result["data"]["package"]["receipt"]["complete"])

    def test_completed_backup_io_survives_sql_event_failure_and_changed_request_is_rejected(self):
        before = self.fingerprint()
        arguments = self.write("backup-after-event-loss")
        with patch.object(self.store, "_event", side_effect=RuntimeError("Lost SQL completion")):
            with self.assertRaises(RuntimeError):
                self.manager.create_backup("Original request", **arguments)
        self.assertEqual(self.fingerprint(), before)
        directory = self.root / ".model_committee_backups/recovery_packages"
        self.assertEqual(len(list(directory.iterdir())), 1)
        with self.assertRaises(CollaborationError) as error:
            self.manager.create_backup("Changed request", **arguments)
        self.assertEqual(error.exception.code, "idempotency_conflict")
        result = self.manager.create_backup("Original request", **arguments)
        self.assertTrue(result["data"]["package"]["receipt"]["complete"])
        self.assertEqual(len(list(directory.iterdir())), 1)
        self.assertEqual(len(self.manager.packages()), 1)

    def test_completed_restore_io_can_be_adopted_after_lost_sql_commit_without_overwrite(self):
        package = self.backup()
        before = self.fingerprint()
        arguments = self.write("restore-after-event-loss")
        with patch.object(self.store, "_event", side_effect=RuntimeError("Lost restore audit")):
            with self.assertRaises(RuntimeError):
                self.manager.restore(package["package_id"], package["manifest_sha256"], "Same recovery request", **arguments)
        self.assertEqual(self.fingerprint(), before)
        journal = next((self.root / ".model_committee_backups/recovery_operation_intents").glob("restore_*.json"))
        target = Path(json.loads(journal.read_text(encoding="utf-8"))["destination"])
        directory = target.parent
        database_before = hashlib.sha256((target / "collaboration_data/phoenix.sqlite3").read_bytes()).hexdigest()
        result = self.manager.restore(package["package_id"], package["manifest_sha256"], "Same recovery request", **arguments)
        self.assertEqual(result["data"]["target_root"], str(target))
        self.assertEqual(hashlib.sha256((target / "collaboration_data/phoenix.sqlite3").read_bytes()).hexdigest(), database_before)
        self.assertEqual(len(list(directory.iterdir())), 1)

    def test_wrong_restore_anchor_or_unregistered_package_cannot_create_a_target(self):
        package = self.backup()
        before = self.fingerprint()
        with self.assertRaises(CollaborationError) as error:
            self.manager.restore(package["package_id"], "0" * 64, "Wrong pinned package", **self.write())
        self.assertEqual(error.exception.code, "backup_anchor_mismatch")
        with self.assertRaises(CollaborationError):
            self.manager.restore("../../unregistered", package["manifest_sha256"], "No filesystem path accepted", **self.write())
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual(list((self.root / ".model_committee_backups").rglob("recovery_state.json")), [])

    def test_restore_maps_managed_paths_and_cannot_map_configuration_or_escape(self):
        old = self.root / "collaboration_data/test_evidence/report.txt"
        old.parent.mkdir()
        old.write_text("Retained evidence", encoding="utf-8")
        package = self.backup()
        receipt = self.restore(package)
        target = Path(receipt["target_root"])
        mapped = map_recovery_path(target, old)
        self.assertNotEqual(mapped, old)
        self.assertTrue(mapped.is_relative_to(target))
        self.assertEqual(mapped.read_bytes(), old.read_bytes())
        self.assertEqual(map_recovery_path(target, "collaboration_data/test_evidence/report.txt"), mapped)
        for unsafe in (self.root / "committee_config.json", "../outside.txt", self.root.parent / "outside.txt"):
            with self.subTest(path=unsafe), self.assertRaises(CollaborationError):
                map_recovery_path(target, unsafe)

    def test_launcher_accepts_relative_restored_data_root_with_workers_off_until_activation(self):
        package = self.backup()
        receipt = self.restore(package)
        target = Path(receipt["target_root"])
        selection = launch_target(self.root, data_root=target.relative_to(self.root))
        self.assertEqual(selection.data_root, target)
        self.assertNotIn(selection.port, {8000, 8769})
        self.assertFalse(selection.workers_enabled)
        self.assertTrue(selection.board_path.endswith("/operations"))
        with self.assertRaises(ValueError):
            launch_target(self.root, data_root=self.root.parent)

    def test_active_worker_lock_prevents_activation_even_with_valid_snapshot(self):
        package = self.backup()
        receipt = self.restore(package)
        target = Path(receipt["target_root"])
        restored = EngineeringStore(target)
        lock = WorkerLock(target, namespace="engineering")
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.close)
        with self.assertRaises(CollaborationError) as error:
            OperationsService(restored, self.root).activate(package["manifest_sha256"], "Cannot bypass an active worker", **self.write())
        self.assertEqual(error.exception.code, "recovery_worker_active")
        self.assertEqual(recovery_status(target)["state"], "quarantined")

    def test_incomplete_file_operation_stays_unknown_and_never_overwrites_its_scene(self):
        before = self.fingerprint()
        arguments = self.write("partial-files")
        def interrupted(_root, directory, **_options):
            directory.mkdir(parents=True)
            (directory / "partial-evidence.txt").write_text("Retain the interrupted scene", encoding="utf-8")
            raise RuntimeError("Owned fault after creating a partial package")
        with patch("collaboration.recovery_backup.create_backup", side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.manager.create_backup("Do not replay unknown I/O", **arguments)
        package = next((self.root / ".model_committee_backups/recovery_packages").iterdir())
        with self.assertRaises(CollaborationError) as error:
            self.manager.create_backup("Do not replay unknown I/O", **arguments)
        self.assertEqual(error.exception.code, "recovery_operation_unknown")
        self.assertEqual((package / "partial-evidence.txt").read_text(encoding="utf-8"), "Retain the interrupted scene")
        self.assertEqual(self.manager.packages(), [])
        self.assertEqual(self.fingerprint(), before)


try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from web.api.routers import collaboration as collaboration_routes
    from web.api.routers import operations as operation_routes

    WEB_AVAILABLE = True
except ImportError:
    WEB_AVAILABLE = False


@unittest.skipUnless(WEB_AVAILABLE, "FastAPI/httpx is unavailable")
class OperationsApiTests(OperationFixture):
    def setUp(self):
        super().setUp()
        self.environment = patch.dict(os.environ, {"PHOENIX_API_KEY": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.source_patch = patch.object(operation_routes, "get_project_root", return_value=self.root)
        self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        app = FastAPI()
        self.app = app
        app.state.conversation_data_root = self.root
        app.include_router(collaboration_routes.router, prefix="/api/collaboration")
        app.include_router(operation_routes.router, prefix="/api/collaboration/operations")
        app.dependency_overrides[collaboration_routes.get_collaboration_store] = lambda: self.store
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        self.csrf = self.client.get("/api/collaboration/session").json()["csrf_token"]

    def post(self, path, body, **options):
        return self.client.post("/api/collaboration/operations" + path, json=body,
            headers={"X-Phoenix-CSRF": self.csrf, "Idempotency-Key": self.write()["idempotency_key"], **options})

    def test_authenticated_status_and_backups_gets_do_not_modify_authority(self):
        before = self.fingerprint()
        for path in ("/status", "/backups", "/projects/connections"):
            response = self.client.get("/api/collaboration/operations" + path)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fingerprint(), before)

    def test_missing_csrf_external_origin_and_missing_owner_are_rejected(self):
        before = self.fingerprint()
        for path in ("/backups", "/backups/unregistered/restore", "/recovery/activate", "/projects/connections/unregistered/execute"):
            body = {"reason": "Guard test"}
            if "restore" in path or "activate" in path:
                body["manifest_sha256"] = "0" * 64
            response = self.client.post("/api/collaboration/operations" + path, json=body,
                headers={"Idempotency-Key": "missing-csrf"})
            self.assertEqual(response.status_code, 403, response.text)
            response = self.post(path, body, Origin="http://external.invalid")
            self.assertEqual(response.status_code, 403, response.text)
        with patch.dict(os.environ, {"PHOENIX_API_KEY": "fixture-owner-key"}):
            self.assertEqual(self.client.get("/api/collaboration/operations/status").status_code, 401)
            self.assertEqual(self.post("/backups", {"reason": "No owner key"}).status_code, 401)
        self.assertEqual(self.fingerprint(), before)

    def test_unknown_adapter_and_arbitrary_restore_destination_are_not_accepted(self):
        before = self.fingerprint()
        response = self.post("/projects/connections", {"project_id": self.project["project_id"],
            "adapter_id": "unregistered-project", "expected_version": self.project["version"]})
        self.assertEqual(response.status_code, 422, response.text)
        response = self.post("/backups/unregistered/restore", {"reason": "No client paths",
            "manifest_sha256": "0" * 64, "target_root": str(self.root.parent)})
        self.assertEqual(response.status_code, 422, response.text)
        response = self.post("/projects/connections/unregistered/execute", {"reason": "No shell", "argv": ["arbitrary-command"]})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.fingerprint(), before)

    def test_external_execution_owner_rejects_second_start_from_the_api(self):
        from collaboration.project_adapter import ProjectAdapterService

        connection_id = "fixture_connection"
        with self.store._connection() as connection:
            ProjectAdapterService._ensure_schema(connection)
            connection.execute("INSERT INTO project_connections VALUES(?,?,?,?)", (connection_id,
                self.project["project_id"], 1, canonical_json({"connection_id": connection_id,
                    "execution_owner": "legacy_4173", "can_execute": False})))
        before = self.fingerprint()
        response = self.post(f"/projects/connections/{connection_id}/execute", {"reason": "Do not double start"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "external_execution_owner")
        self.assertEqual(self.fingerprint(), before)

    def test_api_backup_verify_restore_activate_and_manual_write_end_to_end(self):
        response = self.post("/backups", {"reason": "Explicit API backup"})
        self.assertEqual(response.status_code, 200, response.text)
        package = response.json()["data"]["package"]
        verified = self.client.get(f'/api/collaboration/operations/backups/{package["package_id"]}/verification')
        self.assertEqual(verified.status_code, 200, verified.text)
        self.assertTrue(verified.json()["verified"])
        response = self.post(f'/backups/{package["package_id"]}/restore',
            {"manifest_sha256": package["manifest_sha256"], "reason": "Explicit API restore"})
        self.assertEqual(response.status_code, 200, response.text)
        restored_root = Path(response.json()["data"]["target_root"])
        restored = EngineeringStore(restored_root)
        self.app.state.conversation_data_root = restored_root
        self.app.dependency_overrides[collaboration_routes.get_collaboration_store] = lambda: restored
        headers = {"X-Phoenix-CSRF": self.csrf, "Idempotency-Key": "quarantine-manual-write"}
        rejected = self.client.post("/api/collaboration/inbox", json={"text": "Before activation"}, headers=headers)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        response = self.post("/recovery/activate", {"manifest_sha256": package["manifest_sha256"], "reason": "Owner verified the restored directory"})
        self.assertEqual(response.status_code, 200, response.text)
        headers["Idempotency-Key"] = "activated-manual-write"
        accepted = self.client.post("/api/collaboration/inbox", json={"text": "After activation"}, headers=headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(EngineeringStore(restored_root).list_inbox()[0]["text"], "After activation")


class RestoredEngineeringRollbackTests(unittest.TestCase):
    def test_restored_rollback_uses_only_mapped_backups_and_preserves_original_workspace(self):
        import test_engineering_executor as executor_fixtures

        from collaboration.engineering_executor import EngineeringExecutor
        from collaboration.recovery_backup import _io

        fixture = executor_fixtures.EngineeringExecutorTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.prepare()
        baseline = (Path(fixture.workspace["root"]) / "strategy.py").read_bytes()
        self.assertEqual(fixture.apply(executor_fixtures.CORRECT)["status"], "succeeded")
        applied = (Path(fixture.workspace["root"]) / "strategy.py").read_bytes()
        old_manifest = Path(fixture.delivery["backup_ref"]) / "manifest.json"
        manifest_bytes = old_manifest.read_bytes()
        store = EngineeringStore(fixture.root)
        # Use the application's real code-root length for this native-process
        # integration; all authority data still belongs to the private fixture.
        # Other operations tests keep both source and output under a temp root.
        service = OperationsService(store, SOURCE)
        actor = "mapping-fixture-" + uuid.uuid4().hex
        def remove_owned(directory, parent):
            resolved, boundary = Path(directory).resolve(), Path(parent).resolve()
            self.assertTrue(resolved.is_relative_to(boundary) and resolved != boundary)
            if resolved.exists():
                shutil.rmtree(_io(resolved))
        package = service.create_backup("Keep a reversible delivery", actor=actor, idempotency_key="rollback-backup")["data"]["package"]
        self.addCleanup(remove_owned, package["directory"], SOURCE / ".model_committee_backups/recovery_packages")
        intent_root = SOURCE / ".model_committee_backups/recovery_operation_intents"
        self.addCleanup((intent_root / (package["package_id"] + ".json")).unlink, missing_ok=True)
        response = service.restore(package["package_id"], package["manifest_sha256"], "Recover into another directory",
            actor=actor, idempotency_key="rollback-restore")["data"]
        target = Path(response["target_root"])
        owned_identity = "restore_" + hashlib.sha256((actor + ":rollback-restore").encode()).hexdigest()[:32]
        self.assertIn(owned_identity[-32:], target.name)
        self.addCleanup(remove_owned, target, SOURCE / ".model_committee_backups")
        self.addCleanup((intent_root / (owned_identity + ".json")).unlink, missing_ok=True)
        executor = EngineeringExecutor(executor_fixtures.LeaseStore(target), executor_fixtures.SOURCE_ROOT)
        guarded = executor.execute(fixture.job("rollback"))
        self.assertEqual(guarded["status"], "blocked")
        self.assertFalse(guarded["executed"])
        OperationsService(EngineeringStore(target), SOURCE).activate(package["manifest_sha256"],
            "Inspect and activate the recovered files", actor=actor, idempotency_key="rollback-activate")
        result = executor.execute(fixture.job("rollback"))
        self.assertEqual(result["status"], "succeeded", result)
        restored_code = map_recovery_path(target, fixture.workspace["root"]) / "strategy.py"
        self.assertEqual(restored_code.read_bytes(), baseline)
        self.assertEqual((Path(fixture.workspace["root"]) / "strategy.py").read_bytes(), applied)
        self.assertEqual(old_manifest.read_bytes(), manifest_bytes)
        self.assertEqual(map_recovery_path(target, old_manifest).read_bytes(), manifest_bytes)
