"""EX01 registration and selected commands remain independent owner actions."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from collaboration.engineering_store import EngineeringStore
from scripts import ex01_step as step


class StoreClient:
    """Only public store registration APIs; no worker or model is constructed."""

    def __init__(self, root):
        self.store = EngineeringStore(root)
        self.calls = []

    def request(self, path, body=None, *, key=None):
        self.calls.append((path, copy.deepcopy(body)))
        arguments = {"actor": "local_owner", "idempotency_key": key or "test-" + str(len(self.calls))}
        if path == "/projects":
            return self.store.create_project(body, **arguments)
        if path.startswith("/projects/") and path.endswith("/goals"):
            return self.store.create_goal_revision(path.split("/")[2], {"content": body["content"]},
                                                  expected_version=body["expected_version"], **arguments)
        if path.startswith("/projects/"):
            return self.store.get_project(path.split("/")[2])
        if path == "/approvals":
            return self.store.decide_revision(body["subject_type"], body["revision_id"], body["decision"],
                                              expected_version=body["expected_version"], reason=body["reason"], **arguments)
        if path == "/tasks":
            return self.store.create_task(body["project_id"], {key: body[key] for key in ("title", "description")}, **arguments)
        if path.endswith("/plans"):
            return self.store.create_plan_revision(path.split("/")[2], {"content": body["content"]},
                                                  expected_version=body["expected_version"], **arguments)
        if path.startswith("/tasks/"):
            return self.store.get_task(path.split("/")[2])
        raise AssertionError("An unselected execution action was requested: " + path)


class Ex01StepTests(unittest.TestCase):
    def setUp(self):
        parent = step.ROOT / ".model_committee_backups/ex01_cli_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.client = StoreClient(self.root)
        self.receipt = {}
        self.saved = []

    def save(self, value):
        self.saved.append(copy.deepcopy(value))

    def seed(self):
        return step.seed(self.client, self.receipt, self.save,
                         baseline={"acceptance_source_count": 37, "original_acceptance": "rework"})

    def test_seed_has_pending_goal_no_tasks_no_approvals_and_reuses_ids(self):
        self.seed()
        project = self.client.store.get_project(self.receipt["project_id"])
        self.assertIsNone(project["approved_goal"])
        self.assertEqual(project["goal_revisions"][0]["decision"], "pending")
        self.assertEqual(self.client.store.list_tasks(), [])
        calls = len(self.client.calls)
        step.seed(self.client, self.receipt, self.save)
        self.assertEqual(len(self.client.calls), calls)
        self.assertFalse(any(path == "/approvals" for path, _ in self.client.calls))

    def test_goal_task_and_plan_each_require_their_selected_action(self):
        self.seed()
        step.dispatch(self.client, "approve-goal", self.receipt, self.save)
        self.assertEqual(self.client.store.list_tasks(), [])
        step.dispatch(self.client, "create-task", self.receipt, self.save)
        task = self.client.store.get_task(self.receipt["task_id"])
        self.assertIsNone(task["plan_revision"])
        self.assertEqual(task["plan_revisions"][0]["decision"], "pending")
        self.assertEqual(task["jobs"], [])
        engineering = self.client.store.get_engineering(task["task_id"])
        self.assertEqual(engineering["jobs"], [])
        self.assertIsNone(engineering["workspace"])
        step.dispatch(self.client, "approve-plan", self.receipt, self.save)
        task = self.client.store.get_task(task["task_id"])
        self.assertEqual(task["status"], "ready")
        self.assertEqual(self.client.store.get_engineering(task["task_id"])["jobs"], [])

    def test_only_api_flash_profile_can_be_selected(self):
        profiles = [{"profile_id": "pro", "runner": "api_chat", "model": "deepseek-v4-pro", "roles": ["implementer"]},
                    {"profile_id": "flash-via-cli", "runner": "qwen_headless", "model": "deepseek-flash", "roles": ["implementer"]},
                    {"profile_id": "api-flash", "runner": "api_chat", "model": "deepseek-flash", "roles": ["implementer"]}]
        self.assertEqual(step.deepseek_profile(profiles), "api-flash")
        with self.assertRaises(ValueError):
            step.deepseek_profile(profiles[:2])

    def test_proposal_binds_current_delivery_without_mutating_state(self):
        state = {"current_delivery_id": "current", "deliveries": [
            {"delivery_id": "old", "tree_hash": "a" * 64}, {"delivery_id": "current", "tree_hash": "b" * 64}]}
        before = copy.deepcopy(state)
        payload = step.proposal_payload(state, "api-flash")
        self.assertIn(json.dumps({"base_delivery_id": "current", "base_tree_hash": "b" * 64}), payload["instruction"])
        self.assertNotIn("a" * 64, payload["instruction"])
        self.assertEqual(state, before)
        with self.assertRaises(ValueError):
            step.proposal_payload({"current_delivery_id": "missing", "deliveries": state["deliveries"]}, "api-flash")

    def test_review_and_acceptance_use_sol_but_are_separate_payloads(self):
        state = {"current_delivery_id": "current", "proposals": [{"proposal_id": "proposal"}]}
        for action in ("request_review", "request_acceptance"):
            self.assertEqual(step.command_payload(action, state), {"delivery_id": "current", "profile_id": "codex-sol-discussion"})
        self.assertEqual(step.command_payload("apply_proposal", state), {"proposal_id": "proposal"})
        self.assertNotIn("run_tests", str(step.command_payload("apply_proposal", state)))

    def test_plan_freezes_every_registered_runtime_file_except_allowed_source(self):
        from collaboration.ex01_registry import ALLOWED_PATHS, RUNTIME_FILES

        self.assertEqual(set(step.PLAN["forbidden_paths"]), set(RUNTIME_FILES) - set(ALLOWED_PATHS))
        self.assertIn("run_pilot_checks.py", step.PLAN["forbidden_paths"])
        self.assertIn("osc_optimizer/src/osc_optimizer/mr_structure/engine.py", step.PLAN["forbidden_paths"])

    def test_design_uses_pinned_fixture_without_reading_original_project(self):
        with patch.object(step, "SOURCE", self.root / "absent_original"):
            message = step.design_text()
        self.assertIn("mr_ex01_v1", message)
        self.assertIn("def run_day", message)
        self.assertIn("不构成执行许可", message)
        self.assertLessEqual(len(message), 20000)

    def test_data_root_rejects_daily_backup_root_and_outside(self):
        self.assertEqual(step.checked_data_root(self.root), self.root.resolve())
        for bad in (step.ROOT, step.ROOT / ".model_committee_backups", step.ROOT.parent / "elsewhere"):
            with self.assertRaises(ValueError):
                step.checked_data_root(bad)

    def test_wrong_launcher_identity_blocks_before_creating_session(self):
        with patch.object(step.OwnerClient, "_request", return_value={"product": "other"}) as request:
            with self.assertRaises(ValueError):
                step.OwnerClient(8784, self.root)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[0], "/api/launcher/status")

    @staticmethod
    def completed_authority():
        task = {"task_id": "task_current", "version": 9, "status": "completed", "completion_kind": "engineering_delivery",
                "engineering_result": "passed", "release_authorized": False}
        state = {"task_id": "task_current", "version": 7, "state": "completed", "engineering_result": "passed",
                 "current_delivery_id": "delivery_current",
                 "deliveries": [{"delivery_id": "delivery_current", "delivery_bundle_hash": "b" * 64, "stale": False}],
                 "acceptances": [{"acceptance_id": "acceptance_current", "delivery_id": "delivery_current",
                                  "delivery_bundle_hash": "b" * 64, "verdict": "pass", "stale": False}]}
        return task, state

    def test_accept_only_observes_matching_completed_authority_without_any_post(self):
        task, state = self.completed_authority()
        client = Mock()
        client.request.side_effect = [task, state]
        receipt = {"schema": "phoenix_ex01_seed_v1", "adapter_id": step.ADAPTER_ID,
                   "project_id": "project", "task_id": "task_current"}
        result = step.dispatch(client, "accept", receipt, self.save)
        self.assertTrue(result["accepted"])
        self.assertTrue(result["read_only"])
        self.assertFalse(result["new_approval_recorded"])
        self.assertEqual(result["acceptance_id"], "acceptance_current")
        self.assertEqual(client.request.call_count, 2)
        self.assertTrue(all(len(call.args) == 1 for call in client.request.call_args_list))
        self.assertFalse(any("/actions" in call.args[0] for call in client.request.call_args_list))

    def test_accept_rejects_stale_acceptance_changed_delivery_and_administrative_archive(self):
        for mutation in ("stale", "different_hash", "different_delivery", "manual_record", "unverified"):
            with self.subTest(mutation=mutation):
                task, state = self.completed_authority()
                if mutation == "stale":
                    state["acceptances"][0]["stale"] = True
                elif mutation == "different_hash":
                    state["acceptances"][0]["delivery_bundle_hash"] = "c" * 64
                elif mutation == "different_delivery":
                    state["acceptances"][0]["delivery_id"] = "old"
                elif mutation == "manual_record":
                    task["completion_kind"] = "manual_record"
                else:
                    state["engineering_result"] = "unverified"
                with self.assertRaises(ValueError):
                    step.acceptance_receipt(task, state)

    def test_discussion_resolution_posts_only_selected_job_and_explicit_abandon(self):
        task = {"task_id": "task_current", "version": 9}
        client = Mock()
        client.request.side_effect = [{"task_id": "task_current"}, {"resolved": True}]
        result = step.recovery_action(client, "resolve-discussion", task,
                                      {"job_id": "cjob_exact", "reason": " inspected local failure "}, key="explicit")
        self.assertTrue(result["resolved"])
        self.assertEqual(client.request.call_count, 2)
        self.assertEqual(client.request.call_args.args, ("/conversations/jobs/cjob_exact/resolve",
                         {"reason": "inspected local failure", "expected_version": 9, "decision": "abandon"}))
        self.assertEqual(client.request.call_args.kwargs, {"key": "explicit"})

    def test_engineering_resolution_uses_engineering_version_and_no_new_job(self):
        task = {"task_id": "task_current", "version": 9}
        client = Mock()
        client.request.side_effect = [{"task_id": "task_current"}, {"version": 27}, {"resolved": True}]
        step.recovery_action(client, "resolve-engineering", task, {"job_id": "ejob_exact", "reason": "inspect before continuation"})
        self.assertEqual(client.request.call_count, 3)
        self.assertEqual(client.request.call_args.args, ("/engineering/jobs/ejob_exact/resolve",
                         {"reason": "inspect before continuation", "expected_version": 27}))

    def test_recovery_rejects_missing_payload_and_cross_task_job_without_post(self):
        task = {"task_id": "task_current", "version": 9}
        client = Mock()
        with self.assertRaises(ValueError):
            step.recovery_action(client, "resolve-discussion", task, None)
        client.request.assert_not_called()
        client.request.return_value = {"task_id": "task_elsewhere"}
        with self.assertRaises(ValueError):
            step.recovery_action(client, "resolve-discussion", task, {"job_id": "cjob_exact", "reason": "inspect"})
        self.assertEqual(client.request.call_count, 1)

    def test_recover_implementer_requires_exact_session_role_and_flash_route(self):
        task = {"task_id": "task_current", "version": 9}
        client = Mock()
        client.request.side_effect = [
            {"sessions": [{"session_id": "session_exact", "role": "implementer", "state": "active"}]},
            [{"profile_id": "api-flash", "runner": "api_chat", "model": "deepseek-flash", "roles": ["implementer"]}],
            {"session": "replacement"},
        ]
        step.recovery_action(client, "recover-implementer", task,
                             {"session_id": "session_exact", "role": "implementer", "profile_id": "api-flash", "reason": "explicit replacement"})
        self.assertEqual(client.request.call_count, 3)
        self.assertEqual(client.request.call_args.args, ("/conversations/tasks/task_current/sessions/session_exact/recover",
                         {"profile_id": "api-flash", "reason": "explicit replacement", "expected_version": 9}))
        self.assertFalse(any("/messages" in call.args[0] for call in client.request.call_args_list))

    def test_recover_implementer_never_falls_back_to_pro_or_other_role(self):
        task = {"task_id": "task_current", "version": 9}
        client = Mock()
        payload = {"session_id": "session_exact", "role": "reviewer", "profile_id": "api-pro", "reason": "inspect"}
        with self.assertRaises(ValueError):
            step.recovery_action(client, "recover-implementer", task, payload)
        client.request.assert_not_called()
        payload["role"] = "implementer"
        client.request.side_effect = [
            {"sessions": [{"session_id": "session_exact", "role": "implementer", "state": "active"}]},
            [{"profile_id": "api-pro", "runner": "api_chat", "model": "deepseek-v4-pro", "roles": ["implementer"]}],
        ]
        with self.assertRaises(ValueError):
            step.recovery_action(client, "recover-implementer", task, payload)
        self.assertEqual(client.request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
