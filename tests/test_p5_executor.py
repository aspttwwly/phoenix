"""Actual captured-source copies and manually requested P5 A preparation drills.

No provider is called, original research files are never written, and these
engineering fault drills do not represent the user's A6 research instance.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError
from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_service import EngineeringService
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_worker import EngineeringWorker
from collaboration.engineering_workspace import EngineeringError
from collaboration.pilot_registry import (
    PILOT_ADAPTER_ID,
    PILOT_ALLOWED_PATHS,
    PILOT_CHECK_COUNT,
    PILOT_COMMAND_ID,
    PILOT_ORACLE_NAMES,
    PILOT_ORIGINAL_TEST_NAMES,
    PILOT_SOURCE_HASHES,
    fixture_manifest,
    pilot_fixture_root,
    verify_original_source,
)
from collaboration.recovery_backup import (
    _database,
    _inventory,
    create_backup,
    database_fingerprint,
    restore_backup,
    verify_restored,
)
from collaboration.recovery_guard import activate_restored_workspace, map_recovery_path
from collaboration.workspace_factory import workspace_manager

ROOT = Path(__file__).resolve().parents[1]
PROOF = Path(os.environ.get("PHOENIX_P5_PROOF_ROOT", ROOT / ".model_committee_backups/p5_verification")).resolve()
if not PROOF.is_relative_to(ROOT / ".model_committee_backups"):
    raise ValueError("P5 verification evidence must remain inside the managed backup folder.")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class PilotExecutorTests(unittest.TestCase):
    def setUp(self):
        PROOF.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="p5x_", dir=ROOT / ".model_committee_backups")
        self.addCleanup(self.cleanup_drill, temporary)
        self.base = Path(temporary.name)
        self.source = self.base / "source"
        self.store = EngineeringStore(self.source)
        self.sequence = 0
        self.original_before = verify_original_source()
        self.addCleanup(self.assert_original_unchanged)
        self.provider_guard = patch("collaboration.engineering_model_jobs.EngineeringModelJobs.execute",
                                    side_effect=AssertionError("P5 preparation tests cannot call providers."))
        self.provider_guard.start()
        self.addCleanup(self.provider_guard.stop)
        self.project = self.store.create_project({"name": "P5 A engineering fault drill; not A6 research"},
                                                  **self.write())["data"]["project"]
        goal = self.store.create_goal_revision(self.project["project_id"], {"content": {
            "objective": "Validate one explicitly controlled real engineering copy.",
            "success_criteria": ["Frozen checks are truthful and authority stays isolated."],
        }}, expected_version=self.project["version"], **self.write())
        self.store.decide_revision("goal", goal["data"]["goal_revision"]["goal_revision_id"], "approve",
                                   expected_version=goal["data"]["project"]["version"], **self.write())
        self.task = self.store.create_task(self.project["project_id"], {
            "title": "P5 A controlled manifest-path engineering preparation",
        }, **self.write())["data"]["task"]
        plan = self.store.create_plan_revision(self.task["task_id"], {"content": {
            "objective": "Modify only relative_hashes in the captured engineering module.",
            "allowed_paths": list(PILOT_ALLOWED_PATHS),
            "forbidden_paths": [name for name in fixture_manifest(ROOT) if name not in PILOT_ALLOWED_PATHS],
            "acceptance_criteria": ["All thirty fixed engineering checks pass.", "Original source remains unchanged."],
            "steps": ["Explicit prepare", "Explicit proposal approval", "Explicit apply", "Explicit tests", "Explicit recovery"],
        }}, expected_version=self.task["version"], **self.write())
        self.task = self.store.decide_revision("plan", plan["data"]["plan_revision"]["plan_revision_id"], "approve",
                                              expected_version=plan["data"]["task"]["version"], **self.write())["data"]["task"]

    @staticmethod
    def cleanup_drill(temporary):
        target = Path(temporary.name).resolve()
        parent = (ROOT / ".model_committee_backups").resolve()
        if target.parent != parent or not target.name.startswith("p5x_"):
            raise AssertionError("Refuse cleanup outside the exact generated drill directory.")
        if os.name == "nt":
            # Only this verified disposable drill may be recursively removed.
            temporary.name = "\\\\?\\" + str(target)
        temporary.cleanup()

    def assert_original_unchanged(self):
        self.assertEqual(verify_original_source(), self.original_before)

    def write(self):
        self.sequence += 1
        return {"actor": "p5_preparation_test_operator", "idempotency_key": f"p5-explicit-{self.sequence}"}

    def state(self, store=None):
        return (store or self.store).get_engineering(self.task["task_id"])

    def command(self, action, payload=None, store=None, arguments=None):
        store = store or self.store
        return EngineeringService(store, ROOT).command(self.task["task_id"], action, payload or {},
            expected_version=self.state(store)["version"], **(arguments or self.write()))

    def run_job(self, action, payload=None, *, store=None, expected="succeeded"):
        store = store or self.store
        if action == "run_tests":
            payload = {"delivery_id": self.state(store)["current_delivery_id"], **(payload or {})}
        committed = self.command(action, payload, store=store)
        job = committed["data"]["job"]
        self.assertTrue(EngineeringWorker(store, ROOT).run_once())
        finished = store.get_engineering_job(job["job_id"])
        if finished["status"] != expected:
            workspace = self.state(store).get("workspace")
            if workspace:
                directory = store.project_root / "collaboration_data/engineering_evidence" / workspace["workspace_id"] / "jobs" / job["job_id"]
                envelope = directory / "result-envelope.json"
                evidence = json.loads(envelope.read_text(encoding="utf-8")) if envelope.is_file() else {}
                trace = {name: (directory / name).read_text(encoding="utf-8") for name in ("stdout.txt", "stderr.txt") if (directory / name).is_file()}
                self.proof("p5-executor-last-failure.json", {"success": False, "expected_status": expected,
                    "actual_status": finished["status"], "reason": finished.get("reason"), "execution": evidence,
                    "trace": trace})
        self.assertEqual(finished["status"], expected, finished.get("reason"))
        self.assertFalse(EngineeringWorker(store, ROOT).run_once(), "A stage must not queue its successor.")
        return finished

    def prepare(self):
        self.run_job("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID})
        return self.state()

    def proposal(self, store=None):
        store = store or self.store
        before = self.state(store)
        patch_text = (pilot_fixture_root(ROOT) / "reference.patch").read_text(encoding="utf-8")
        self.command("create_proposal", {"patch_text": patch_text,
            "base_delivery_id": before["current_delivery_id"],
            "source": "Explicit developer engineering reference patch, not a model or A6 result."}, store=store)
        return self.state(store)["proposals"][-1]

    def approve_and_apply(self, store=None):
        store = store or self.store
        proposal = self.proposal(store)
        self.command("approve_proposal", {"proposal_id": proposal["proposal_id"],
            "reason": "Explicit isolated preparation approval; no production or research acceptance."}, store=store)
        self.run_job("apply_proposal", {"proposal_id": proposal["proposal_id"]}, store=store)
        return self.state(store)

    def manager(self, store=None):
        store = store or self.store
        return workspace_manager(store.project_root, ROOT, self.state(store)["workspace"])

    @staticmethod
    def current(state):
        return next(row for row in state["deliveries"] if row["delivery_id"] == state["current_delivery_id"])

    def proof(self, filename, value):
        (PROOF / filename).write_text(json.dumps({"schema": "phoenix_p5_executor_drill_v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "scope": "A1-A5 preparation fault drill, not user A6 or model acceptance", "provider_calls": 0,
            "original_source_before": self.original_before, "original_source_after": verify_original_source(),
            **value}, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    def retain_validation(self, label, store, validation):
        """Keep actual logs/receipts after the temporary drill workspace closes."""
        directory = PROOF / "executor-native" / label
        directory.mkdir(parents=True, exist_ok=True)
        retained = {}
        for field in ("stdout", "stderr", "result_artifact", "isolation_artifact"):
            artifact = validation[field]
            source = store.project_root / artifact["path"]
            self.assertEqual(sha(source), artifact["sha256"])
            target = directory / (field + (".txt" if field in {"stdout", "stderr"} else ".json"))
            target.write_bytes(source.read_bytes())
            retained[field] = {"path": target.relative_to(ROOT).as_posix(), "sha256": sha(target),
                               "size_bytes": target.stat().st_size}
        return retained

    def test_scope_prepare_preserves_real_source_and_never_implicitly_starts_checks(self):
        other = self.store.create_task(self.project["project_id"], {"title": "No approved plan"},
                                       **self.write())["data"]["task"]
        with self.assertRaises(CollaborationError):
            self.store.command(other["task_id"], "prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID},
                               expected_version=0, **self.write())
        arguments = self.write()
        committed = self.command("prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, arguments=arguments)
        replay = EngineeringService(self.store, ROOT).command(self.task["task_id"], "prepare_workspace",
            {"adapter_id": PILOT_ADAPTER_ID}, expected_version=0, **arguments)
        self.assertEqual(committed["data"]["job"]["job_id"], replay["data"]["job"]["job_id"])
        self.assertEqual(len(self.state()["jobs"]), 1)
        self.assertTrue(EngineeringWorker(self.store, ROOT).run_once())
        state = self.state()
        self.assertEqual(state["jobs"][0]["status"], "succeeded", state["jobs"][0].get("reason"))
        self.assertFalse(EngineeringWorker(self.store, ROOT).run_once())
        self.assertEqual(len(state["validations"]), 0)
        self.assertEqual(state["workspace"]["execution_owner"], "phoenix_pilot_copy")
        self.assertFalse(state["backtest_applicable"])
        self.assertEqual(state["research_result"], "not_applicable")
        root = Path(state["workspace"]["root"])
        self.assertFalse((root / "reference.patch").exists())
        for name, expected in PILOT_SOURCE_HASHES.items():
            self.assertEqual(sha(root / name), expected)
        self.proof("p5-executor-scope-proof.json", {"success": True, "duplicate_requests_jobs": 1,
            "implicit_checks": 0, "copied_source_hashes": {name: sha(root / name) for name in PILOT_SOURCE_HASHES},
            "execution_owner": state["workspace"]["execution_owner"], "backtest_applicable": False})

    def test_scope_patch_needs_explicit_approval_and_new_delivery_invalidates_old_tree(self):
        before = self.prepare()
        old = self.current(before)
        proposal = self.proposal()
        root = Path(before["workspace"]["root"])
        self.assertEqual(sha(root / PILOT_ALLOWED_PATHS[0]), PILOT_SOURCE_HASHES[PILOT_ALLOWED_PATHS[0]])
        with self.assertRaises(CollaborationError) as denied:
            self.command("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        self.assertEqual(denied.exception.code, "proposal_unapproved")
        self.command("approve_proposal", {"proposal_id": proposal["proposal_id"],
            "reason": "Explicit engineering-only fixture approval."})
        self.run_job("apply_proposal", {"proposal_id": proposal["proposal_id"]})
        after = self.state()
        self.assertNotEqual(sha(root / PILOT_ALLOWED_PATHS[0]), PILOT_SOURCE_HASHES[PILOT_ALLOWED_PATHS[0]])
        self.assertNotEqual(after["current_delivery_id"], old["delivery_id"])
        with self.assertRaises(EngineeringError):
            self.manager().verify_delivery(after["workspace"], old)
        self.assertEqual(len(after["validations"]), 0)
        self.assertFalse(after["release_authorized"])
        self.run_job("rollback", {"delivery_id": after["current_delivery_id"],
            "reason": "Explicit isolated preparation rollback after applying the reviewed reference patch."})
        self.assertEqual(sha(root / PILOT_ALLOWED_PATHS[0]), PILOT_SOURCE_HASHES[PILOT_ALLOWED_PATHS[0]])
        self.assertNotEqual(self.state()["current_delivery_id"], old["delivery_id"])
        self.proof("p5-executor-approval-proof.json", {"success": True, "unapproved_apply_rejected": True,
            "new_delivery_invalidates_original": True, "explicit_rollback_restored_source": True,
            "implicit_validation_count": 0, "release_authorized": False})

    def test_scope_fixed_harness_test_and_untracked_changes_are_blocked_without_erasure(self):
        state = self.prepare()
        root = Path(state["workspace"]["root"])
        targets = ("run_pilot_checks.py", "osc_optimizer/tests/test_research_evidence_integrity.py")
        observed = []
        for target in targets:
            path = root / target
            original = path.read_bytes()
            changed = original + b"\n# retained fault-injection evidence\n"
            path.write_bytes(changed)
            inspection = self.manager().inspect(state["workspace"])
            self.assertFalse(inspection["scope_ok"])
            self.assertTrue(any(target in reason for reason in inspection["blockers"]))
            with self.assertRaises(EngineeringError):
                self.manager().verify_delivery(state["workspace"], self.current(state))
            self.assertEqual(path.read_bytes(), changed, "Fault evidence must not be silently deleted.")
            observed.append(target)
            path.write_bytes(original)
        extra = root / "unexpected.bin"
        extra.write_bytes(b"\0untracked fault proof")
        self.assertFalse(self.manager().inspect(state["workspace"])["scope_ok"])
        self.assertTrue(extra.exists())
        self.proof("p5-executor-tamper-proof.json", {"success": True, "fixed_paths_blocked": observed,
            "untracked_blocked": True, "fault_files_preserved": True, "native_execution_started": False})

    @unittest.skipUnless(os.name == "nt", "P5 pilot requires verified Windows AppContainer")
    def test_native_thirty_checks_fail_fix_pass_restore_continue_and_keep_original_authority(self):
        initial = self.prepare()
        self.run_job("run_tests", expected="failed")
        baseline_state = self.state()
        first = baseline_state["validations"][-1]
        self.assertEqual(first["command_id"], PILOT_COMMAND_ID)
        self.assertEqual(first["verification_status"], "verified")
        self.assertEqual(first["summary"]["checks"], PILOT_CHECK_COUNT)
        self.assertTrue(all(row["passed"] for row in first["summary"]["original_tests"]))
        self.assertFalse(first["summary"]["success"])
        self.assertGreater(first["summary"]["failed"], 0)
        self.assertIs(first["isolation_receipt"]["native_token_verified"], True)
        first_evidence = self.retain_validation("baseline", self.store, first)
        self.approve_and_apply()
        self.run_job("run_tests")
        accepted_check_state = self.state()
        passing = accepted_check_state["validations"][-1]
        self.assertEqual(passing["summary"]["failed"], 0)
        self.assertEqual([row["name"] for row in passing["summary"]["original_tests"]], list(PILOT_ORIGINAL_TEST_NAMES))
        self.assertEqual([row["name"] for row in passing["summary"]["oracle_checks"]], list(PILOT_ORACLE_NAMES))
        self.assertTrue(accepted_check_state["validations"][0]["stale"])
        self.assertFalse(accepted_check_state["release_authorized"])
        fixed_evidence = self.retain_validation("fixed", self.store, passing)
        self.run_job("rollback", {"delivery_id": accepted_check_state["current_delivery_id"],
            "reason": "Explicit preparation recovery; preserve all earlier check receipts."})
        reverted = self.state()
        original_workspace = Path(reverted["workspace"]["root"])
        self.assertEqual(sha(original_workspace / PILOT_ALLOWED_PATHS[0]), initial["deliveries"][0]["code_hash"])
        self.assertTrue(all(row["stale"] for row in reverted["validations"]))
        before_files = _inventory(self.source / "collaboration_data", managed=True)
        with _database(self.source / "collaboration_data/phoenix.sqlite3") as connection:
            before_database = database_fingerprint(connection)
        backup = self.base / "backup"
        target = self.base / "restored"
        receipt = create_backup(self.source, backup, allowed_root=ROOT)
        restore_backup(backup, target, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=ROOT)
        verification = verify_restored(target, expected_manifest_sha256=receipt["manifest_sha256"], allowed_root=ROOT)
        self.assertTrue(verification["complete"])
        blocked_job = {"job_id": "p5_restored_before_activation", "task_id": self.task["task_id"],
            "action": "rollback", "workspace": reverted["workspace"], "current_delivery": self.current(reverted),
            "approval_binding": reverted["current_approval_binding"]}
        class ReadOnlyStore:
            project_root = target
        with patch("collaboration.workspace_factory.workspace_manager",
                   side_effect=AssertionError("Quarantine must stop before workspace selection.")) as selected:
            before_activate = EngineeringExecutor(ReadOnlyStore(), ROOT).execute(blocked_job)
        selected.assert_not_called()
        self.assertEqual(before_activate["status"], "blocked")
        activate_restored_workspace(target, allowed_root=ROOT, expected_manifest_sha256=receipt["manifest_sha256"],
            actor="p5_preparation_test_operator", reason="Explicit isolated P5 preparation restore, no user A6 execution.")
        recovered = EngineeringStore(target)
        restored_state = self.state(recovered)
        self.manager(recovered).verify_delivery(restored_state["workspace"], self.current(restored_state))
        mapped = map_recovery_path(target, restored_state["workspace"]["root"])
        self.assertNotEqual(mapped, original_workspace)
        self.approve_and_apply(recovered)
        self.run_job("run_tests", store=recovered)
        continued = self.state(recovered)
        self.assertTrue(continued["validations"][-1]["summary"]["success"])
        restored_evidence = self.retain_validation("restored", recovered, continued["validations"][-1])
        self.assertEqual(_inventory(self.source / "collaboration_data", managed=True), before_files)
        with _database(self.source / "collaboration_data/phoenix.sqlite3") as connection:
            self.assertEqual(database_fingerprint(connection), before_database)
        self.proof("p5-executor-native-proof.json", {"success": True,
            "baseline": first["summary"], "fixed": passing["summary"],
            "restored_continuation": continued["validations"][-1]["summary"],
            "baseline_isolation": first["isolation_receipt"], "fixed_isolation": passing["isolation_receipt"],
            "restored_isolation": continued["validations"][-1]["isolation_receipt"],
            "frozen_bindings": {label: {key: value[key] for key in ("delivery_id", "delivery_bundle_hash",
                "data_hash", "config_hash", "environment_hash", "command_registry_hash")}
                for label, value in (("baseline", first), ("fixed", passing),
                                     ("restored", continued["validations"][-1]))},
            "actual_evidence": {"baseline": first_evidence, "fixed": fixed_evidence, "restored": restored_evidence},
            "manifest_sha256": receipt["manifest_sha256"], "restore_verified": True,
            "quarantine_blocked_direct_execution": True, "activation_was_explicit": True,
            "original_database_and_managed_files_unchanged_after_restore": True,
            "release_authorized": False, "backtest_applicable": False,
            "next_stage_was_automatically_queued": False})


if __name__ == "__main__":
    unittest.main()
