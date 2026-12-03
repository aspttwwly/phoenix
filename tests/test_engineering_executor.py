"""Real local sample execution, without model/provider calls or main-repository Git writes."""

import difflib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_workspace import EngineeringError, delivery_bundle_hash, validate_pure_strategy
from collaboration.worker_runtime import process_identity

SOURCE_ROOT = Path(__file__).resolve().parents[1]
CORRECT = """def positions(prices):
    result = []
    for index in range(len(prices)):
        position = 0
        if index >= 2 and prices[index - 1] > prices[index - 2]:
            position = 1
        result = result + [position]
    return result
"""
PARTIAL = CORRECT.replace("prices[index - 1] > prices[index - 2]", "prices[index] > prices[index - 1]")


class LeaseStore:
    def __init__(self, root):
        self.project_root = root
        self.active = None
        self.fence = 0
        self.processes = []

    def acquire_lease(self, task_id, job_id, holder, process_info=None):
        if self.active:
            raise EngineeringError("lease_busy", "旧租约或进程尚未核清。")
        self.fence += 1
        self.active = {"task_id": task_id, "job_id": job_id, "fencing_token": self.fence, "state": "active"}
        return dict(self.active)

    def assert_lease(self, lease):
        if self.active != lease:
            raise EngineeringError("lease_invalid", "工程租约失效。")
        return lease

    def bind_lease_process(self, lease, process_info):
        self.assert_lease(lease)
        current = process_identity(process_info["pid"])
        if not current["start_token"] or current["start_token"] != process_info["start_token"]:
            raise AssertionError("Process identity was not live at durable registration.")
        self.processes.append(process_info)

    def release_lease(self, lease, confirmed_stopped=True):
        if confirmed_stopped:
            self.active = None
        elif self.active:
            self.active["state"] = "state_unknown"


