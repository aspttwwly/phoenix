"""EX03 manual boundaries, short paths, profile identity and cumulative budget."""

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from collaboration.engineering_store import EngineeringStore
from scripts import ex03


class StoreClient:
    def __init__(self, root):
        self.store = EngineeringStore(root)
        self.calls = []

    def request(self, path, body=None, *, key=None):
        self.calls.append((path, copy.deepcopy(body)))
        arguments = {"actor": "local_owner", "idempotency_key": key or "ex03test-" + str(len(self.calls))}
        parts = path.split("/")
        if path == "/projects":
            return self.store.create_project(body, **arguments)
        if path.startswith("/projects/") and path.endswith("/goals"):
            return self.store.create_goal_revision(parts[2], {"content": body["content"]}, expected_version=body["expected_version"], **arguments)
        if path.startswith("/projects/"):
            return self.store.get_project(parts[2])
        if path == "/approvals":
            return self.store.decide_revision(body["subject_type"], body["revision_id"], body["decision"],
                                              expected_version=body["expected_version"], reason=body["reason"], **arguments)
        if path == "/tasks":
            return self.store.create_task(body["project_id"], {name: body[name] for name in ("title", "description")}, **arguments)
        if path.endswith("/plans"):
            return self.store.create_plan_revision(parts[2], {"content": body["content"]}, expected_version=body["expected_version"], **arguments)
        if path.startswith("/tasks/"):
            return self.store.get_task(parts[2])
        raise AssertionError("Unselected action: " + path)


