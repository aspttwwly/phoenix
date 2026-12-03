import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_service import ConversationService
from collaboration.domain import CollaborationError
from collaboration.worker_runtime import WorkerLock, process_identity, worker_status, write_worker_status


class FakeStore:
    def __init__(self, root):
        self.project_root = root
        self.sessions = [{
            "session_id": "session-a", "role": "planner", "profile_id": "profile-a",
            "profile_snapshot": {"profile_id": "profile-a", "fingerprint": "original"},
        }]
        self.writes = []

    def list_agent_sessions(self, task_id):
        return self.sessions if task_id == "task-a" else []

    def enqueue_message(self, *args, **kwargs):
        self.writes.append((args, kwargs))
        return {"queued": True}

    def create_agent_session(self, *args, **kwargs):
        self.writes.append((args, kwargs))
        return {"created": True}


class ConversationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = FakeStore(self.root)
        self.service = ConversationService(self.store, self.root)
        self.profile = {
            "profile_id": "profile-a", "runner": "codex_exec", "model": "requested-model",
            "roles": ["planner"], "fingerprint": "original", "enabled": True,
            "capabilities": {"read_only": "supported"},
            "credential_ref": "NEVER_IN_SNAPSHOT", "executable": "/private/tool",
        }
        self.profile_patch = patch.object(self.service, "_profiles", return_value=[self.profile])
        self.profile_patch.start()
        self.addCleanup(self.profile_patch.stop)

    def test_profile_revalidation_blocks_changed_configuration_without_requeue(self):
        self.profile["fingerprint"] = "changed"
        with self.assertRaises(CollaborationError) as caught:
            self.service.send("task-a", "session-a", "Continue", expected_version=2, actor="owner", idempotency_key="key")
        self.assertEqual(caught.exception.code, "profile_changed")
        self.assertEqual(self.store.writes, [])

    def test_unknown_cross_task_session_is_rejected_before_writing(self):
        with self.assertRaises(CollaborationError) as caught:
            self.service.send("task-b", "session-a", "Continue")
        self.assertEqual(caught.exception.code, "session_not_found")
        self.assertEqual(self.store.writes, [])

    def test_recovery_uses_new_role_session_and_excludes_credentials(self):
        self.service.recover("task-a", "session-a", "profile-a", reason="Native cache is unavailable.", expected_version=3)
        args, kwargs = self.store.writes[0]
        self.assertEqual(args[1], "planner")
        self.assertEqual(kwargs["replace_session_id"], "session-a")
        self.assertNotIn("credential_ref", args[2])
        self.assertNotIn("executable", args[2])

    def test_unverified_permissions_and_role_mismatch_cannot_create_session(self):
        for role, capability in (("reviewer", "supported"), ("planner", "unverified")):
            with self.subTest(role=role, capability=capability):
                self.profile["capabilities"]["read_only"] = capability
                with self.assertRaises(CollaborationError):
                    self.service.create_session("task-a", role, "profile-a")
        self.assertEqual(self.store.writes, [])


class WorkerRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_kernel_lock_rejects_second_owner_and_releases(self):
        first, second = WorkerLock(self.root), WorkerLock(self.root)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.close()
        self.assertTrue(second.acquire())

    def test_heartbeat_requires_matching_process_start_identity(self):
        identity = process_identity()
        if identity["start_token"] is None:
            self.skipTest("Process start identity is unavailable on this platform.")
        write_worker_status(self.root, {**identity, "worker_id": "fixture", "status": "idle"})
        self.assertTrue(worker_status(self.root)["available"])
        write_worker_status(self.root, {**identity, "start_token": "wrong-start", "status": "idle"})
        self.assertFalse(worker_status(self.root)["available"])

    def test_transient_windows_status_handle_conflict_does_not_stop_worker(self):
        import os

        replace = os.replace
        attempts = []

        def briefly_busy(source, target):
            attempts.append(True)
            if len(attempts) < 3:
                raise PermissionError("Synthetic status reader holds a handle.")
            return replace(source, target)

        with patch("collaboration.worker_runtime.os.replace", side_effect=briefly_busy):
            self.assertTrue(write_worker_status(self.root, {**process_identity(), "status": "idle"}))
        self.assertEqual(len(attempts), 3)
        with patch("collaboration.worker_runtime.os.replace", side_effect=PermissionError("Busy reader.")):
            self.assertFalse(write_worker_status(self.root, {**process_identity(), "status": "idle"}))
        self.assertEqual(list((self.root / "collaboration_data").glob(".worker-status-*.json")), [])


if __name__ == "__main__":
    unittest.main()
