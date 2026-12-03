"""A25: a newly approved goal stops a real owned fixture tree, never a research job."""

import json
import sys
import threading
import time
import unittest
from pathlib import Path

from collaboration.domain import CollaborationError
from collaboration.engineering_executor import EngineeringExecutor
from collaboration.worker_runtime import process_identity, recorded_process_check


class ApprovalInterruptTests(unittest.TestCase):
    def setUp(self):
        # A real Store and restricted Git workspace, with no provider or market data.
        from test_recovery_execution import RecoveryExecutionTests

        self.fixture = RecoveryExecutionTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_new_goal_approval_interrupts_running_owned_tree_and_invalidates_old_results(self):
        fixture = self.fixture
        state = fixture.prepare()
        store, task_id = fixture.store, fixture.task["task_id"]
        old_goal = store.get_task(task_id)["goal_revision"]
        old_binding = state["current_approval_binding"]
        # Seed an immutable historical reference solely to exercise invalidation.
        # This fixture claim is never promoted to a real acceptance or passed task.
        old_acceptance_id = "a25_historical_acceptance_reference"
        with store._connection() as connection:
            store._insert(connection, "acceptances", {
                "acceptance_id": old_acceptance_id, "task_id": task_id,
                "delivery_id": state["current_delivery_id"], "approval_binding": old_binding,
                "verdict": "pass", "validation_ids": [], "review_id": None,
                "source": "Unit-fixture historical claim for approval invalidation; not actual model acceptance",
            })
        old_reference = next(item for item in fixture.state()["acceptances"] if item["acceptance_id"] == old_acceptance_id)
        self.assertFalse(old_reference["stale"])
        fixture.command("run_tests", {"delivery_id": state["current_delivery_id"]})
        job = store.claim_engineering_job("p4_a25_fixture_worker", process_info=process_identity())
        lease = store.acquire_lease(task_id, job["job_id"], "p4_a25_fixture_worker", process_info=process_identity())
        executor = EngineeringExecutor(store, Path(__file__).resolve().parents[1])
        executor._lease = lease
        scope = fixture.base / "a25_fixture"
        scope.mkdir()
        ready, script = scope / "ready.json", scope / "owned_sleep.py"
        script.write_text(
            "import json,os,subprocess,sys,time\n"
            "from pathlib import Path\n"
            "child=subprocess.Popen([sys.executable,'-I','-B','-c','import time; time.sleep(20)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            "print('P4_A25_REAL_STDOUT',flush=True)\n"
            "print('P4_A25_REAL_STDERR',file=sys.stderr,flush=True)\n"
            "time.sleep(.15)\n"
            "Path(sys.argv[1]).write_text(json.dumps({'parent':os.getpid(),'child':child.pid}),encoding='utf-8')\n"
            "time.sleep(20)\n",
            encoding="utf-8",
        )
        directory = store.root / "engineering_evidence" / "a25_fixture" / job["job_id"]
        directory.mkdir(parents=True)
        observations, failures, threads = {}, [], []
        approved = threading.Event()

        def change_goal_while_running():
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        identities = json.loads(ready.read_text(encoding="utf-8"))
                        break
                    except (FileNotFoundError, ValueError):
                        time.sleep(.01)
                else:
                    raise AssertionError("Owned fixture did not become ready")
                observations["parent"] = process_identity(identities["parent"])
                observations["child"] = process_identity(identities["child"])
                self.assertTrue(observations["parent"]["exists"])
                self.assertTrue(observations["child"]["exists"])
                store.assert_lease(lease)
                project = store.get_project(fixture.task["project_id"])
                goal = store.create_goal_revision(project["project_id"], {"content": {
                    "objective": "New goal approved during a live fixture command",
                    "success_criteria": ["Stop the previous approved command and re-establish its plan"],
                }}, expected_version=project["version"], **fixture.write())
                decision = store.decide_revision("goal", goal["data"]["goal_revision"]["goal_revision_id"], "approve", expected_version=goal["data"]["project"]["version"], **fixture.write())
                observations["new_goal_id"] = decision["data"]["goal_revision"]["goal_revision_id"]
                with self.assertRaises(CollaborationError):
                    store.assert_lease(lease)
                approved.set()
            except BaseException as error:
                failures.append(error)

        def emit(event):
            store.append_engineering_event(job["job_id"], event)
            if event.get("type") == "process_started":
                thread = threading.Thread(target=change_goal_while_running, daemon=True)
                threads.append(thread)
                thread.start()

        started = time.monotonic()
        result = executor._run_process([sys.executable, "-I", "-B", str(script), str(ready)], directory, lease, emit, lambda: False, timeout=8)
        for thread in threads:
            thread.join(timeout=2)
        if failures:
            raise failures[0]
        self.assertTrue(approved.is_set(), "A new goal must be approved after both fixture processes are live")
        self.assertLess(time.monotonic() - started, 8)
        self.assertTrue(result["tree_stopped"])
        self.assertNotEqual(result["status"], "succeeded")
        self.assertIn("批准", result["reason"])
        self.assertIn(b"P4_A25_REAL_STDOUT", result["stdout"])
        self.assertIn(b"P4_A25_REAL_STDERR", result["stderr"])
        self.assertTrue(recorded_process_check(observations["parent"])["stopped"])
        self.assertTrue(recorded_process_check(observations["child"])["stopped"])
        stdout = executor._artifact(directory, "stdout.txt", "stdout", result["stdout"])
        stderr = executor._artifact(directory, "stderr.txt", "stderr", result["stderr"])
        store.release_lease(lease, confirmed_stopped=result["tree_stopped"])
        terminal = store.finish_engineering_job(job["job_id"], {
            "status": result["status"], "executed": True, "tree_stopped": result["tree_stopped"],
            "reason": result["reason"], "elapsed_seconds": time.monotonic() - started,
            "artifacts": [stdout, stderr],
        })
        self.assertIn(terminal["status"], {"failed", "blocked", "state_unknown"})
        self.assertNotEqual(terminal["status"], "succeeded")
        self.assertIn("批准", terminal["result"]["reason"])
        self.assertIn(b"P4_A25_REAL_STDOUT", (fixture.source / stdout["path"]).read_bytes())
        after = fixture.state()
        self.assertEqual(after["engineering_result"], "unverified")
        self.assertEqual(after["validations"], [])
        reference = next(item for item in after["acceptances"] if item["acceptance_id"] == old_acceptance_id)
        self.assertTrue(reference["stale"])
        self.assertIn("approval_binding_changed", reference["stale_reasons"])
        self.assertEqual(store.get_task(task_id)["goal_revision"]["approved_content_hash"], old_goal["approved_content_hash"])
        self.assertNotEqual(observations["new_goal_id"], old_binding["goal_revision_id"])
        self.assertIsNone(store.claim_engineering_job("p4_a25_no_automatic_replay"))


if __name__ == "__main__":
    unittest.main()