class Ex03CLITests(unittest.TestCase):
    def test_http_model_accepts_only_the_registered_ex03_adapter_and_fixed_payload(self):
        from pydantic import ValidationError

        from web.api.engineering_models import EngineeringCommandRequest

        body = {"action": "prepare_workspace", "expected_version": 1, "payload": {"adapter_id": "mr_ex03_v1"}}
        self.assertEqual(EngineeringCommandRequest.model_validate(body).payload, body["payload"])
        for payload in ({"adapter_id": "mr_ex04_v1"}, {"adapter_id": "mr_ex03_v1", "root": "outside"}):
            with self.assertRaises(ValidationError):
                EngineeringCommandRequest.model_validate({**body, "payload": payload})

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix=".ex03t_", dir=ex03.ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.client = StoreClient(self.root)
        self.receipt = {}
        self.saved = []

    def save(self, value):
        self.saved.append(copy.deepcopy(value))

    def registration(self):
        ex03.seed(self.client, self.receipt, self.save, baseline={"acceptance_source_count": 37, "ex03_result": "unverified"})
        ex03.dispatch(self.client, "approve-goal", self.receipt, self.save)
        ex03.dispatch(self.client, "task", self.receipt, self.save)

    def test_seed_creates_only_pending_goal_and_resumes_existing_registration(self):
        ex03.seed(self.client, self.receipt, self.save, baseline={"ex03_result": "unverified"})
        project = self.client.store.get_project(self.receipt["project_id"])
        self.assertIsNone(project["approved_goal"])
        self.assertEqual(project["goal_revisions"][0]["decision"], "pending")
        self.assertEqual(self.client.store.list_tasks(), [])
        calls = len(self.client.calls)
        ex03.seed(self.client, self.receipt, self.save)
        self.assertEqual(len(self.client.calls), calls)
        self.assertFalse(any(path == "/approvals" for path, _ in self.client.calls))
        self.assertEqual(self.receipt["adapter_id"], "mr_ex03_v1")

    def test_task_is_pending_plan_and_never_queues_execution_or_model(self):
        self.registration()
        task = self.client.store.get_task(self.receipt["task_id"])
        self.assertIsNone(task["plan_revision"])
        self.assertEqual(task["plan_revisions"][0]["decision"], "pending")
        self.assertEqual(task["jobs"], [])
        engineering = self.client.store.get_engineering(task["task_id"])
        self.assertIsNone(engineering["workspace"])
        self.assertEqual(engineering["jobs"], [])
        ex03.dispatch(self.client, "approve-plan", self.receipt, self.save)
        self.assertEqual(self.client.store.get_task(task["task_id"])["status"], "ready")
        self.assertEqual(self.client.store.get_engineering(task["task_id"])["jobs"], [])

    def test_plan_freezes_flat_runtime_and_payload_cannot_expand_write_scope(self):
        self.registration()
        before = len(self.client.calls)
        for paths in (["execute.py", "contracts.py"], ["osc_optimizer/src/execute.py"]):
            bad = {**ex03.PLAN, "allowed_paths": paths}
            with self.assertRaises(ValueError):
                ex03.dispatch(self.client, "plan", self.receipt, self.save, payload=bad)
        self.assertEqual(sum(body is not None for _, body in self.client.calls[before:]), 0)
        self.assertEqual(set(ex03.PLAN["forbidden_paths"]), set(ex03.RUNTIME_FILES) - {"execute.py"})

    def test_fixed_data_root_and_atomic_path_length_preflight(self):
        self.assertEqual(ex03.checked_data_root(), ex03.ROOT.resolve() / ".ex03/u")
        for bad in (ex03.ROOT, ex03.ROOT / ".model_committee_backups/ex01", ex03.ROOT.parent / ".ex03"):
            with self.assertRaises(ValueError):
                ex03.checked_data_root(bad)
        self.assertLessEqual(len(str(ex03.checked_output(ex03.DATA / "steps/123456abcdef.json"))) + 13, 180)
        with self.assertRaises(ValueError):
            ex03.checked_output(ex03.DATA / ("x" * 160))
        with self.assertRaises(ValueError):
            ex03.checked_output(ex03.ROOT / "outside.json")

    def test_evidence_path_preflight_blocks_before_connecting_or_mutating(self):
        with patch.object(ex03, "checked_data_root", return_value=self.root), \
                patch.object(ex03, "checked_output", side_effect=[self.root / "seed.json", ValueError("path too long")]), \
                patch.object(ex03, "OwnerClient") as client, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ex03.main(["seed"]), 1)
        client.assert_not_called()

    def test_sol_and_flash_do_not_fallback_or_accept_disabled_routes(self):
        good = {"profile_id": "codex-sol-discussion", "runner": "codex_exec", "model": "gpt-6-sol", "roles": ["planner", "reviewer", "acceptor"]}
        ex03._require_sol([good], "planner")
        for changed in ({"model": "gpt-6.1-sol"}, {"runner": "api_chat"}, {"profile_id": "other"}, {"enabled": False}):
            with self.assertRaises(ValueError):
                ex03._require_sol([{**good, **changed}], "planner")
        flash = {"profile_id": ex03.FLASH_PROFILE, "runner": "api_chat", "model": "deepseek-flash", "roles": ["implementer"],
                 "request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768}}
        self.assertEqual(ex03._flash([flash]), ex03.FLASH_PROFILE)
        for changed in ({"model": "deepseek-pro"}, {"runner": "qwen_headless"}, {"enabled": False}, {"request_options": {}},
                        {"profile_id": "api-flash"},
                        {"request_options": {"thinking": {"type": "disabled"}, "max_tokens": 16384}},
                        {"request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 16384}},
                        {"request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "high", "max_tokens": 16384}},
                        {"request_options": {"thinking": {"type": "enabled"}, "max_tokens": 16384}}):
            with self.assertRaises(ValueError):
                ex03._flash([{**flash, **changed}])

    def test_payload_cannot_change_design_session_or_skip_session_phase(self):
        self.registration()
        task = self.client.store.get_task(self.receipt["task_id"])
        profile = {"profile_id": ex03.SOL_PROFILE, "runner": "codex_exec", "model": "gpt-6-sol", "roles": ["planner"]}
        client = Mock()
        client.request.side_effect = [task, [profile], {"sessions": []}]
        with self.assertRaises(ValueError):
            ex03.dispatch(client, "design", self.receipt, self.save)
        self.assertTrue(all(len(call.args) == 1 for call in client.request.call_args_list))
        client.reset_mock()
        client.request.side_effect = [task, [profile], {"sessions": [{"session_id": "my-session", "role": "planner", "state": "active", "profile_id": ex03.SOL_PROFILE}]}]
        with self.assertRaises(ValueError):
            ex03.dispatch(client, "design", self.receipt, self.save, payload={"text": "x", "session_id": "other"})
        self.assertTrue(all(len(call.args) == 1 for call in client.request.call_args_list))

    def test_manual_proposal_override_cannot_call_pro_or_cli(self):
        self.registration()
        task = self.client.store.get_task(self.receipt["task_id"])
        flash = {"profile_id": ex03.FLASH_PROFILE, "runner": "api_chat", "model": "deepseek-flash", "roles": ["implementer"],
                 "request_options": {"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 32768}}
        for wrong in ({"profile_id": "pro", "runner": "api_chat", "model": "deepseek-pro", "roles": ["implementer"]},
                      {"profile_id": "qwen", "runner": "qwen_headless", "model": "deepseek-flash", "roles": ["implementer"]}):
            client = Mock()
            client.request.side_effect = [task, {"version": 2}, [flash, wrong]]
            with self.assertRaises(ValueError):
                ex03.dispatch(client, "request_model_proposal", self.receipt, self.save,
                              payload={"profile_id": wrong["profile_id"], "instruction": "only EX03"})
            self.assertTrue(all(len(call.args) == 1 for call in client.request.call_args_list))

    def test_budget_explicit_initialization_idempotency_and_preserved_accounting(self):
        self.registration()
        with patch.object(ex03, "checked_data_root", return_value=self.root):
            result = ex03.configure_budget(self.receipt, reason="explicit first 240s cap", key="budget-first")
            record = result["data"]
            self.assertTrue(record["initialized"])
            self.assertEqual(record["after"]["per_run_seconds"], 240)
            self.assertEqual(record["after"]["max_total_seconds"], 1200)
            self.assertEqual(record["after"]["runs_used"], 0)
            self.assertEqual(record["after"]["seconds_used"], 0)
            replay = ex03.configure_budget(self.receipt, reason="explicit first 240s cap", key="budget-first")
            self.assertTrue(replay["replayed"])
            self.assertEqual(record, replay["data"])
            with self.client.store._connection() as connection:
                budget = self.client.store._budget(connection, self.receipt["task_id"])
                budget.update(runs_used=3, seconds_used=27.5, reserved_seconds=120.0)
                self.client.store._save_budget(connection, budget)
            next_record = ex03.configure_budget(self.receipt, reason="confirm current cap", key="budget-next")["data"]
            self.assertFalse(next_record["initialized"])
            self.assertFalse(next_record["changed"])
            self.assertEqual(next_record["before"], next_record["after"])
            self.assertEqual(next_record["after"]["reserved_seconds"], 120.0)
            self.assertEqual(next_record["after"]["runs_used"], 3)
        self.assertEqual(self.client.store.get_engineering(self.receipt["task_id"])["jobs"], [])

    def test_accept_reads_authority_and_does_not_record_an_approval(self):
        self.registration()
        identity = self.receipt["task_id"]
        task = {"task_id": identity, "project_id": self.receipt["project_id"], "version": 5, "status": "completed",
                "completion_kind": "engineering_delivery", "engineering_result": "passed"}
        state = {"task_id": identity, "version": 9, "state": "completed", "engineering_result": "passed", "current_delivery_id": "delivery",
                 "deliveries": [{"delivery_id": "delivery", "delivery_bundle_hash": "b" * 64, "stale": False}],
                 "acceptances": [{"acceptance_id": "accepted", "delivery_id": "delivery", "delivery_bundle_hash": "b" * 64, "verdict": "pass", "stale": False}]}
        client = Mock()
        client.request.side_effect = [task, state]
        result = ex03.dispatch(client, "accept", self.receipt, self.save)
        self.assertEqual(result["schema"], "phoenix_ex03_acceptance_observation_v1")
        self.assertTrue(result["accepted"])
        self.assertFalse(result["new_approval_recorded"])
        self.assertTrue(all(len(call.args) == 1 for call in client.request.call_args_list))
        state["acceptances"][0]["stale"] = True
        client.request.side_effect = [task, state]
        with self.assertRaises(ValueError):
            ex03.dispatch(client, "accept", self.receipt, self.save)

    def test_budget_does_not_initialize_while_engineering_outcome_is_unknown(self):
        self.registration()
        identity = self.receipt["task_id"]
        with self.client.store._connection() as connection:
            connection.execute("INSERT INTO engineering_jobs VALUES(?,?,?,?)",
                               ("unknown", identity, "state_unknown", json.dumps({"status": "state_unknown", "active": False})))
        with patch.object(ex03, "checked_data_root", return_value=self.root):
            with self.assertRaises(ValueError):
                ex03.configure_budget(self.receipt, reason="must inspect unknown first", key="blocked-config")
        with self.client.store._connection() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM conversation_budgets WHERE task_id=?", (identity,)).fetchone())

    def test_budget_rejects_increased_cumulative_policy_and_requires_explicit_reason(self):
        self.registration()
        with self.client.store._connection() as connection:
            budget = self.client.store._budget(connection, self.receipt["task_id"], persist=True)
            budget["max_total_seconds"] = 2400
            self.client.store._save_budget(connection, budget)
        with patch.object(ex03, "checked_data_root", return_value=self.root):
            with self.assertRaises(ValueError):
                ex03.configure_budget(self.receipt, reason="do not silently adopt enlargement", key="wrong-policy")
        client = Mock()
        with self.assertRaises(ValueError):
            ex03.dispatch(client, "budget240", self.receipt, self.save, payload={"reason": "cap"})
        client.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