class EngineeringExecutorTests(unittest.TestCase):
    def setUp(self):
        parent = SOURCE_ROOT / ".model_committee_backups" / "p3_executor_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = LeaseStore(self.root)
        self.executor = EngineeringExecutor(self.store, SOURCE_ROOT)
        self.binding = {
            "goal_revision_id": "goal_test",
            "goal_hash": "a" * 64,
            "plan_revision_id": "plan_test",
            "plan_hash": "b" * 64,
        }
        self.count = 0
        self.workspace = self.delivery = None

    def job(self, action, payload=None, **extra):
        self.count += 1
        return {
            "job_id": f"ejob_{self.count}",
            "run_id": f"erun_{self.count}",
            "task_id": "task_sample",
            "action": action,
            "payload": payload or {},
            "approval_binding": self.binding,
            "workspace": self.workspace,
            "current_delivery": self.delivery,
            **extra,
        }

    def prepare(self):
        result = self.executor.execute(self.job("prepare_workspace"))
        self.assertEqual(result["status"], "succeeded", result)
        self.workspace, self.delivery = result["workspace"], result["delivery"]
        return result

    def apply(self, source):
        proposal = {
            "patch_text": json.dumps(
                {
                    "schema": "phoenix_function_patch_v1",
                    "edits": [{"file": "strategy.py", "symbol": "positions", "replacement": source}],
                }
            ),
            "base_delivery_id": self.delivery["delivery_id"],
            "approval_binding": self.binding,
        }
        result = self.executor.execute(self.job("apply_proposal", {"proposal": proposal}))
        if result["status"] == "succeeded":
            self.delivery = result["delivery"]
        return result

    def test_real_fail_partial_rework_pass_backtest_and_verified_rollback(self):
        self.prepare()
        baseline = self.delivery
        first = self.executor.execute(self.job("run_tests"))
        self.assertEqual(first["status"], "failed", first)
        self.assertEqual(first["validation"]["verification_status"], "verified")
        self.assertNotEqual(first["validation"]["exit_code"], 0)
        self.assertEqual(first["validation"]["summary"]["tests_run"], 4)
        applied = self.apply(PARTIAL)
        self.assertEqual(applied["status"], "succeeded", applied)
        partial = self.executor.execute(self.job("run_tests"))
        self.assertEqual(partial["status"], "failed", partial)
        experiment = {
            "experiment_id": "experiment_test",
            "method_spec": self.executor.workspaces.method_spec(self.workspace, self.delivery),
        }
        partial_backtest = self.executor.execute(
            self.job("run_backtest", {"experiment_id": "experiment_test"}, experiment=experiment)
        )
        self.assertEqual(partial_backtest["status"], "failed", partial_backtest)
        self.assertEqual(partial_backtest["validation"]["exit_code"], 0)
        self.assertEqual(partial_backtest["validation"]["verification_status"], "verified")
        self.assertEqual(partial_backtest["validation"]["oracle_status"], "failed")
        oracle = json.loads(
            (self.root / partial_backtest["validation"]["oracle_artifact"]["path"]).read_text(encoding="utf-8")
        )
        self.assertFalse(oracle["matched"])
        self.assertIn("metrics.total_return", {item["field"] for item in oracle["mismatches"]})
        applied = self.apply(CORRECT)
        self.assertEqual(applied["status"], "succeeded", applied)
        tests = self.executor.execute(self.job("run_tests"))
        self.assertEqual(tests["status"], "succeeded", tests)
        self.assertTrue(tests["validation"]["summary"]["passed"])
        experiment = {
            "experiment_id": "experiment_test",
            "method_spec": self.executor.workspaces.method_spec(self.workspace, self.delivery),
        }
        backtest = self.executor.execute(
            self.job("run_backtest", {"experiment_id": "experiment_test"}, experiment=experiment)
        )
        self.assertEqual(backtest["status"], "succeeded", backtest)
        self.assertTrue(backtest["validation"]["summary"]["synthetic_only"])
        self.assertFalse(backtest["validation"]["summary"]["hypothesis_supported"])
        self.assertEqual(backtest["validation"]["oracle_status"], "passed")
        self.assertTrue(
            self.executor.workspaces.verify_artifacts(
                first["artifacts"] + tests["artifacts"] + partial_backtest["artifacts"] + backtest["artifacts"]
            )
        )
        corrected = self.delivery
        rolled = self.executor.execute(self.job("rollback"))
        self.assertEqual(rolled["status"], "succeeded", rolled)
        self.assertNotEqual(rolled["delivery"]["delivery_id"], corrected["delivery_id"])
        self.assertEqual(rolled["delivery"]["tree_hash"], corrected["base_tree_hash"])
        self.assertNotEqual(rolled["delivery"]["tree_hash"], baseline["tree_hash"])
        self.assertGreater(len(self.store.processes), 4)
        for process in self.store.processes:
            self.assertNotEqual(process_identity(process["pid"]).get("start_token"), process["start_token"])

    def test_proposal_does_not_write_actual_source_before_apply_and_blocks_python_escape(self):
        self.prepare()
        before = self.executor.workspaces.inspect(self.workspace)
        attack = CORRECT.replace("    result = []", "    import os\n    result = []")
        result = self.apply(attack)
        self.assertEqual(result["status"], "blocked", result)
        self.assertEqual(self.executor.workspaces.inspect(self.workspace)["tree_hash"], before["tree_hash"])
        for source in (
            "def positions(prices):\n    return prices.__class__\n",
            "def positions(prices):\n    return open(1)\n",
        ):
            with self.assertRaises(EngineeringError):
                validate_pure_strategy(source)

    def test_actual_untracked_binary_deleted_and_fixed_harness_changes_are_rejected_and_preserved(self):
        self.prepare()
        root = Path(self.workspace["root"])
        unexpected = root / "unexpected.bin"
        unexpected.write_bytes(b"\x00binary")
        inspection = self.executor.workspaces.inspect(self.workspace)
        self.assertFalse(inspection["scope_ok"])
        self.assertIn("unexpected.bin", inspection["untracked_paths"])
        result = self.executor.execute(self.job("run_tests"))
        self.assertNotEqual(result["status"], "succeeded")
        self.assertTrue(unexpected.exists())
        unexpected.unlink()
        original = (root / "data.json").read_bytes()
        (root / "data.json").unlink()
        self.assertIn("deleted:data.json", self.executor.workspaces.inspect(self.workspace)["blockers"])
        (root / "data.json").write_bytes(original)
        (root / "test_strategy.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        self.assertIn("outside_scope:test_strategy.py", self.executor.workspaces.inspect(self.workspace)["blockers"])

    def test_replay_fence_unknown_lease_and_artifact_tamper_do_not_execute(self):
        original_job = self.job("prepare_workspace")
        prepared = self.executor.execute(original_job)
        self.assertEqual(prepared["status"], "succeeded", prepared)
        self.workspace, self.delivery = prepared["workspace"], prepared["delivery"]
        self.assertEqual(self.executor.execute(original_job)["status"], "state_unknown")
        self.store.active = {"state": "state_unknown"}
        self.assertEqual(self.executor.execute(self.job("run_tests"))["status"], "blocked")
        self.store.active = None
        artifact = prepared["artifacts"][0]
        (self.root / artifact["path"]).write_text("tampered", encoding="utf-8")
        with self.assertRaises(EngineeringError):
            self.executor.workspaces.verify_artifacts([artifact])
        forged = {**self.delivery, "tree_hash": "0" * 64}
        self.assertNotEqual(delivery_bundle_hash(forged), self.delivery["delivery_bundle_hash"])
        with self.assertRaises(EngineeringError):
            self.executor.workspaces.verify_delivery(self.workspace, forged)

    def test_rollback_refuses_to_overwrite_later_user_change(self):
        self.prepare()
        applied = self.apply(CORRECT)
        self.assertEqual(applied["status"], "succeeded", applied)
        root = Path(self.workspace["root"])
        (root / "strategy.py").write_text(CORRECT + "\n", encoding="utf-8")
        before = (root / "strategy.py").read_bytes()
        result = self.executor.execute(self.job("rollback"))
        self.assertNotEqual(result["status"], "succeeded")
        self.assertEqual((root / "strategy.py").read_bytes(), before)

    def test_two_applies_in_same_timestamp_keep_independent_recoverable_backups(self):
        self.prepare()
        initial_hash = self.delivery["tree_hash"]
        with patch("model_committee_patch._dt") as clock:
            clock.datetime.now.return_value.strftime.return_value = "same_second"
            first = self.apply(PARTIAL)
            self.assertEqual(first["status"], "succeeded", first)
            first_delivery = self.delivery
            second = self.apply(CORRECT)
            self.assertEqual(second["status"], "succeeded", second)
        self.assertNotEqual(first_delivery["backup_dir"], self.delivery["backup_dir"])
        second_rollback = self.executor.execute(self.job("rollback"))
        self.assertEqual(second_rollback["status"], "succeeded", second_rollback)
        self.delivery = second_rollback["delivery"]
        self.assertEqual(self.delivery["tree_hash"], first_delivery["tree_hash"])
        first_rollback = self.executor.execute(self.job("rollback", {"delivery": first_delivery}))
        self.assertEqual(first_rollback["status"], "succeeded", first_rollback)
        self.assertEqual(first_rollback["delivery"]["tree_hash"], initial_hash)

    @unittest.skipUnless(os.name == "nt", "Windows suspended-process ownership proof")
    def test_windows_process_is_bound_before_it_can_write(self):
        canary = self.root / "registered_before_start.txt"
        original = self.store.bind_lease_process

        def bind(lease, info):
            self.assertFalse(canary.exists())
            original(lease, info)

        self.store.bind_lease_process = bind
        lease = self.store.acquire_lease("task_sample", "suspended_proof", "test")
        command = [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "from pathlib import Path; Path(" + repr(str(canary)) + ").write_text('started')",
        ]
        environment = {
            key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH"}
        }
        process, tree, identity = self.executor._start_owned(command, self.root, environment, lease, lambda event: None)
        try:
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0)
            self.assertTrue(canary.exists())
            self.assertTrue(tree.empty() or tree.stop())
            self.assertEqual(process.returncode, 0)
            self.assertTrue(identity["start_token"])
        finally:
            tree.stop()
            tree.close()
            process.stdout.close()
            process.stderr.close()
            self.store.release_lease(lease)

    def test_real_store_accepts_released_execution_and_trustworthy_failed_test_receipt(self):
        store = EngineeringStore(self.root / "real_store")
        serial = 0

        def write():
            nonlocal serial
            serial += 1
            return {"actor": "local_owner", "idempotency_key": f"real-executor-integration-{serial}"}

        project = store.create_project({"name": "Synthetic integration"}, **write())["data"]["project"]
        proposed = store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "Repair sample", "success_criteria": ["Real evidence"]}},
            expected_version=project["version"],
            **write(),
        )
        project = store.decide_revision(
            "goal",
            proposed["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=proposed["data"]["project"]["version"],
            **write(),
        )["data"]["project"]
        task = store.create_task(project["project_id"], {"title": "Fixed sample"}, **write())["data"]["task"]
        proposed = store.create_plan_revision(
            task["task_id"],
            {
                "content": {
                    "objective": "Repair delayed signal",
                    "allowed_paths": ["strategy.py"],
                    "forbidden_paths": ["data.json", "config.json", "run_checks.py", "test_strategy.py"],
                    "acceptance_criteria": ["Behavior tests pass"],
                }
            },
            expected_version=task["version"],
            **write(),
        )
        task = store.decide_revision(
            "plan",
            proposed["data"]["plan_revision"]["plan_revision_id"],
            "approve",
            expected_version=proposed["data"]["task"]["version"],
            **write(),
        )["data"]["task"]
        executor = EngineeringExecutor(store, SOURCE_ROOT)
        store.command(
            task["task_id"],
            "prepare_workspace",
            {},
            expected_version=store.get_engineering(task["task_id"])["version"],
            **write(),
        )
        job = store.claim_engineering_job("integration_worker", process_identity())
        prepared = executor.execute(job)
        self.assertEqual(prepared["status"], "succeeded", prepared)
        finished = store.finish_engineering_job(job["job_id"], prepared)
        self.assertEqual(finished["status"], "succeeded", finished)
        snapshot = store.get_engineering(task["task_id"])
        store.command(
            task["task_id"],
            "run_tests",
            {"delivery_id": prepared["delivery"]["delivery_id"]},
            expected_version=snapshot["version"],
            **write(),
        )
        job = store.claim_engineering_job("integration_worker", process_identity())
        failed = executor.execute(job)
        self.assertEqual(failed["status"], "failed", failed)
        finished = store.finish_engineering_job(job["job_id"], failed)
        self.assertEqual(finished["status"], "failed", finished)
        snapshot = store.get_engineering(task["task_id"])
        self.assertEqual(snapshot["validations"][-1]["verification_status"], "verified")
        self.assertEqual(snapshot["validations"][-1]["status"], "failed")
        # Exercise the public Store text-normalization path with a raw diff.
        # Previously its stripped terminal LF made an otherwise valid hunk fail.
        root = Path(prepared["workspace"]["root"])
        original = (root / "strategy.py").read_text(encoding="utf-8")
        raw_patch = "diff --git a/strategy.py b/strategy.py\n" + "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                PARTIAL.splitlines(keepends=True),
                fromfile="a/strategy.py",
                tofile="b/strategy.py",
            )
        )
        created = store.command(
            task["task_id"],
            "create_proposal",
            {
                "patch_text": raw_patch,
                "base_delivery_id": prepared["delivery"]["delivery_id"],
                "source": "manual raw diff integration",
            },
            expected_version=snapshot["version"],
            **write(),
        )
        proposal = created["data"]["proposal"]
        self.assertFalse(proposal["patch_text"].endswith("\n"))
        snapshot = store.get_engineering(task["task_id"])
        store.command(
            task["task_id"],
            "approve_proposal",
            {"proposal_id": proposal["proposal_id"]},
            expected_version=snapshot["version"],
            **write(),
        )
        snapshot = store.get_engineering(task["task_id"])
        store.command(
            task["task_id"],
            "apply_proposal",
            {"proposal_id": proposal["proposal_id"]},
            expected_version=snapshot["version"],
            **write(),
        )
        job = store.claim_engineering_job("integration_worker", process_identity())
        applied = executor.execute(job)
        self.assertEqual(applied["status"], "succeeded", applied)
        finished = store.finish_engineering_job(job["job_id"], applied)
        self.assertEqual(finished["status"], "succeeded", finished)
        self.assertEqual((root / "strategy.py").read_text(encoding="utf-8"), PARTIAL)

    @unittest.skipUnless(os.name == "nt", "Windows JobObject owner-exit proof")
    def test_windows_hard_owner_exit_terminates_owned_child(self):
        script = """import json, os, sys, time
from pathlib import Path
sys.path.insert(0, SOURCE_PATH)
from collaboration.engineering_executor import EngineeringExecutor
class Store:
    project_root = Path(sys.argv[1])
    def assert_lease(self, lease): return lease
    def bind_lease_process(self, lease, info): pass
store = Store()
executor = EngineeringExecutor(store, SOURCE_PATH)
root = store.project_root
canary = root / 'hard_exit_child_started.txt'
command = [sys.executable, '-I', '-B', '-c', "import time; from pathlib import Path; Path(" + repr(str(canary)) + ").write_text('running'); time.sleep(30)"]
environment = {key:value for key,value in os.environ.items() if key.upper() in {'SYSTEMROOT','WINDIR','PATH'}}
process, tree, identity = executor._start_owned(command, root, environment, {}, lambda event: None)
(root / 'hard_exit_identity.json').write_text(json.dumps(identity))
deadline = time.monotonic() + 5
while not canary.exists() and time.monotonic() < deadline: time.sleep(0.01)
os._exit(0 if canary.exists() else 7)
""".replace("SOURCE_PATH", repr(str(SOURCE_ROOT)))
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", script, str(self.root)],
            cwd=self.root,
            shell=False,
            capture_output=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        recorded = json.loads((self.root / "hard_exit_identity.json").read_text())
        self.assertTrue((self.root / "hard_exit_child_started.txt").exists())
        deadline = time.monotonic() + 3
        while (
            process_identity(recorded["pid"]).get("start_token") == recorded["start_token"]
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
        self.assertNotEqual(process_identity(recorded["pid"]).get("start_token"), recorded["start_token"])

    @unittest.skipUnless(os.name == "nt", "Windows exited-process handle regression")
    def test_exited_process_is_not_alive_while_popen_handle_is_still_open(self):
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "import time; time.sleep(0.1)"],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            self.assertTrue(process_identity(process.pid)["start_token"])
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0)
            self.assertTrue(int(process._handle))
            self.assertIsNone(process_identity(process.pid)["start_token"])
        finally:
            process.stdout.close()
            process.stderr.close()


if __name__ == "__main__":
    unittest.main()
