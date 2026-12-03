import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError, content_hash
from collaboration.engineering_oracle import compute_expected, verify_backtest_output
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_workspace import (
    command_registry_hash,
    delivery_bundle_hash,
    digest,
    environment_hash,
    workspace_id_for,
)
from collaboration.worker_runtime import process_identity


class EngineeringStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = EngineeringStore(self.root)
        self.counter = 0
        project = self.store.create_project({"name": "P3 controlled fixture"}, **self.write())["data"]["project"]
        proposed = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "Fix the sample", "success_criteria": ["Retain evidence"]}},
            expected_version=project["version"],
            **self.write(),
        )
        self.project = self.store.decide_revision(
            "goal",
            proposed["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=proposed["data"]["project"]["version"],
            **self.write(),
        )["data"]["project"]
        self.task = self.store.create_task(
            self.project["project_id"], {"title": "Fix restricted strategy"}, **self.write()
        )["data"]["task"]
        proposed = self.store.create_plan_revision(
            self.task["task_id"],
            {
                "content": {
                    "objective": "Repair one function",
                    "allowed_paths": ["strategy.py"],
                    "forbidden_paths": ["data.json", "config.json", "run_checks.py"],
                    "acceptance_criteria": ["Behavior is correct", "Frozen backtest is reproducible"],
                    "steps": ["Propose", "Test", "Review"],
                }
            },
            expected_version=self.task["version"],
            **self.write(),
        )
        self.task = self.store.decide_revision(
            "plan",
            proposed["data"]["plan_revision"]["plan_revision_id"],
            "approve",
            expected_version=proposed["data"]["task"]["version"],
            **self.write(),
        )["data"]["task"]
        identity = workspace_id_for(self.task["task_id"])
        path = self.store.root / "engineering_workspaces" / identity
        path.mkdir(parents=True)
        for name, body in {
            "strategy.py": "def positions(prices):\n    return [0] * len(prices)\n",
            "data.json": '{"prices":[1,2,3]}',
            "config.json": '{"fee_per_turnover":0.001}',
            "test_strategy.py": "# Frozen fixture tests\n",
        }.items():
            (path / name).write_text(body, encoding="utf-8")
        self.workspace = {
            "workspace_id": identity,
            "task_id": self.task["task_id"],
            "root": str(path),
            "adapter_id": "recoverable_sample_v1",
            "allowed_paths": ["strategy.py"],
            "write_mode": "proposal_apply",
            "agent_workspace_enabled": False,
        }
        source_fixture = Path(__file__).resolve().parents[1] / "fixtures" / "engineering_sample"
        for name in ("data.json", "config.json"):
            (path / name).write_bytes((source_fixture / name).read_bytes())
        self.sessions = {}

    def write(self, key=None):
        self.counter += 1
        return {"actor": "local_owner", "idempotency_key": key or f"engineering-command-{self.counter}"}

    def snapshot(self):
        return self.store.get_engineering(self.task["task_id"])

    def command(self, action, payload=None, **kwargs):
        return self.store.command(
            self.task["task_id"],
            action,
            payload or {},
            expected_version=self.snapshot()["version"],
            **self.write(),
            **kwargs,
        )

    def claim(self):
        return self.store.claim_engineering_job("fixture_worker", process_identity())

    def delivery(self, previous=None):
        self.counter += 1
        root = Path(self.workspace["root"])
        manifest = {}
        for path in sorted(root.iterdir()):
            raw = path.read_bytes()
            manifest[path.name] = {
                "kind": "file",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw),
                "binary": False,
            }
        value = {
            "delivery_id": f"delivery-{self.counter}",
            "task_id": self.task["task_id"],
            "workspace_id": self.workspace["workspace_id"],
            "parent_delivery_id": previous,
            "baseline_commit": "1" * 40,
            "tree_hash": digest(manifest),
            "manifest_hash": digest(manifest),
            "manifest": manifest,
            "code_hash": manifest["strategy.py"]["sha256"],
            "data_hash": manifest["data.json"]["sha256"],
            "config_hash": manifest["config.json"]["sha256"],
            "environment_hash": environment_hash(),
            "command_registry_hash": command_registry_hash(),
            "patch_sha256": None,
            "approval_binding": self.snapshot()["current_approval_binding"],
        }
        value["delivery_bundle_hash"] = delivery_bundle_hash(value)
        return value

    def release(self, job):
        lease = self.store.acquire_lease(job["task_id"], job["job_id"], "fixture_worker")
        self.store.release_lease(lease, confirmed_stopped=True)

    def prepare(self):
        self.command("prepare_workspace")
        job = self.claim()
        self.release(job)
        delivery = self.delivery()
        result = self.store.finish_engineering_job(
            job["job_id"],
            {
                "status": "succeeded",
                "executed": True,
                "workspace": self.workspace,
                "delivery": delivery,
                "tree_stopped": True,
                "artifacts": [],
            },
        )
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        return delivery

    def artifact(self, job, kind, body):
        path = self.store.root / "engineering_evidence" / job["job_id"] / (kind + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        raw = path.read_bytes()
        return {
            "artifact_id": kind + "-" + job["job_id"],
            "kind": kind,
            "path": path.relative_to(self.root).as_posix(),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": len(raw),
        }

    def method_spec(self, delivery):
        return {
            "hypothesis": "Frozen sample hypothesis",
            "data_hash": delivery["data_hash"],
            "config_hash": delivery["config_hash"],
            "fee_rate": 0.001,
            "random_seed": 0,
            "train_validation_split": {"training": [0, 1], "validation": [1, 2], "holdout": [2, 3]},
            "parameters_locked": True,
        }

    def experiment(self, delivery):
        spec = self.method_spec(delivery)
        with patch("collaboration.engineering_workspace.EngineeringWorkspace.method_spec", return_value=spec):
            result = self.command(
                "register_experiment",
                {"method_id": "fixed_prices_costs_v1", "reason": "Freeze before running"},
                server_context={"method_spec": spec},
            )
        return result["data"]["experiment"]

    def validation(
        self, delivery, kind="tests", experiment=None, exit_code=0, objective_changes=None, forged_oracle=False
    ):
        action = "run_tests" if kind == "tests" else "run_backtest"
        payload = {"delivery_id": delivery["delivery_id"]}
        if experiment:
            payload["experiment_id"] = experiment["experiment_id"]
        self.command(action, payload)
        job = self.claim()
        self.release(job)
        stdout = self.artifact(job, "stdout", "Actual fixture output, not a model claim")
        stderr = self.artifact(job, "stderr", "")
        artifacts = [stdout, stderr]
        value = {
            "validation_id": "validation-" + job["job_id"],
            "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "kind": kind,
            "command_id": "unit_tests_v1" if kind == "tests" else "synthetic_backtest_v1",
            "argv_fingerprint": "c" * 64,
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "before_tree_hash": delivery["tree_hash"],
            "after_tree_hash": delivery["tree_hash"],
            "tree_stopped": True,
            "started_at": "2026-10-27T00:00:00+00:00",
            "output_complete": True,
            "finished_at": "2026-10-27T00:00:01+00:00",
            "summary": {"ok": True},
        }
        if experiment:
            value["experiment_id"] = experiment["experiment_id"]
            root = Path(self.workspace["root"])
            data = json.loads((root / "data.json").read_text(encoding="utf-8"))
            config = json.loads((root / "config.json").read_text(encoding="utf-8"))
            actual = compute_expected(
                data, config, data_hash=delivery["data_hash"], config_hash=delivery["config_hash"]
            )
            if objective_changes:
                actual["metrics"].update(objective_changes)
            objective = self.artifact(
                job,
                "result",
                json.dumps(actual),
            )
            value["result_artifact"] = objective
            artifacts.append(objective)
            receipt = verify_backtest_output(
                actual,
                data,
                config,
                data_hash=delivery["data_hash"],
                config_hash=delivery["config_hash"],
                objective_sha256=objective["sha256"],
            )
            if forged_oracle:
                receipt["matched"] = True
            oracle = self.artifact(job, "oracle", json.dumps(receipt))
            value["oracle_artifact"] = oracle
            artifacts.append(oracle)
        result = self.store.finish_engineering_job(
            job["job_id"],
            {
                "status": "succeeded",
                "executed": True,
                "tree_stopped": True,
                "validation": value,
                "artifacts": artifacts,
            },
        )
        if forged_oracle:
            self.assertEqual(result["status"], "blocked", result.get("reason"))
            return result
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        return result["validation"]

    @staticmethod
    def profile():
        value = {
            "profile_id": "fixture-profile",
            "runner": "api_chat",
            "model": "fixture-model",
            "provider": "fixture-provider",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "capabilities": {"read_only": "supported"},
        }
        value["fingerprint"] = content_hash(value)
        return value

    def child(self, role, raw):
        if role not in self.sessions:
            self.sessions[role] = self.store.create_agent_session(
                self.task["task_id"],
                role,
                self.profile(),
                expected_version=self.store.get_task(self.task["task_id"])["version"],
                **self.write(),
            )["data"]["session"]
        session = self.sessions[role]
        job = self.store.enqueue_message(
            self.task["task_id"],
            session["session_id"],
            "Inspect fixed fixture material",
            expected_version=self.store.get_task(self.task["task_id"])["version"],
            **self.write(),
        )["data"]["job"]
        self.store.claim_next("model_fixture")
        self.store.mark_dispatched(job["job_id"])
        self.store.finish_job(
            job["job_id"],
            {"status": "completed", "text": raw, "actual_model": "fixture-model", "provider": "fixture-provider"},
            0.1,
        )
        return {
            "conversation_job_id": job["job_id"],
            "conversation_session_id": session["session_id"],
            "profile_id": self.profile()["profile_id"],
            "profile_fingerprint": self.profile()["fingerprint"],
            "raw_report": raw,
            "role": role,
        }

    def review(self, delivery, validations, verdict="pass", findings=None, resolved=None):
        self.command(
            "request_review",
            {"delivery_id": delivery["delivery_id"], "profile_id": self.profile()["profile_id"]},
            server_context={"profile_snapshot": self.profile()},
        )
        job = self.claim()
        report = {
            "schema": "phoenix_engineering_review_v1",
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
            "verdict": verdict,
            "summary": "Fixture structured review",
            "findings": findings or [],
            "resolved_finding_ids": resolved or [],
            "evidence_refs": [item["validation_id"] for item in validations],
        }
        record = {
            **self.child("reviewer", json.dumps(report)),
            "review_id": "review-" + job["job_id"],
            "delivery_id": delivery["delivery_id"],
            "delivery_bundle_hash": delivery["delivery_bundle_hash"],
        }
        return self.store.finish_engineering_job(
            job["job_id"],
            {"status": "succeeded", "executed": True, "tree_stopped": True, "review": record, "artifacts": []},
        )

    def changed_delivery(self, delivery):
        proposal = self.command(
            "create_proposal",
            {"patch_text": "fixture proposal text", "base_delivery_id": delivery["delivery_id"], "source": "manual"},
        )["data"]["proposal"]
        self.command(
            "approve_proposal", {"proposal_id": proposal["proposal_id"], "reason": "Inspect exact fixture change"}
        )
        self.command("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        job = self.claim()
        lease = self.store.acquire_lease(job["task_id"], job["job_id"], "fixture_worker")
        (Path(self.workspace["root"]) / "strategy.py").write_text(
            "def positions(prices):\n    return [1] * len(prices)\n", encoding="utf-8"
        )
        updated = self.delivery(delivery["delivery_id"])
        self.store.release_lease(lease, confirmed_stopped=True)
        result = self.store.finish_engineering_job(
            job["job_id"],
            {"status": "succeeded", "executed": True, "tree_stopped": True, "delivery": updated, "artifacts": []},
        )
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        return updated

    def test_uninitialized_read_and_schema_are_separate_from_p1_p2(self):
        before = self.store.get_task(self.task["task_id"])
        self.assertEqual(self.snapshot()["version"], 0)
        self.assertEqual(self.snapshot()["allowed_actions"], ["prepare_workspace"])
        self.assertEqual(before, self.store.get_task(self.task["task_id"]))
        with self.store._connection() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 1)
        handoff = self.store.read_handoff_snapshot(self.task["task_id"])
        self.assertNotIn("engineering", handoff)
        self.assertNotIn("conversation", handoff)

    def test_approval_binding_ignores_p2_chat_but_blocks_new_goal(self):
        delivery = self.prepare()
        version = self.snapshot()["version"]
        self.child("planner", "A discussion does not change approval")
        self.assertEqual(self.snapshot()["version"], version)
        self.assertEqual(self.snapshot()["approval_binding"], delivery["approval_binding"])
        self.assertFalse(self.snapshot()["blocked_reasons"])
        project = self.store.get_project(self.project["project_id"])
        proposed = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "Changed goal", "success_criteria": ["New criterion"]}},
            expected_version=project["version"],
            **self.write(),
        )
        self.store.decide_revision(
            "goal",
            proposed["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=proposed["data"]["project"]["version"],
            **self.write(),
        )
        self.assertIn("gate_blocked", self.snapshot()["blocked_reasons"])
        with self.assertRaises(CollaborationError):
            self.command("run_tests", {"delivery_id": delivery["delivery_id"]})

    def test_command_cas_idempotency_and_no_automatic_next_stage(self):
        key = "lost-prepare-response"
        result = self.store.command(
            self.task["task_id"], "prepare_workspace", {}, expected_version=0, **self.write(key)
        )
        replay = self.store.command(
            self.task["task_id"], "prepare_workspace", {}, expected_version=0, **self.write(key)
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(result["data"], replay["data"])
        with self.assertRaises(CollaborationError):
            self.store.command(self.task["task_id"], "prepare_workspace", {}, expected_version=0, **self.write())
        self.assertEqual(len(self.snapshot()["jobs"]), 1)
        job = self.claim()
        self.release(job)
        self.store.finish_engineering_job(
            job["job_id"],
            {
                "status": "succeeded",
                "executed": True,
                "workspace": self.workspace,
                "delivery": self.delivery(),
                "tree_stopped": True,
                "artifacts": [],
            },
        )
        self.assertIsNone(self.claim())

    def test_exact_proposal_approval_is_required_and_patch_never_executes_in_command(self):
        delivery = self.prepare()
        before = (Path(self.workspace["root"]) / "strategy.py").read_bytes()
        proposal = self.command(
            "create_proposal",
            {"patch_text": "a proposed diff", "base_delivery_id": delivery["delivery_id"], "source": "manual"},
        )["data"]["proposal"]
        self.assertEqual(before, (Path(self.workspace["root"]) / "strategy.py").read_bytes())
        with self.assertRaises(CollaborationError):
            self.command("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        self.command("approve_proposal", {"proposal_id": proposal["proposal_id"], "reason": "Reviewed exact text"})
        self.assertEqual(self.snapshot()["proposals"][-1]["status"], "approved")
        self.command("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        self.assertEqual(self.claim()["payload"]["proposal"]["proposal_hash"], proposal["proposal_hash"])

    def test_lease_fencing_and_unknown_recovery_never_replays(self):
        self.command("prepare_workspace")
        job = self.claim()
        lease = self.store.acquire_lease(job["task_id"], job["job_id"], "owner")
        with self.assertRaises(CollaborationError):
            self.store.acquire_lease(job["task_id"], job["job_id"], "other")
        self.assertEqual(self.store.recover_engineering_jobs()[0]["status"], "state_unknown")
        with self.assertRaises(CollaborationError):
            self.store.assert_lease(lease)
        self.assertIsNone(self.claim())
        with self.assertRaises(CollaborationError):
            self.store.resolve_unknown_job(
                job["job_id"],
                {"verified_stopped": False, "checked_processes": []},
                "Cannot assert",
                expected_version=self.snapshot()["version"],
                **self.write(),
            )
        resolution_version = self.snapshot()["version"]
        self.store.resolve_unknown_job(
            job["job_id"],
            {"verified_stopped": True, "checked_processes": []},
            "Explicitly abandon after inspecting",
            expected_version=resolution_version,
            **self.write("resolve-once"),
        )
        self.assertEqual(self.snapshot()["jobs"][0]["status"], "state_unknown")
        self.assertTrue(self.snapshot()["jobs"][0]["resolved_at"])
        replay = self.store.resolve_unknown_job(
            job["job_id"],
            {"verified_stopped": True, "checked_processes": [], "checked_at": "new-server-check"},
            "Explicitly abandon after inspecting",
            expected_version=resolution_version,
            **self.write("resolve-once"),
        )
        self.assertTrue(replay["replayed"])
        self.assertTrue(
            self.store.replay_resolve_unknown(
                job["job_id"],
                "Explicitly abandon after inspecting",
                expected_version=resolution_version,
                **self.write("resolve-once"),
            )["replayed"]
        )

    def test_live_recorded_process_blocks_release_and_takeover(self):
        self.command("prepare_workspace")
        job = self.claim()
        lease = self.store.acquire_lease(job["task_id"], job["job_id"], "owner")
        identity = process_identity(os.getpid())
        self.store.bind_lease_process(lease, identity)
        recorded = self.store.assert_lease(lease)
        self.assertEqual(recorded["processes"][0]["start_token"], identity["start_token"])
        self.assertEqual(self.store.release_lease(lease, confirmed_stopped=True)["state"], "unknown")
        self.store.recover_engineering_jobs()
        with self.assertRaises(CollaborationError) as error:
            self.store.resolve_unknown_job(
                job["job_id"],
                {"verified_stopped": True, "checked_processes": [identity]},
                "A boolean cannot override a live process",
                expected_version=self.snapshot()["version"],
                **self.write(),
            )
        self.assertEqual(error.exception.code, "process_still_alive")

    def test_failed_test_is_not_promoted_by_summary_ok_or_exit_zero_text(self):
        delivery = self.prepare()
        validation = self.validation(delivery, exit_code=1)
        self.assertEqual(validation["status"], "failed")
        review = self.review(delivery, [validation], verdict="pass")
        self.assertEqual(review["status"], "blocked")
        self.assertEqual(self.snapshot()["engineering_result"], "unverified")

    def test_missing_or_modified_evidence_invalidates_dependent_conclusion(self):
        delivery = self.prepare()
        validation = self.validation(delivery)
        (self.root / validation["stdout"]["path"]).write_text("Changed log", encoding="utf-8")
        view = self.snapshot()["validations"][0]
        self.assertTrue(view["stale"])
        self.assertIn("evidence_missing_or_changed", view["stale_reasons"])
        self.assertEqual(self.snapshot()["engineering_result"], "unverified")

    def test_complete_acceptance_maps_every_criterion_and_can_record_negative_research(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        tests = self.validation(delivery)
        backtest = self.validation(delivery, "backtest", experiment)
        review = self.review(delivery, [tests, backtest])
        self.assertEqual(review["status"], "succeeded", review.get("reason"))
        self.command(
            "request_acceptance",
            {"delivery_id": delivery["delivery_id"], "profile_id": self.profile()["profile_id"]},
            server_context={"profile_snapshot": self.profile()},
        )
        job = self.claim()
        refs = [tests["validation_id"], backtest["validation_id"], review["review"]["review_id"]]
        raw = json.dumps(
            {
                "schema": "phoenix_engineering_acceptance_v1",
                "delivery_bundle_hash": delivery["delivery_bundle_hash"],
                "verdict": "pass",
                "summary": "Every fixed criterion checked",
                "review_id": review["review"]["review_id"],
                "criteria": [
                    {
                        "criterion_index": index,
                        "status": "met",
                        "evidence_refs": refs,
                        "reason": "Matching fixed fixture evidence",
                    }
                    for index in range(2)
                ],
            }
        )
        acceptance = {
            **self.child("acceptor", raw),
            "acceptance_id": "acceptance-fixture",
            "delivery_id": delivery["delivery_id"],
        }
        result = self.store.finish_engineering_job(
            job["job_id"],
            {"status": "succeeded", "executed": True, "tree_stopped": True, "acceptance": acceptance, "artifacts": []},
        )
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        self.assertEqual(self.snapshot()["engineering_result"], "passed")
        self.assertEqual(self.snapshot()["research_result"], "negative")
        task = self.store.get_task(self.task["task_id"])
        self.assertEqual(task["completion_kind"], "engineering_delivery")
        self.assertEqual(task["engineering_result"], "passed")
        self.assertFalse(task["release_authorized"])
        (self.root / tests["stdout"]["path"]).write_text("Evidence changed after acceptance", encoding="utf-8")
        self.assertEqual(self.snapshot()["engineering_result"], "unverified")
        projection = self.store.get_task(self.task["task_id"])
        self.assertEqual(projection["engineering_result"], "unverified")
        self.assertIn("engineering_evidence_stale", projection["blocked_reasons"])
        self.assertTrue(self.snapshot()["acceptances"][0]["stale"])

    def test_public_payload_cannot_import_qualified_flags_or_method_spec(self):
        self.prepare()
        for action, payload in (
            ("run_tests", {"qualified": True}),
            ("register_experiment", {"method_id": "fixed_prices_costs_v1", "method_spec": {}}),
        ):
            with self.subTest(action=action), self.assertRaises(CollaborationError):
                self.command(action, payload)

    def test_a_later_failed_stage_cannot_reuse_an_earlier_pass(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        first = self.validation(delivery)
        backtest = self.validation(delivery, "backtest", experiment)
        self.assertEqual(self.review(delivery, [first, backtest])["status"], "succeeded")
        self.validation(delivery, exit_code=1)
        snapshot = self.snapshot()
        self.assertTrue(snapshot["validations"][0]["stale"])
        self.assertIn("newer_stage_attempt", snapshot["validations"][0]["stale_reasons"])
        self.assertTrue(snapshot["reviews"][0]["stale"])
        with self.assertRaises(CollaborationError):
            self.command(
                "request_acceptance",
                {"delivery_id": delivery["delivery_id"], "profile_id": self.profile()["profile_id"]},
                server_context={"profile_snapshot": self.profile()},
            )

    def test_new_delivery_invalidates_c1_evidence_and_fixed_is_only_a_claim_until_rechecked(self):
        delivery = self.prepare()
        failed = self.validation(delivery, exit_code=1)
        finding = {
            "finding_id": "fixture-finding-one",
            "severity": "major",
            "title": "Incorrect behavior",
            "path": "strategy.py",
            "description": "The fixed behavioral checks fail",
            "expected_change": "Repair the function",
            "evidence_refs": [failed["validation_id"]],
        }
        review = self.review(delivery, [failed], verdict="rework", findings=[finding])
        self.assertEqual(review["status"], "succeeded")
        self.command(
            "request_rework",
            {
                "review_id": review["review"]["review_id"],
                "reason": "Repair only the implementation",
                "finding_responses": [
                    {
                        "finding_id": finding["finding_id"],
                        "status": "fixed",
                        "explanation": "A proposed repair requires retesting",
                    }
                ],
            },
        )
        self.assertEqual(self.snapshot()["findings"][0]["status"], "fixed_reported")
        updated = self.changed_delivery(delivery)
        self.assertTrue(all(item["stale"] for item in self.snapshot()["validations"]))
        self.assertTrue(self.snapshot()["reviews"][0]["stale"])
        experiment = self.experiment(updated)
        tests = self.validation(updated)
        backtest = self.validation(updated, "backtest", experiment)
        resolved = self.review(updated, [tests, backtest], resolved=[finding["finding_id"]])
        self.assertEqual(resolved["status"], "succeeded", resolved.get("reason"))
        self.assertEqual(self.snapshot()["findings"][0]["status"], "resolved")

    def test_report_booleans_without_completed_role_source_cannot_approve(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        tests = self.validation(delivery)
        backtest = self.validation(delivery, "backtest", experiment)
        self.command(
            "request_review",
            {"delivery_id": delivery["delivery_id"], "profile_id": self.profile()["profile_id"]},
            server_context={"profile_snapshot": self.profile()},
        )
        job = self.claim()
        raw = json.dumps(
            {
                "schema": "phoenix_engineering_review_v1",
                "delivery_bundle_hash": delivery["delivery_bundle_hash"],
                "verdict": "pass",
                "summary": "A self-declared pass",
                "evidence_refs": [tests["validation_id"], backtest["validation_id"]],
                "findings": [],
                "resolved_finding_ids": [],
            }
        )
        result = self.store.finish_engineering_job(
            job["job_id"],
            {
                "status": "succeeded",
                "executed": True,
                "tree_stopped": True,
                "review": {
                    "review_id": "fake-review",
                    "delivery_id": delivery["delivery_id"],
                    "raw_report": raw,
                    "qualified": True,
                    "report_valid": True,
                    "evidence_valid": True,
                },
                "artifacts": [],
            },
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.snapshot()["reviews"], [])
        self.assertEqual(self.snapshot()["engineering_result"], "unverified")

    def test_server_profile_changes_do_not_change_a_committed_client_command_identity(self):
        self.prepare()
        version, key = self.snapshot()["version"], "committed-model-command"
        payload = {"profile_id": self.profile()["profile_id"], "instruction": "Propose a bounded repair"}
        first = self.store.command(
            self.task["task_id"],
            "request_model_proposal",
            payload,
            expected_version=version,
            server_context={"profile_snapshot": self.profile()},
            **self.write(key),
        )
        replay = self.store.command(
            self.task["task_id"],
            "request_model_proposal",
            payload,
            expected_version=version,
            server_context={"profile_snapshot": {"enabled": False}},
            **self.write(key),
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(first["data"], replay["data"])
        self.assertTrue(
            self.store.replay_engineering_command(
                self.task["task_id"], "request_model_proposal", payload, expected_version=version, **self.write(key)
            )["replayed"]
        )

    def test_handoff_reads_engineering_and_conversation_from_one_snapshot(self):
        self.prepare()
        self.child("planner", "A discussion for the same task")
        snapshot = self.store.read_handoff_snapshot(self.task["task_id"])
        self.assertEqual(snapshot["engineering"]["task_version"], snapshot["task"]["version"])
        self.assertEqual(snapshot["conversation"]["task_version"], snapshot["task"]["version"])
        self.assertTrue(all(item["seq"] <= snapshot["event_seq"] for item in snapshot["events"]))

    def test_rollback_claim_keeps_the_explicit_target_separate_from_current_delivery(self):
        original = self.prepare()
        updated = self.changed_delivery(original)
        self.command("rollback", {"delivery_id": original["delivery_id"], "reason": "Choose this exact backup target"})
        job = self.claim()
        self.assertEqual(job["current_delivery"]["delivery_id"], updated["delivery_id"])
        self.assertEqual(job["payload"]["delivery"]["delivery_id"], original["delivery_id"])
        self.assertNotEqual(job["current_delivery"]["delivery_id"], job["payload"]["delivery"]["delivery_id"])

    def test_exit_zero_with_wrong_backtest_metrics_is_a_verified_engineering_failure(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        validation = self.validation(delivery, "backtest", experiment, objective_changes={"total_return": 99.0})
        self.assertEqual(validation["exit_code"], 0)
        self.assertEqual(validation["status"], "failed")
        self.assertEqual(validation["verification_status"], "verified")
        self.assertEqual(validation["oracle_status"], "failed")
        self.assertEqual(validation["research_result"], "invalid_implementation")
        self.assertEqual(self.snapshot()["research_result"], "unknown")

    def test_an_oracle_matched_flag_cannot_replace_a_recomputed_artifact_receipt(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        result = self.validation(
            delivery, "backtest", experiment, objective_changes={"total_return": 99.0}, forged_oracle=True
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "oracle_required")
        self.assertEqual(self.snapshot()["validations"], [])

    def test_pre_oracle_passed_record_is_stale_without_changing_its_historical_claim(self):
        delivery = self.prepare()
        experiment = self.experiment(delivery)
        validation = self.validation(delivery, "backtest", experiment)
        legacy = dict(validation)
        legacy["validation_id"] = "legacy-backtest-without-oracle"
        legacy.pop("oracle_artifact")
        legacy.pop("oracle_receipt")
        legacy["artifacts"] = [item for item in legacy["artifacts"] if item["kind"] != "oracle"]
        with self.store._connection() as connection:
            self.store._insert(connection, "validations", legacy)
        view = next(item for item in self.snapshot()["validations"] if item["validation_id"] == legacy["validation_id"])
        self.assertEqual(view["status"], "passed")
        self.assertTrue(view["stale"])
        self.assertIn("oracle_required", view["stale_reasons"])

    def test_environment_or_command_registration_change_invalidates_current_evidence(self):
        delivery = self.prepare()
        self.validation(delivery)
        with patch("collaboration.engineering_workspace.environment_hash", return_value="e" * 64):
            changed = self.snapshot()
            self.assertIn("environment_changed", changed["blocked_reasons"])
            self.assertTrue(changed["validations"][0]["stale"])
        with patch("collaboration.engineering_workspace.command_registry_hash", return_value="f" * 64):
            changed = self.snapshot()
            self.assertIn("command_registry_changed", changed["blocked_reasons"])
            self.assertTrue(changed["validations"][0]["stale"])


if __name__ == "__main__":
    unittest.main()
