"""Independent EX01 integration checks; no supplier calls or research execution."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration import ex01_registry as ex01
from collaboration.domain import CollaborationError
from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_model_jobs import model_packet
from collaboration.engineering_service import EngineeringService
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_workspace import EngineeringError
from collaboration.pilot_registry import (
    PILOT_ADAPTER_ID,
    adapter_for_plan,
    engineering_pilot_policy,
    required_validation_kinds,
)
from collaboration.pilot_validation import check_pilot_result
from collaboration.worker_runtime import process_identity
from collaboration.workspace_factory import workspace_manager
from web.api.engineering_models import EngineeringCommandRequest

ROOT = Path(__file__).resolve().parents[1]


class Ex01IntegrationTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups" / "ex01_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = EngineeringStore(self.root)
        self.service = EngineeringService(self.store, ROOT)
        self.counter = 0
        project = self.store.create_project({"name": "EX01 integration fixture"}, **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(project["project_id"], {"content": {
            "objective": "Repair EX01 only in an independent copy",
            "success_criteria": ["Opening cash is causal", "Original source remains unchanged"],
        }}, expected_version=project["version"], **self.write())["data"]
        self.project = self.store.decide_revision("goal", goal["goal_revision"]["goal_revision_id"], "approve",
            expected_version=goal["project"]["version"], **self.write())["data"]["project"]

    def write(self):
        self.counter += 1
        return {"actor": "local_owner", "idempotency_key": "ex01-integration-" + str(self.counter)}

    def task(self, *, paths=None, approve=True):
        task = self.store.create_task(self.project["project_id"], {"title": "Repair EX01"}, **self.write())["data"]["task"]
        result = self.store.create_plan_revision(task["task_id"], {"content": {
            "objective": "EX01: opening buys must not use later intraday proceeds",
            "allowed_paths": list(ex01.ALLOWED_PATHS) if paths is None else paths,
            "forbidden_paths": ["run_pilot_checks.py", "data.json", "config.json"],
            "acceptance_criteria": ["All registered EX01 checks pass", "Only the permitted body changes"],
            "steps": ["Approve", "Prepare", "Propose", "Apply", "Test", "Independent review", "Accept"],
        }}, expected_version=task["version"], **self.write())["data"]
        if approve:
            task = self.store.decide_revision("plan", result["plan_revision"]["plan_revision_id"], "approve",
                expected_version=result["task"]["version"], **self.write())["data"]["task"]
        else:
            task = result["task"]
        return task

    def state(self, task):
        return self.store.get_engineering(task["task_id"])

    def command(self, task, action, payload):
        return self.service.command(task["task_id"], action, payload,
            expected_version=self.state(task)["version"], **self.write())

    def get(self, task):
        with patch.object(self.service, "profiles", return_value=[]):
            return self.service.get(task["task_id"])

    def prepare(self):
        task = self.task()
        self.command(task, "prepare_workspace", {"adapter_id": ex01.ADAPTER_ID})
        job = self.store.claim_engineering_job("ex01_integration_fixture", process_identity())
        self.assertEqual(job["action"], "prepare_workspace")
        outcome = EngineeringExecutor(self.store, ROOT).execute(job)
        result = self.store.finish_engineering_job(job["job_id"], outcome)
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        state = self.state(task)
        delivery = next(item for item in state["deliveries"] if item["delivery_id"] == state["current_delivery_id"])
        return task, state["workspace"], delivery

    @staticmethod
    def receipt(policy, *, code_hash="a" * 64):
        return {
            "schema": policy["result_schema"], "command_id": policy["command_id"], "code_hash": code_hash,
            "checks": policy["check_count"], "failed": 0, "success": True,
            "original_tests": [{"name": name, "passed": True} for name in policy["original_tests"]],
            "oracle_checks": [{"name": name, "passed": True} for name in policy["oracle_checks"]],
        }

    def test_unknown_broadened_or_ambiguous_scope_never_opens_execution(self):
        for paths in ([*ex01.ALLOWED_PATHS, "extra.py"], ["execute.py"], ["unknown.py"]):
            with self.subTest(paths=paths):
                task = self.task(paths=paths)
                state = self.get(task)
                self.assertEqual(state["adapter_status"], "unsupported")
                self.assertIsNone(state["selected_adapter_id"])
                self.assertIsNone(state["workspace"])
                with self.assertRaises(CollaborationError):
                    self.command(task, "prepare_workspace", {"adapter_id": ex01.ADAPTER_ID})
                self.assertEqual(self.state(task)["jobs"], [])
        with self.assertRaises(EngineeringError):
            workspace_manager(self.root, ROOT, adapter_id="unregistered_mr_project")
        with self.assertRaises(CollaborationError):
            engineering_pilot_policy("unregistered_mr_project")
        with self.assertRaises(CollaborationError):
            self.task(paths=[])

    def test_public_prepare_command_accepts_only_registered_adapter_without_directory(self):
        request = EngineeringCommandRequest.model_validate({
            "expected_version": 0, "action": "prepare_workspace", "payload": {"adapter_id": ex01.ADAPTER_ID},
        })
        self.assertEqual(request.payload["adapter_id"], ex01.ADAPTER_ID)
        for payload in ({"adapter_id": "arbitrary_project"},
                        {"adapter_id": ex01.ADAPTER_ID, "source_root": str(ex01.SOURCE_ROOT)},
                        {"adapter_id": ex01.ADAPTER_ID, "command": "run.py"}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                EngineeringCommandRequest.model_validate({"expected_version": 0,
                    "action": "prepare_workspace", "payload": payload})

    def test_windows_scope_spelling_is_canonicalized_before_adapter_selection(self):
        task = self.task(paths=[ex01.ALLOWED_PATHS[0].replace("/", "\\")])
        active = self.store.get_task(task["task_id"])["plan_revision"]["content"]
        self.assertEqual(active["allowed_paths"], list(ex01.ALLOWED_PATHS))
        self.assertEqual(adapter_for_plan(active), ex01.ADAPTER_ID)

    def test_exact_pending_plan_is_visible_but_cannot_prepare_or_dispatch(self):
        task = self.task(approve=False)
        state = self.get(task)
        self.assertEqual(state["adapter_status"], "registered")
        self.assertEqual(state["selected_adapter_id"], ex01.ADAPTER_ID)
        self.assertEqual(state["pilot_spec"]["command_id"], ex01.COMMAND_ID)
        self.assertEqual(state["pilot_spec"]["allowed_paths"], list(ex01.ALLOWED_PATHS))
        self.assertNotIn("prepare_workspace", state["allowed_actions"])
        self.assertEqual(state["jobs"], [])
        with self.assertRaises(CollaborationError):
            self.command(task, "prepare_workspace", {"adapter_id": ex01.ADAPTER_ID})
        self.assertEqual(self.state(task)["jobs"], [])

    def test_approved_ex01_cannot_select_sample_or_old_pilot_adapter(self):
        task = self.task()
        self.assertEqual(adapter_for_plan(self.store.get_task(task["task_id"])["plan_revision"]["content"]), ex01.ADAPTER_ID)
        for adapter in ("recoverable_sample_v1", PILOT_ADAPTER_ID):
            with self.subTest(adapter=adapter), self.assertRaises(CollaborationError) as caught:
                self.command(task, "prepare_workspace", {"adapter_id": adapter})
            self.assertEqual(caught.exception.code, "invalid_adapter")
        self.assertEqual(self.state(task)["jobs"], [])

    def test_preparation_materializes_only_fixed_copy_and_no_follow_on_jobs(self):
        task, workspace, delivery = self.prepare()
        state = self.get(task)
        self.assertEqual(workspace["adapter_id"], ex01.ADAPTER_ID)
        self.assertEqual(delivery["adapter_id"], ex01.ADAPTER_ID)
        self.assertTrue(Path(workspace["root"]).is_relative_to(self.root))
        self.assertFalse(Path(workspace["root"]).is_relative_to(ex01.SOURCE_ROOT))
        self.assertEqual(workspace["allowed_paths"], list(ex01.ALLOWED_PATHS))
        self.assertEqual(workspace["execution_owner"], "phoenix_ex01_copy")
        self.assertFalse(workspace["agent_workspace_enabled"])
        self.assertEqual(delivery["code_hash"], ex01.SOURCE_HASHES[ex01.ALLOWED_PATHS[0]])
        self.assertEqual(required_validation_kinds(workspace), {"tests"})
        self.assertEqual(state["research_result"], "not_applicable")
        self.assertFalse(state["backtest_applicable"])
        self.assertEqual(state["engineering_result"], "unverified")
        self.assertEqual([job["action"] for job in state["jobs"]], ["prepare_workspace"])
        self.assertEqual(state["validations"], [])
        self.assertEqual(state["reviews"], [])
        self.assertEqual(state["acceptances"], [])
        self.assertFalse(self.store.get_task(task["task_id"])["release_authorized"])

    def test_ex01_research_commands_are_rejected_without_enqueuing_work(self):
        task = self.task()
        for action, payload in (("register_experiment", {"method_id": "fixed_prices_costs_v1", "reason": "Invalid EX01 research"}),
                                ("run_backtest", {"delivery_id": "no-delivery", "experiment_id": "no-experiment"})):
            with self.subTest(action=action), self.assertRaises(CollaborationError) as caught:
                self.command(task, action, payload)
            self.assertEqual(caught.exception.code, "backtest_not_applicable")
        self.assertEqual(self.state(task)["jobs"], [])

    def test_actual_ex01_packets_have_exact_scope_and_engineering_only_review(self):
        task, workspace, delivery = self.prepare()
        manager = workspace_manager(self.root, ROOT, workspace)
        for action, schema in (("request_model_proposal", "phoenix_engineering_proposal_v1"),
                               ("request_review", "phoenix_engineering_review_v1"),
                               ("request_acceptance", "phoenix_engineering_acceptance_v1")):
            with self.subTest(action=action):
                encoded = model_packet(self.store, {"task_id": task["task_id"], "workspace": workspace,
                    "current_delivery": delivery, "action": action, "payload": {"instruction": "Only EX01"}}, manager)
                header, evidence = encoded.split("\nBEGIN_EVIDENCE_JSON\n", 1)
                packet = json.loads(evidence.rsplit("\nEND_EVIDENCE_JSON", 1)[0])
                self.assertIn(schema, header)
                self.assertNotIn("relative_hashes", header)
                self.assertNotIn("positions(prices)", header)
                self.assertNotIn("passing fixed backtest", header)
                self.assertNotIn("synthetic engineering exercise", header)
                self.assertEqual(packet["base_delivery_id"], delivery["delivery_id"])
                self.assertEqual(packet["base_tree_hash"], delivery["tree_hash"])
                self.assertEqual(packet["delivery_bundle_hash"], delivery["delivery_bundle_hash"])
                self.assertEqual(packet["required_checks"], ["tests"])
                self.assertFalse(packet["backtest_applicable"])
                self.assertFalse(packet["method_spec"]["applicable"])
                self.assertIn(ex01.ALLOWED_PATHS[0], packet["files"])
                self.assertNotIn("strategy.py", packet["files"])
                self.assertEqual(packet["source_registration"]["adapter_id"], ex01.ADAPTER_ID)
                if action == "request_model_proposal":
                    self.assertIn("body of run_day", header)
                    self.assertIn("EX02 and EX03", header)
                    self.assertIn("separate human approval", header)
                else:
                    self.assertIn("backtest is not applicable", header.lower())

    def test_results_cannot_borrow_old_pilot_schema_or_drop_checks(self):
        policy = engineering_pilot_policy(ex01.ADAPTER_ID)
        delivery = {"code_hash": "a" * 64, "adapter_id": ex01.ADAPTER_ID}
        correct = self.receipt(policy)
        self.assertTrue(check_pilot_result(correct, delivery=delivery, exit_code=0))
        old = self.receipt(engineering_pilot_policy(PILOT_ADAPTER_ID))
        invalid = [old]
        for update in ({"schema": old["schema"]}, {"command_id": old["command_id"]},
                       {"code_hash": "b" * 64}, {"checks": True}, {"success": 1},
                       {"failed": 1}, {"checks": policy["check_count"] - 1}):
            invalid.append({**correct, **update})
        dropped = copy.deepcopy(correct)
        dropped["oracle_checks"].pop()
        invalid.append(dropped)
        duplicated = copy.deepcopy(correct)
        duplicated["oracle_checks"][-1] = copy.deepcopy(duplicated["oracle_checks"][0])
        invalid.append(duplicated)
        hidden_failure = copy.deepcopy(correct)
        hidden_failure["oracle_checks"][0]["passed"] = False
        invalid.append(hidden_failure)
        for index, value in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(CollaborationError) as caught:
                check_pilot_result(value, delivery=delivery, exit_code=0)
            self.assertEqual(caught.exception.code, "pilot_result_invalid")
        failed = copy.deepcopy(correct)
        failed["oracle_checks"][0]["passed"] = False
        failed.update(failed=1, success=False)
        self.assertFalse(check_pilot_result(failed, delivery=delivery, exit_code=1))
        with self.assertRaises(CollaborationError):
            check_pilot_result(failed, delivery=delivery, exit_code=0)


if __name__ == "__main__":
    unittest.main()
