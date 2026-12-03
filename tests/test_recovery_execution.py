"""Recovery remains manual and a recovered rollback never writes the old root."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from collaboration.domain import CollaborationError
from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_model_jobs import EngineeringModelJobs
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_worker import EngineeringWorker
from collaboration.engineering_workspace import EngineeringWorkspace
from collaboration.recovery_backup import _database, _inventory, create_backup, database_fingerprint, restore_backup
from collaboration.recovery_guard import activate_restored_workspace, map_recovery_path

ROOT = Path(__file__).resolve().parents[1]
CORRECT = """def positions(prices):
    result = []
    for index in range(len(prices)):
        position = 0
        if index >= 2 and prices[index - 1] > prices[index - 2]:
            position = 1
        result = result + [position]
    return result
"""


class RecoveryExecutionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="p4r_", dir=ROOT / ".model_committee_backups")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.source = self.base / "source"
        self.store = EngineeringStore(self.source)
        self.sequence = 0
        project = self.store.create_project({"name": "P4 development recovery fixture"}, **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(project["project_id"], {"content": {"objective": "Exercise recovery", "success_criteria": ["Preserve authority and recover only by explicit commands"]}}, expected_version=project["version"], **self.write())
        self.store.decide_revision("goal", goal["data"]["goal_revision"]["goal_revision_id"], "approve", expected_version=goal["data"]["project"]["version"], **self.write())
        self.task = self.store.create_task(project["project_id"], {"title": "P4 restored task"}, **self.write())["data"]["task"]
        plan = self.store.create_plan_revision(self.task["task_id"], {"content": {"objective": "Restore fixed sample", "allowed_paths": ["strategy.py"], "forbidden_paths": ["data.json", "config.json", "run_checks.py"], "acceptance_criteria": ["No writes to the original data root"], "steps": ["Prepare", "Explicitly apply", "Restore", "Explicitly roll back"]}}, expected_version=self.task["version"], **self.write())
        self.task = self.store.decide_revision("plan", plan["data"]["plan_revision"]["plan_revision_id"], "approve", expected_version=plan["data"]["task"]["version"], **self.write())["data"]["task"]
        self.target = self.base / "restored"

    def write(self):
        self.sequence += 1
        return {"actor": "p4_test_operator", "idempotency_key": f"p4-explicit-command-{self.sequence}"}

    def state(self, store=None):
        return (store or self.store).get_engineering(self.task["task_id"])

    def command(self, action, payload=None, store=None):
        store = store or self.store
        return store.command(self.task["task_id"], action, payload or {}, expected_version=self.state(store)["version"], **self.write())

    def run_job(self, action, payload=None, store=None):
        store = store or self.store
        command = self.command(action, payload, store)
        job = command["data"]["job"]
        with patch("collaboration.engineering_model_jobs.EngineeringModelJobs.execute", side_effect=AssertionError("No model calls in recovery tests")):
            self.assertTrue(EngineeringWorker(store, ROOT).run_once())
        finished = store.get_engineering_job(job["job_id"])
        self.assertEqual(finished["status"], "succeeded", finished.get("reason"))
        return finished

    def prepare(self):
        self.run_job("prepare_workspace")
        return self.state()

    def apply(self):
        state = self.state()
        patch_text = json.dumps({"schema": "phoenix_function_patch_v1", "edits": [{"file": "strategy.py", "symbol": "positions", "replacement": CORRECT}]})
        self.command("create_proposal", {"patch_text": patch_text, "base_delivery_id": state["current_delivery_id"], "source": "P4 fixture explicit proposal"})
        proposal = self.state()["proposals"][-1]
        self.command("approve_proposal", {"proposal_id": proposal["proposal_id"], "reason": "Explicit fixture approval; never production approval"})
        self.run_job("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        return self.state()

    def restore(self, activate=False):
        receipt = create_backup(self.source, self.base / "backup", allowed_root=ROOT)
        restore_backup(self.base / "backup", self.target, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=ROOT)
        if activate:
            activate_restored_workspace(self.target, allowed_root=ROOT, expected_manifest_sha256=receipt["manifest_sha256"], actor="p4_test_operator", reason="Explicit isolated development recovery; no production operation")
            return EngineeringStore(self.target)
        return receipt

    def test_quarantine_blocks_worker_and_both_direct_executors_before_dispatch(self):
        self.restore()
        before = _inventory(self.target / "collaboration_data", managed=True)
        bare = EngineeringStore.__new__(EngineeringStore)
        bare.project_root, bare.root, bare.db_path = self.target, self.target / "collaboration_data", self.target / "collaboration_data/phoenix.sqlite3"
        with self.assertRaises(CollaborationError) as caught:
            EngineeringWorker(bare, ROOT).run_once()
        self.assertEqual(caught.exception.code, "recovery_quarantined")
        fake = SimpleNamespace(project_root=self.target, acquire_lease=Mock(side_effect=AssertionError("No lease while quarantined")))
        with patch("collaboration.engineering_executor.subprocess.Popen", side_effect=AssertionError("No native process")), patch("collaboration.conversation_service.ConversationService._profile", side_effect=AssertionError("No model profile")):
            result = EngineeringExecutor(fake, ROOT).execute({"task_id": self.task["task_id"], "job_id": "ejob_quarantined", "action": "prepare_workspace"})
            model = EngineeringModelJobs(fake, ROOT).execute({"task_id": self.task["task_id"], "job_id": "ejob_quarantined_model", "action": "request_review"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(model["status"], "blocked")
        self.assertFalse(result["executed"])
        fake.acquire_lease.assert_not_called()
        self.assertEqual(before, _inventory(self.target / "collaboration_data", managed=True))

    def test_recovered_delivery_and_artifacts_use_the_new_root_and_rollback_preserves_originals(self):
        baseline = self.prepare()
        changed = self.apply()
        before_source_files = _inventory(self.source / "collaboration_data", managed=True)
        with _database(self.store.db_path) as connection:
            before_source_authority = database_fingerprint(connection)
        restored_store = self.restore(activate=True)
        state = self.state(restored_store)
        delivery = next(item for item in state["deliveries"] if item["delivery_id"] == state["current_delivery_id"])
        workspace = EngineeringWorkspace(self.target, ROOT)
        workspace.verify_delivery(state["workspace"], delivery)
        self.assertNotIn("workspace_changed", state["blocked_reasons"])
        self.assertEqual(state["workspace"]["root"], changed["workspace"]["root"])
        physical = map_recovery_path(self.target, state["workspace"]["root"])
        physical.relative_to(self.target)
        artifacts = [artifact for job in state["jobs"] for artifact in job.get("artifacts", [])]
        self.assertTrue(workspace.verify_artifacts(artifacts))
        backup = map_recovery_path(self.target, delivery["backup_ref"])
        original_backup = _inventory(backup)
        self.run_job("rollback", {"delivery_id": delivery["delivery_id"], "reason": "Explicit isolated fixture rollback"}, restored_store)
        after = self.state(restored_store)
        current = next(item for item in after["deliveries"] if item["delivery_id"] == after["current_delivery_id"])
        self.assertNotEqual(after["current_delivery_id"], delivery["delivery_id"])
        self.assertEqual(current["tree_hash"], baseline["deliveries"][0]["tree_hash"])
        self.assertEqual(current["rolled_back_delivery_id"], delivery["delivery_id"])
        self.assertEqual(after["engineering_result"], "unverified")
        self.assertFalse(after["release_authorized"])
        self.assertEqual(original_backup, _inventory(backup))
        self.assertEqual(before_source_files, _inventory(self.source / "collaboration_data", managed=True))
        with _database(self.store.db_path) as connection:
            self.assertEqual(before_source_authority, database_fingerprint(connection))
        with restored_store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM engineering_jobs WHERE status='queued'").fetchone()[0], 0)

    def test_recovery_mapping_does_not_allow_unregistered_original_project_paths(self):
        self.restore(activate=True)
        self.assertEqual(map_recovery_path(self.target, self.store.root / "engineering_evidence" / "file.json"), self.target / "collaboration_data/engineering_evidence/file.json")
        with self.assertRaises(CollaborationError):
            map_recovery_path(self.target, ROOT / "committee_config.json")
        with self.assertRaises(CollaborationError):
            map_recovery_path(self.target, self.source / "outside_managed_directory.txt")

    def test_zero_stage_deadline_stops_before_any_native_git_process(self):
        from test_engineering_executor import LeaseStore

        fake = LeaseStore(self.source)
        binding = {"goal_revision_id": "goal_test", "goal_hash": "a" * 64, "plan_revision_id": "plan_test", "plan_hash": "b" * 64}
        job = {"task_id": "task_deadline", "job_id": "ejob_deadline", "action": "prepare_workspace", "timeout_seconds": 0, "approval_binding": binding, "payload": {}}
        with patch("collaboration.engineering_executor.subprocess.Popen", side_effect=AssertionError("A zero budget cannot start Git")) as native:
            result = EngineeringExecutor(fake, ROOT).execute(job)
        native.assert_not_called()
        self.assertNotEqual(result["status"], "succeeded")
        self.assertIn("预算", result["reason"])
        self.assertEqual(fake.processes, [])
        self.assertFalse(any((self.store.root / "engineering_workspaces").glob("*/.git")))


if __name__ == "__main__":
    unittest.main()
