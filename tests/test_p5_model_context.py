"""Real pilot workspace packets and advisory bridge, without supplier calls."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_engineering_store as domain_fixtures
import test_pilot_registry as source_fixtures

from collaboration.domain import CollaborationError
from collaboration.engineering_executor import EngineeringExecutor
from collaboration.engineering_model_jobs import EngineeringModelJobs, model_packet
from collaboration.engineering_store import EngineeringStore
from collaboration.engineering_workspace import EngineeringError
from collaboration.pilot_registry import PILOT_ADAPTER_ID, PILOT_ALLOWED_PATHS
from collaboration.worker import ConversationWorker
from collaboration.worker_runtime import process_identity
from collaboration.workspace_factory import workspace_manager
from runners.base import RunnerResult
from scripts.p5_prepare_pilot import ROOT, prepare_pilot


class PilotModelContextTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups/p5_model_context_tests"
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        seed = prepare_pilot(self.root, reason="Explicit model-context protocol fixture", approve_goal=True)
        self.store = EngineeringStore(self.root)
        self.task_id = seed["task_id"]
        task = self.store.get_task(self.task_id)
        self.store.decide_revision("plan", seed["plan_revision_id"], "approve", expected_version=task["version"], actor="local_owner", idempotency_key="model-context-plan-approval")
        self.store.command(self.task_id, "prepare_workspace", {"adapter_id": PILOT_ADAPTER_ID}, expected_version=0, actor="local_owner", idempotency_key="model-context-prepare")
        job = self.store.claim_engineering_job("model_context_fixture", process_identity())
        result = EngineeringExecutor(self.store, ROOT).execute(job)
        result = self.store.finish_engineering_job(job["job_id"], result)
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        self.workspace = self.store.get_engineering(self.task_id)["workspace"]
        self.delivery = result["delivery"]
        self.manager = workspace_manager(self.root, ROOT, self.workspace)
        self.code_path = PILOT_ALLOWED_PATHS[0]
        self.original = (Path(self.workspace["root"]) / self.code_path).read_text(encoding="utf-8")
        self.counter = 0

    def packet(self, action, store=None):
        text = model_packet(store or self.store, {"task_id": self.task_id, "action": action,
            "workspace": self.workspace, "current_delivery": self.delivery, "payload": {"instruction": "Implement the approved bounded manifest-path fix."}}, self.manager)
        header, rest = text.split("\nBEGIN_EVIDENCE_JSON\n", 1)
        return header, json.loads(rest.rsplit("\nEND_EVIDENCE_JSON", 1)[0])

    def test_actual_pilot_packet_binds_nested_source_and_function_only_scope(self):
        header, packet = self.packet("request_model_proposal")
        self.assertIn("relative_hashes", header)
        self.assertIn(self.code_path, header)
        self.assertNotIn("positions(prices)", header)
        self.assertNotIn("synthetic engineering exercise", header)
        self.assertNotIn("strategy.py", packet["files"])
        self.assertEqual(packet["files"][self.code_path], self.original)
        self.assertEqual(packet["base_delivery_id"], self.delivery["delivery_id"])
        self.assertEqual(packet["base_tree_hash"], self.delivery["tree_hash"])
        self.assertEqual(packet["delivery_bundle_hash"], self.delivery["delivery_bundle_hash"])
        self.assertFalse(packet["backtest_applicable"])
        self.assertFalse(packet["method_spec"]["applicable"])
        self.assertFalse(packet["agent_workspace_enabled"])
        self.assertEqual(packet["execution_mode"], "proposal_apply")
        self.assertIn("separate human approval", header)

    def test_role_schemas_are_distinct_and_acceptance_cannot_demand_a_fake_backtest(self):
        for action, schema in (("request_model_proposal", "phoenix_engineering_proposal_v1"),
                               ("request_review", "phoenix_engineering_review_v1"),
                               ("request_acceptance", "phoenix_engineering_acceptance_v1")):
            with self.subTest(action=action):
                header, packet = self.packet(action)
                self.assertIn(schema, header)
                self.assertEqual(packet["approval_binding"], self.delivery["approval_binding"])
                self.assertEqual(packet["delivery_bundle_hash"], self.delivery["delivery_bundle_hash"])
                self.assertEqual(packet["required_checks"], ["tests"])
                self.assertEqual(packet["acceptance_criteria"], self.store.get_task(self.task_id)["plan_revision"]["content"]["acceptance_criteria"])
                if action != "request_model_proposal":
                    self.assertIn("backtest is not applicable", header.lower())
                    self.assertNotIn("passing fixed backtest", header)

    def test_recorded_isolation_evidence_is_verified_and_visible_in_the_packet(self):
        directory = self.store.root / "engineering_evidence/packet_recording_fixture"
        directory.mkdir()
        payload = {"schema": "explicit_packet_serialization_fixture", "status": "unverified", "note": "Not a native isolation success proof"}
        path = directory / "isolation.json"
        raw = json.dumps(payload).encode()
        path.write_bytes(raw)
        descriptor = {"artifact_id": "packet-isolation-recording", "kind": "execution_isolation", "path": path.relative_to(self.root).as_posix(), "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
        state = self.store.get_engineering(self.task_id)
        state["validations"] = [{"validation_id": "recorded-unverified-check", "kind": "tests", "status": "failed", "verification_status": "unverified",
                                 "delivery_id": self.delivery["delivery_id"], "delivery_bundle_hash": self.delivery["delivery_bundle_hash"],
                                 "command_id": "research_integrity_checks_v1", "isolation_receipt": payload, "isolation_artifact": descriptor, "stale": False}]
        # Only the recorded projection is supplied here; it is not inserted or
        # accepted as a qualified engineering result by the domain store.
        with patch.object(self.store, "get_engineering", return_value=state):
            _, packet = self.packet("request_review")
        validation = packet["validations"][0]
        self.assertEqual(validation["isolation_receipt"], payload)
        self.assertEqual(json.loads(validation["isolation_artifact_text"]), payload)
        path.write_text("Changed recording", encoding="utf-8")
        with patch.object(self.store, "get_engineering", return_value=state), self.assertRaises(EngineeringError):
            self.packet("request_review")

    def test_ordinary_or_forged_engineering_actor_does_not_raise_the_discussion_limit(self):
        profile = domain_fixtures.EngineeringStoreTests.profile()
        for index, actor in enumerate(("local_owner", "engineering-worker:ejob_not_a_running_parent")):
            session = self.store.create_agent_session(self.task_id, ("planner", "reviewer")[index], profile,
                expected_version=self.store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key=f"ordinary-limit-session-{index}")["data"]["session"]
            job = self.store.enqueue_message(self.task_id, session["session_id"], "bounded context record\n" * 2500,
                expected_version=self.store.get_task(self.task_id)["version"], actor=actor, idempotency_key=f"ordinary-limit-message-{index}")["data"]["job"]
            with self.store._connection() as connection:
                raw_job = self.store._conv(connection, "conversation_jobs", job["job_id"])
                raw_session = self.store._conv(connection, "agent_sessions", session["session_id"])
                message = self.store._conv(connection, "conversation_messages", job["message_id"])
                self.assertEqual(self.store._work_package_limit(connection, raw_job, raw_session, message), 48_000)
            with self.assertRaises(CollaborationError) as error:
                self.store.build_work_package(job["job_id"])
            self.assertEqual(error.exception.code, "context_too_large")

    def proposal_job(self):
        profile = domain_fixtures.EngineeringStoreTests.profile()
        self.counter += 1
        self.store.command(self.task_id, "request_model_proposal", {"profile_id": profile["profile_id"], "instruction": "Propose only relative_hashes body changes."},
                           expected_version=self.store.get_engineering(self.task_id)["version"], actor="local_owner", idempotency_key=f"model-context-proposal-{self.counter}", server_context={"profile_snapshot": profile})
        return self.store.claim_engineering_job("model_context_fixture", process_identity()), profile

    def test_existing_parent_requires_its_active_lease_and_matching_role_for_the_larger_limit(self):
        parent, profile = self.proposal_job()

        def child(role):
            session = self.store.create_agent_session(self.task_id, role, profile,
                expected_version=self.store.get_task(self.task_id)["version"], actor="local_owner", idempotency_key="limit-session-" + role)["data"]["session"]
            return self.store.enqueue_message(self.task_id, session["session_id"], "Inspect the bounded packet",
                expected_version=self.store.get_task(self.task_id)["version"], actor="engineering-worker:" + parent["job_id"], idempotency_key="limit-message-" + role)["data"]["job"]

        def limit(job):
            with self.store._connection() as connection:
                raw_job = self.store._conv(connection, "conversation_jobs", job["job_id"])
                session = self.store._conv(connection, "agent_sessions", job["session_id"])
                message = self.store._conv(connection, "conversation_messages", job["message_id"])
                return self.store._work_package_limit(connection, raw_job, session, message)

        implementer = child("implementer")
        self.assertEqual(limit(implementer), 48_000)
        lease = self.store.acquire_lease(self.task_id, parent["job_id"], "engineering_model", process_identity())
        try:
            self.assertEqual(limit(implementer), 160_000)
            self.assertEqual(limit(child("reviewer")), 48_000)
        finally:
            self.store.release_lease(lease, confirmed_stopped=True)

    def run_advisory_proposal(self, *, wrong_base=False):
        job, profile = self.proposal_job()
        replacement = source_fixtures.corrected_source(self.original)
        raw = json.dumps({"schema": "phoenix_engineering_proposal_v1", "base_delivery_id": "wrong-delivery" if wrong_base else self.delivery["delivery_id"],
                          "base_tree_hash": self.delivery["tree_hash"], "replacement_source": replacement,
                          "summary": "Explicit in-process proposal recording; not supplier output", "linked_finding_ids": []})
        outer = self
        requests = []

        class RecordedRunner:
            def run(self, request, emit, cancelled):
                requests.append(request)
                outer.assertEqual(request.role, "implementer")
                outer.assertFalse(cancelled())
                outer.assertGreater(len(request.prompt), 48_000)
                content = next(message["content"] for message in reversed(request.messages) if "BEGIN_EVIDENCE_JSON" in message.get("content", ""))
                source_packet = json.loads(content.split("\nBEGIN_EVIDENCE_JSON\n", 1)[1].rsplit("\nEND_EVIDENCE_JSON", 1)[0])
                outer.assertEqual(source_packet["files"][outer.code_path], outer.original)
                emit({"type": "run.started", "actual_model": profile["model"], "provider": profile["provider"]})
                return RunnerResult("completed", text=raw, actual_model=profile["model"], provider=profile["provider"], exit_code=0)

        worker = ConversationWorker(self.store, ROOT, runner_factory=lambda *_args: RecordedRunner(), profile_loader=lambda _root: [{**profile, "enabled": True}])

        def emit(event):
            self.store.append_engineering_event(job["job_id"], event)
            if event.get("type") == "conversation.child_queued":
                self.assertTrue(worker.run_once())

        with patch("runners.profiles.load_profiles", return_value=[{**profile, "enabled": True}]):
            result = EngineeringModelJobs(self.store, ROOT, timeout_seconds=2).execute(job, emit=emit)
        child_errors = [(item["status"], (self.store.get_conversation_job(item["job_id"]).get("run") or {}).get("error")) for item in self.store.get_conversation(self.task_id)["jobs"]]
        self.assertEqual(len(requests), 1, {"result": result, "child_errors": child_errors})
        return job, result

    def test_complete_source_proposal_becomes_nested_diff_without_writing_or_applying_it(self):
        job, result = self.run_advisory_proposal()
        self.assertEqual(result["status"], "succeeded", result.get("reason"))
        proposal = result["proposal"]
        self.assertIn(f"diff --git a/{self.code_path} b/{self.code_path}\n", proposal["patch_text"])
        self.assertIn(f"--- a/{self.code_path}\n+++ b/{self.code_path}\n", proposal["patch_text"])
        self.assertNotIn("a/strategy.py", proposal["patch_text"])
        self.assertEqual((Path(self.workspace["root"]) / self.code_path).read_text(encoding="utf-8"), self.original)
        finished = self.store.finish_engineering_job(job["job_id"], result)
        self.assertEqual(finished["status"], "succeeded", finished.get("reason"))
        state = self.store.get_engineering(self.task_id)
        self.assertEqual(state["proposals"][0]["status"], "pending")
        self.assertEqual(state["current_delivery_id"], self.delivery["delivery_id"])
        self.assertEqual(state["engineering_result"], "unverified")
        self.assertFalse(state["release_authorized"])
        self.assertEqual(self.store.list_agent_sessions(self.task_id)[0]["role"], "implementer")

    def test_proposal_bound_to_another_delivery_cannot_be_registered(self):
        job, result = self.run_advisory_proposal(wrong_base=True)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("current delivery", result["reason"])
        self.store.finish_engineering_job(job["job_id"], result)
        self.assertEqual(self.store.get_engineering(self.task_id)["proposals"], [])


if __name__ == "__main__":
    unittest.main()
