"""Pilot domain fault cases; native AppContainer proof is tested separately."""

import hashlib
import importlib.util
import json
import shutil
import unittest
from pathlib import Path

from collaboration.domain import CollaborationError
from collaboration.engineering_workspace import delivery_bundle_hash, digest
from collaboration.pilot_registry import (
    PILOT_ADAPTER_ID,
    PILOT_ALLOWED_PATHS,
    PILOT_CHECK_COUNT,
    PILOT_COMMAND_ID,
    PILOT_ORACLE_NAMES,
    PILOT_ORIGINAL_TEST_NAMES,
    PILOT_RESULT_SCHEMA,
    PILOT_RUNTIME_FILES,
    pilot_command_registry_hash,
    pilot_environment_hash,
    pilot_fixture_root,
)
from web.api.engineering_models import EngineeringCommandRequest

_spec = importlib.util.spec_from_file_location("p5_store_protocol_helpers", Path(__file__).with_name("test_engineering_store.py"))
_fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixtures)


class PilotStoreTests(unittest.TestCase):
    write = _fixtures.EngineeringStoreTests.write
    snapshot = _fixtures.EngineeringStoreTests.snapshot
    command = _fixtures.EngineeringStoreTests.command
    claim = _fixtures.EngineeringStoreTests.claim
    release = _fixtures.EngineeringStoreTests.release
    artifact = _fixtures.EngineeringStoreTests.artifact
    profile = staticmethod(_fixtures.EngineeringStoreTests.profile)
    child = _fixtures.EngineeringStoreTests.child
    review = _fixtures.EngineeringStoreTests.review

    def setUp(self):
        _fixtures.EngineeringStoreTests.setUp(self)
        proposed = self.store.create_plan_revision(self.task["task_id"], {"content": {
            "objective": "Check engineering manifest paths in the captured pilot copy",
            "allowed_paths": list(PILOT_ALLOWED_PATHS),
            "forbidden_paths": ["run_pilot_checks.py", "config.json", "data.json"],
            "acceptance_criteria": ["All fixed engineering checks pass", "Inputs and original project remain protected"],
            "steps": ["Approve exact patch", "Run fixed checks", "Independent review", "Accept"],
        }}, expected_version=self.task["version"], **self.write())
        self.task = self.store.decide_revision("plan", proposed["data"]["plan_revision"]["plan_revision_id"], "approve", expected_version=proposed["data"]["task"]["version"], **self.write())["data"]["task"]
        root = Path(self.workspace["root"])
        # These four files were created solely by the inherited fixture setup.
        for name in ("strategy.py", "data.json", "config.json", "test_strategy.py"):
            (root / name).unlink()
        for relative in PILOT_RUNTIME_FILES:
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pilot_fixture_root() / relative, target)
        self.workspace.update(adapter_id=PILOT_ADAPTER_ID, allowed_paths=list(PILOT_ALLOWED_PATHS))

    def delivery(self, previous=None):
        self.counter += 1
        root = Path(self.workspace["root"])
        manifest = {}
        for path in sorted(root.rglob("*")):
            if path.is_file():
                raw = path.read_bytes()
                manifest[path.relative_to(root).as_posix()] = {"kind": "file", "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw), "binary": False}
        value = {"delivery_id": f"pilot-delivery-{self.counter}", "task_id": self.task["task_id"], "workspace_id": self.workspace["workspace_id"],
                 "adapter_id": PILOT_ADAPTER_ID, "parent_delivery_id": previous, "baseline_commit": "1" * 40,
                 "tree_hash": digest(manifest), "manifest_hash": digest(manifest), "manifest": manifest,
                 "code_hash": manifest[PILOT_ALLOWED_PATHS[0]]["sha256"], "data_hash": manifest["data.json"]["sha256"], "config_hash": manifest["config.json"]["sha256"],
                 "environment_hash": pilot_environment_hash(), "command_registry_hash": pilot_command_registry_hash(),
                 "patch_sha256": None, "approval_binding": self.snapshot()["current_approval_binding"]}
        value["delivery_bundle_hash"] = delivery_bundle_hash(value)
        return value

    def prepare(self):
        self.command("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID})
        job = self.claim()
        self.release(job)
        delivery = self.delivery()
        result = self.store.finish_engineering_job(job["job_id"], {"status": "succeeded", "executed": True, "workspace": self.workspace, "delivery": delivery, "tree_stopped": True, "artifacts": []})
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        return delivery

    def validation(self, delivery, *, passed=True, mutate=None, unbound=False):
        self.command("run_tests", {"delivery_id": delivery["delivery_id"]})
        job = self.claim()
        lease = self.store.acquire_lease(job["task_id"], job["job_id"], "fixture_worker")
        # Explicit protocol fixture, not evidence that a real AppContainer ran.
        identity = {"pid": 2147480000, "start_token": "1"}
        if not unbound:
            self.store.bind_lease_process(lease, identity)
        self.store.release_lease(lease, confirmed_stopped=True)
        checks = [{"name": name, "passed": True} for name in PILOT_ORACLE_NAMES]
        if not passed:
            checks[0]["passed"] = False
        objective = {"schema": PILOT_RESULT_SCHEMA, "command_id": PILOT_COMMAND_ID, "code_hash": delivery["code_hash"],
                     "original_tests": [{"name": name, "passed": True} for name in PILOT_ORIGINAL_TEST_NAMES],
                     "oracle_checks": checks, "checks": PILOT_CHECK_COUNT, "failed": 0 if passed else 1, "success": passed}
        from collaboration.pilot_isolation import expected_resource_limits, trusted_runtime_fingerprint

        receipt = {"schema": "phoenix_pilot_isolation_v1", "policy": "windows_appcontainer_zero_capabilities_v1", "appcontainer_sid": "S-1-15-2-1-2-3-4",
                   "capability_count": 0, "capabilities": [], "network_capabilities": [], "runtime_fingerprint": trusted_runtime_fingerprint(),
                   "workspace_access": "read_execute", "output_access": "modify", "profile_created": True,
                   "profile_cleanup_confirmed": True, "profile_name_hash": "e" * 64,
                   "acl_scope": "managed_workspace_and_new_output_only", "assignment_before_resume": True,
                   "binding_before_resume": True, "native_token_verified": True, "code_resumed": True,
                   "resource_limits": expected_resource_limits(), "pid": identity["pid"], "process_created_at": identity["start_token"]}
        if mutate:
            mutate(objective, receipt)
        stdout = self.artifact(job, "stdout", json.dumps(objective))
        stderr = self.artifact(job, "stderr", "Explicit protocol fixture stderr")
        actual = self.artifact(job, "result", json.dumps(objective))
        isolation = self.artifact(job, "execution_isolation", json.dumps(receipt))
        artifacts = [stdout, stderr, actual, isolation]
        value = {"validation_id": "pilot-validation-" + job["job_id"], "delivery_id": delivery["delivery_id"], "delivery_bundle_hash": delivery["delivery_bundle_hash"],
                 "kind": "tests", "command_id": PILOT_COMMAND_ID, "argv_fingerprint": "c" * 64, "exit_code": 0 if passed else 1,
                 "stdout": stdout, "stderr": stderr, "result_artifact": actual, "isolation_artifact": isolation, "isolation_receipt": receipt,
                 "before_tree_hash": delivery["tree_hash"], "after_tree_hash": delivery["tree_hash"], "tree_stopped": True, "output_complete": True,
                 "process_info": identity, "started_at": "2026-10-27T00:00:00+00:00", "finished_at": "2026-10-27T00:00:01+00:00",
                 **{key: delivery[key] for key in ("data_hash", "config_hash", "environment_hash", "command_registry_hash")}}
        return self.store.finish_engineering_job(job["job_id"], {"status": "succeeded" if passed else "failed", "executed": True, "tree_stopped": True, "validation": value, "artifacts": artifacts})

    def test_pilot_adapter_is_strict_and_must_match_the_approved_plan(self):
        request = EngineeringCommandRequest.model_validate({"expected_version": 0, "action": "prepare_workspace", "payload": {"adapter_id": PILOT_ADAPTER_ID}})
        self.assertEqual(request.payload["adapter_id"], PILOT_ADAPTER_ID)
        with self.assertRaises(ValueError):
            EngineeringCommandRequest.model_validate({"expected_version": 0, "action": "prepare_workspace", "payload": {"adapter_id": PILOT_ADAPTER_ID, "command": "arbitrary.exe"}})
        with self.assertRaises(CollaborationError) as error:
            self.command("prepare_workspace", {"adapter_id": "recoverable_sample_v1"})
        self.assertEqual(error.exception.code, "invalid_adapter")
        self.assertEqual(self.snapshot()["jobs"], [])

    def test_unapproved_task_cannot_prepare_a_real_project_copy(self):
        task = self.store.create_task(self.project["project_id"], {"title": "No approved plan"}, **self.write())["data"]["task"]
        with self.assertRaises(CollaborationError):
            self.store.command(task["task_id"], "prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, expected_version=0, **self.write())
        self.assertEqual(self.store.get_engineering(task["task_id"])["jobs"], [])

    def test_engineering_pilot_has_no_fake_research_or_backtest_pass(self):
        delivery = self.prepare()
        state = self.snapshot()
        self.assertFalse(state["backtest_applicable"])
        self.assertEqual(state["research_result"], "not_applicable")
        self.assertNotIn("register_experiment", state["allowed_actions"])
        for action, payload in (("register_experiment", {"method_id": "fixed_prices_costs_v1", "reason": "Not applicable"}), ("run_backtest", {"delivery_id": delivery["delivery_id"], "experiment_id": "no-experiment"})):
            with self.subTest(action=action), self.assertRaises(CollaborationError) as error:
                self.command(action, payload)
            self.assertEqual(error.exception.code, "backtest_not_applicable")

    def test_success_flag_cannot_replace_the_complete_fixed_check_set(self):
        delivery = self.prepare()
        result = self.validation(delivery, mutate=lambda objective, receipt: objective["oracle_checks"].pop())
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "pilot_result_invalid")
        self.assertEqual(self.snapshot()["validations"], [])

    def test_isolation_claim_without_persisted_process_binding_is_rejected(self):
        result = self.validation(self.prepare(), unbound=True)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "pilot_isolation_unverified")

    def test_network_capability_or_unverified_native_token_is_rejected(self):
        result = self.validation(self.prepare(), mutate=lambda objective, receipt: receipt.update(native_token_verified=False))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "pilot_isolation_unverified")

    def test_native_profile_cleanup_must_be_confirmed_not_missing_or_false(self):
        delivery = self.prepare()
        for missing in (False, True):
            def mutate(objective, receipt, missing=missing):
                if missing:
                    receipt.pop("profile_cleanup_confirmed")
                else:
                    receipt["profile_cleanup_confirmed"] = False
            with self.subTest(missing=missing):
                result = self.validation(delivery, mutate=mutate)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], "pilot_isolation_unverified")

    def test_self_certified_runtime_fingerprint_cannot_satisfy_current_delivery(self):
        result = self.validation(self.prepare(), mutate=lambda objective, receipt: receipt.update(runtime_fingerprint="f" * 64))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "pilot_isolation_unverified")
        self.assertEqual(self.snapshot()["validations"], [])

    def test_missing_or_unverified_native_resource_limits_cannot_pass(self):
        delivery = self.prepare()
        for field in ("missing", "process_memory_bytes", "active_process_limit", "native_verified", "number_as_bool", "float_as_int"):
            def mutate(objective, receipt, field=field):
                if field == "missing":
                    receipt.pop("resource_limits")
                elif field == "number_as_bool":
                    receipt["resource_limits"]["native_verified"] = 1
                elif field == "float_as_int":
                    receipt["resource_limits"]["active_process_limit"] = 4.0
                else:
                    receipt["resource_limits"][field] = False if field == "native_verified" else 999999999
            with self.subTest(field=field):
                result = self.validation(delivery, mutate=mutate)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], "pilot_isolation_unverified")

    def test_actual_failed_check_is_retained_as_failure_and_cannot_be_accepted(self):
        result = self.validation(self.prepare(), passed=False)
        self.assertEqual(result["status"], "failed", result.get("reason"))
        self.assertEqual(result["validation"]["status"], "failed")
        state = self.snapshot()
        self.assertEqual(state["engineering_result"], "unverified")
        self.assertNotIn("request_acceptance", state["allowed_actions"])

    def test_qualified_tests_allow_independent_review_without_backtest_and_evidence_tamper_stales_it(self):
        delivery = self.prepare()
        result = self.validation(delivery)
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        validation = result["validation"]
        review = self.review(delivery, [validation])
        self.assertEqual(review["status"], "succeeded", review.get("reason"))
        self.assertIn("request_acceptance", self.snapshot()["allowed_actions"])
        (self.root / validation["isolation_artifact"]["path"]).write_text("Changed after review", encoding="utf-8")
        state = self.snapshot()
        self.assertTrue(state["validations"][0]["stale"])
        self.assertTrue(state["reviews"][0]["stale"])
        self.assertNotIn("request_acceptance", state["allowed_actions"])

    def test_final_acceptance_remains_non_research_and_has_no_release_authority(self):
        delivery = self.prepare()
        validation = self.validation(delivery)["validation"]
        review = self.review(delivery, [validation])["review"]
        self.command("request_acceptance", {"delivery_id": delivery["delivery_id"], "profile_id": self.profile()["profile_id"]}, server_context={"profile_snapshot": self.profile()})
        job = self.claim()
        refs = [validation["validation_id"], review["review_id"]]
        raw = json.dumps({"schema": "phoenix_engineering_acceptance_v1", "delivery_bundle_hash": delivery["delivery_bundle_hash"], "verdict": "pass", "summary": "Explicit protocol acceptance fixture", "review_id": review["review_id"],
                          "criteria": [{"criterion_index": index, "status": "met", "evidence_refs": refs, "reason": "Fixture maps current matching evidence"} for index in range(2)]})
        acceptance = {**self.child("acceptor", raw), "acceptance_id": "pilot-acceptance-fixture", "delivery_id": delivery["delivery_id"]}
        result = self.store.finish_engineering_job(job["job_id"], {"status": "succeeded", "executed": True, "tree_stopped": True, "acceptance": acceptance, "artifacts": []})
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        task = self.store.get_task(self.task["task_id"])
        self.assertEqual(task["engineering_result"], "passed")
        self.assertEqual(task["research_result"], "not_applicable")
        self.assertFalse(task["release_authorized"])


if __name__ == "__main__":
    unittest.main()
