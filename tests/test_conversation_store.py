import concurrent.futures
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.context import build_work_package
from collaboration.conversation_store import ConversationStore
from collaboration.domain import CollaborationError, content_hash
from collaboration.store import CollaborationStore


class ConversationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ConversationStore(self.root)
        self.counter = 0
        self.project = self.store.create_project({"name": "P2 fixture"}, **self.write())["data"]["project"]
        proposed = self.store.create_goal_revision(
            self.project["project_id"],
            {
                "content": {
                    "objective": "Discuss one bounded task.",
                    "success_criteria": ["Keep evidence and boundaries."],
                }
            },
            expected_version=self.project["version"],
            **self.write(),
        )
        self.project = self.store.decide_revision(
            "goal",
            proposed["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=proposed["data"]["project"]["version"],
            **self.write(),
        )["data"]["project"]
        self.task = self.new_task()

    def write(self, key=None):
        self.counter += 1
        return {"actor": "local_owner", "idempotency_key": key or f"p2-request-{self.counter}"}

    def new_task(self):
        return self.store.create_task(self.project["project_id"], {"title": "Discuss a function"}, **self.write())[
            "data"
        ]["task"]

    def version(self, task_id=None):
        return self.store.get_conversation(task_id or self.task["task_id"])["task_version"]

    @staticmethod
    def profile(**changes):
        profile = {
            "profile_id": "fixture",
            "label": "Offline fixture",
            "runner": "api_chat",
            "model": "fixture-model",
            "provider": "fixture-provider",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "capabilities": {"read_only": "supported", "resume": "supported", "message_ack": "supported"},
        }
        profile.update(changes)
        profile["fingerprint"] = content_hash(profile)
        return profile

    def session(self, role="planner", task_id=None, **kwargs):
        task_id = task_id or self.task["task_id"]
        return self.store.create_agent_session(
            task_id, role, self.profile(), expected_version=self.version(task_id), **self.write(), **kwargs
        )["data"]["session"]

    def send(self, session, body="Please explain the current task.", key=None):
        return self.store.enqueue_message(
            session["task_id"],
            session["session_id"],
            body,
            expected_version=self.version(session["task_id"]),
            **self.write(key),
        )["data"]["job"]

    def complete(
        self, job, body="A discussion response, not executed work.", native="native-fixture", seconds=0.2, **changes
    ):
        self.store.mark_dispatched(job["job_id"])
        result = {
            "status": "completed",
            "text": body,
            "native_session_id": native,
            "actual_model": "fixture-model",
            "provider": "fixture-provider",
            "exit_code": 0,
        }
        result.update(changes)
        return self.store.finish_job(job["job_id"], result, seconds)

    def test_addon_preserves_p1_schema_and_manual_tables(self):
        session = self.session()
        self.send(session)
        p1 = CollaborationStore(self.root).get_task(self.task["task_id"])
        self.assertEqual(p1["messages"], [])
        self.assertEqual(p1["sessions"], [])
        self.assertEqual(p1["jobs"], [])
        self.assertEqual(p1["status"], "planning")
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(self.store.get_conversation(self.task["task_id"])["budget"]["runs_used"], 0)

    def test_session_replay_uses_client_identity_not_current_profile_configuration(self):
        version, key = self.version(), "lost-create-response"
        first = self.store.create_agent_session(
            self.task["task_id"], "planner", self.profile(), expected_version=version, **self.write(key)
        )
        replay = self.store.create_agent_session(
            self.task["task_id"],
            "planner",
            self.profile(model="changed-server-model", capabilities={"read_only": "unverified"}),
            expected_version=version,
            **self.write(key),
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["data"], first["data"])
        request = {
            "task_id": self.task["task_id"],
            "role": "planner",
            "profile_id": "fixture",
            "replace_session_id": None,
            "reason": "",
            "expected_version": version,
        }
        self.assertTrue(
            self.store.replay_command("p2.create_agent_session", request, actor="local_owner", idempotency_key=key)[
                "replayed"
            ]
        )
        with self.assertRaises(CollaborationError) as error:
            self.store.replay_command(
                "p2.create_agent_session",
                {**request, "profile_id": "different"},
                actor="local_owner",
                idempotency_key=key,
            )
        self.assertEqual(error.exception.code, "idempotency_conflict")
        self.assertIsNone(self.store.replay_command("unused", {}, actor="local_owner", idempotency_key="not-committed"))

    def test_delta_event_deduplication_keeps_fingerprints_without_raw_identifiers(self):
        session = self.session()
        self.send(session)
        job = self.store.claim_next("worker")
        event = {"type": "output.delta", "event_id": "opaque-native-id-never-store", "text": "part-one"}
        first = self.store.append_runner_event(job["job_id"], event)
        replay = self.store.append_runner_event(job["job_id"], event)
        self.assertEqual(first["run"]["version"], replay["run"]["version"])
        with self.assertRaises(CollaborationError) as error:
            self.store.append_runner_event(job["job_id"], {**event, "text": "part-two"})
        self.assertEqual(error.exception.code, "runner_event_conflict")
        with self.store._connection() as connection:
            dumped = "\n".join(connection.iterdump())
        self.assertNotIn("opaque-native-id-never-store", dumped)
        self.assertNotIn("part-one", dumped)
        self.assertNotIn("part-two", dumped)

    def test_message_idempotency_and_cas_keep_one_persistent_job(self):
        session = self.session()
        kwargs = {"expected_version": self.version(), **self.write("one-message")}
        first = self.store.enqueue_message(self.task["task_id"], session["session_id"], "Question once.", **kwargs)
        repeat = self.store.enqueue_message(self.task["task_id"], session["session_id"], "Question once.", **kwargs)
        self.assertTrue(repeat["replayed"])
        self.assertEqual(first["data"]["job"]["job_id"], repeat["data"]["job"]["job_id"])
        with self.assertRaises(CollaborationError) as error:
            self.store.enqueue_message(self.task["task_id"], session["session_id"], "Different question.", **kwargs)
        self.assertEqual(error.exception.code, "idempotency_conflict")
        with self.assertRaises(CollaborationError) as error:
            self.store.enqueue_message(
                self.task["task_id"],
                session["session_id"],
                "Stale browser.",
                expected_version=kwargs["expected_version"],
                **self.write(),
            )
        self.assertEqual(error.exception.code, "version_conflict")

    def test_same_role_and_task_history_do_not_leak_across_sessions(self):
        one = self.session()
        two = self.session("reviewer")
        other_task = self.new_task()
        other = self.session(task_id=other_task["task_id"])
        self.send(one, "Private planner question.")
        self.complete(self.store.claim_next("worker"), body="Private planner answer.", native="planner-native")
        review_job = self.send(two, "Independent review question.")
        review_packet = self.store.build_work_package(review_job["job_id"])
        self.assertNotIn("Private planner question", json.dumps(review_packet))
        self.assertNotIn("Private planner answer", json.dumps(review_packet))
        other_job = self.send(other, "Other task question.")
        other_packet = self.store.build_work_package(other_job["job_id"])
        self.assertNotIn("Private planner", json.dumps(other_packet))
        self.assertNotEqual(one["session_id"], other["session_id"])

    def test_followup_queued_before_response_gets_completed_prior_api_history(self):
        session = self.session()
        first = self.send(session, "First question unique.")
        claimed = self.store.claim_next("worker")
        second = self.send(session, "Second question unique.")
        self.assertIsNone(self.store.claim_next("other-worker"))
        self.complete(claimed, body="First answer unique.")
        resumed = self.store.claim_next("worker")
        self.assertEqual(resumed["job_id"], second["job_id"])
        self.assertEqual(resumed["session"]["native_session_id"], "native-fixture")
        packet = self.store.build_work_package(second["job_id"])
        contents = [message["content"] for message in packet["messages"]]
        self.assertIn("First question unique.", contents)
        self.assertIn("First answer unique.", contents)
        self.assertEqual(contents[-1], "Second question unique.")
        self.assertEqual(contents.count("Second question unique."), 1)
        self.assertNotIn("First question unique.", packet["prompt"])
        self.assertNotIn("First answer unique.", packet["prompt"])
        self.assertEqual(first["status"], "queued")

    def test_concurrent_workers_cannot_claim_two_turns_of_one_session(self):
        session = self.session()
        self.send(session)
        self.send(session, "Another queued question.")
        barrier = threading.Barrier(2)

        def claim(worker):
            barrier.wait()
            return self.store.claim_next(worker)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ("worker-one", "worker-two")))
        self.assertEqual(sum(item is not None for item in results), 1)
        conversation = self.store.get_conversation(self.task["task_id"])
        self.assertEqual(conversation["budget"]["runs_used"], 1)
        self.assertEqual(len(conversation["runs"]), 1)

    def test_queue_binding_change_retains_input_without_call_or_budget_use(self):
        session = self.session()
        job = self.send(session, "Do not reroute this old message.")
        project = self.store.get_project(self.project["project_id"])
        proposed = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "A changed approved goal.", "success_criteria": ["Another boundary."]}},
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
        self.assertIsNone(self.store.claim_next("worker"))
        held = self.store.get_conversation_job(job["job_id"])
        self.assertEqual(held["status"], "needs_confirmation")
        self.assertEqual(held["message"]["text"], "Do not reroute this old message.")
        self.assertIsNone(held["run_id"])
        self.assertEqual(self.store.get_conversation(self.task["task_id"])["budget"]["runs_used"], 0)

    def test_cancel_before_dispatch_and_inflight_have_distinct_truthful_states(self):
        session = self.session()
        queued = self.send(session)
        cancelled = self.store.cancel_job(queued["job_id"], expected_version=self.version(), **self.write())["data"][
            "job"
        ]
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(cancelled["run_id"])
        self.send(session, "A claimed request.")
        claimed = self.store.claim_next("worker")
        requested = self.store.cancel_job(claimed["job_id"], expected_version=self.version(), **self.write())["data"][
            "job"
        ]
        self.assertEqual(requested["status"], "cancel_requested")
        with self.assertRaises(CollaborationError):
            self.store.mark_dispatched(claimed["job_id"])
        result = self.store.finish_job(claimed["job_id"], {"status": "cancelled", "executed": False}, 0.1)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.store.get_conversation(self.task["task_id"])["budget"]["reserved_seconds"], 0)

    def test_session_start_is_not_a_message_ack_and_deltas_do_not_churn_task_cas(self):
        session = self.session()
        self.send(session)
        job = self.store.claim_next("worker")
        self.store.mark_dispatched(job["job_id"])
        bound = self.store.append_runner_event(
            job["job_id"], {"type": "session.bound", "native_session_id": "native-one"}
        )
        self.assertNotEqual(bound["message"]["delivery_status"], "native_accepted")
        before = self.version()
        delta = self.store.append_runner_event(job["job_id"], {"type": "output.delta", "text": "Some partial content."})
        self.assertEqual(self.version(), before)
        self.assertGreater(delta["run"]["version"], bound["run"]["version"])
        accepted = self.store.append_runner_event(
            job["job_id"], {"type": "message.accepted", "message_id": job["message_id"]}
        )
        self.assertEqual(accepted["message"]["delivery_status"], "native_accepted")

    def test_worker_loss_never_replays_and_replacement_requires_manual_unknown_resolution(self):
        session = self.session()
        self.send(session, "One uncertain invocation.")
        job = self.store.claim_next("old-worker")
        self.store.mark_dispatched(job["job_id"])
        recovered = ConversationStore(self.root).recover_interrupted()
        self.assertEqual(recovered[0]["status"], "dispatch_unknown")
        self.assertEqual(self.store.recover_interrupted(), [])
        self.assertIsNone(self.store.claim_next("new-worker"))
        with self.assertRaises(CollaborationError):
            self.session(replace_session_id=session["session_id"], reason="Try to bypass inspection.")
        settled = self.store.resolve_unknown(
            job["job_id"],
            reason="Owner inspected the previous process and chooses to abandon this attempt.",
            expected_version=self.version(),
            **self.write(),
        )["data"]
        self.assertEqual(settled["job"]["status"], "dispatch_unknown")
        self.assertFalse(settled["job"]["active"])
        self.assertEqual(settled["conversation"]["budget"]["reserved_seconds"], 120)
        self.assertEqual(settled["conversation"]["sessions"][0]["state"], "requires_replacement")
        with self.assertRaises(CollaborationError):
            self.send(session, "Cannot continue this unknown native session.")
        replacement = self.session(
            replace_session_id=session["session_id"], reason="New logical conversation after inspection."
        )
        self.assertIsNone(replacement["native_session_id"])
        self.assertEqual(replacement["replaces_session_id"], session["session_id"])
        self.assertEqual(replacement["handoff_summary"]["unresolved"][0]["status"], "dispatch_unknown")

    def test_replacement_handoff_preserves_prior_results_without_replaying_instructions(self):
        session = self.session()
        self.send(session, "An old instruction which must not execute again.")
        self.complete(self.store.claim_next("worker"), body="An old useful result.")
        replacement = self.session(replace_session_id=session["session_id"], reason="Switch to a fresh native session.")
        queued = self.send(replacement, "Continue the discussion from the recorded result.")
        packet = self.store.build_work_package(queued["job_id"])
        self.assertIn("An old useful result.", packet["prompt"])
        self.assertNotIn("An old instruction which must not execute again.", packet["prompt"])
        self.assertEqual(packet["authority"]["handoff_summary"]["source_session_id"], session["session_id"])

    def test_budget_attempt_and_time_limits_survive_restart_and_finish_is_idempotent(self):
        session = self.session()
        self.send(session)
        job = self.store.claim_next("worker")
        self.complete(job, seconds=120)
        self.store.finish_job(job["job_id"], {"status": "completed", "text": "Duplicate terminal result."}, 120)
        for index in range(9):
            self.send(session, f"Round {index}.")
            self.complete(self.store.claim_next("worker"), seconds=120)
        reopened = ConversationStore(self.root)
        budget = reopened.get_conversation(self.task["task_id"])["budget"]
        self.assertEqual(budget["runs_used"], 10)
        self.assertEqual(budget["seconds_used"], 1200)
        final = self.send(session, "Over the cumulative time limit.")
        self.assertIsNone(reopened.claim_next("new-worker"))
        self.assertEqual(reopened.get_conversation_job(final["job_id"])["status"], "blocked")

    def test_twenty_claimed_attempts_are_not_reset_by_new_sessions(self):
        session = self.session()
        for index in range(20):
            self.send(session, f"Attempt {index}.")
            self.complete(self.store.claim_next("worker"), seconds=0)
        replacement = self.session(
            replace_session_id=session["session_id"], reason="A new session cannot reset the task budget."
        )
        self.send(replacement, "No twenty-first invocation.")
        self.assertIsNone(self.store.claim_next("worker"))
        self.assertEqual(self.store.get_conversation(self.task["task_id"])["budget"]["runs_used"], 20)

    def test_fractional_remaining_budget_cannot_dispatch_a_zero_timeout_attempt(self):
        session = self.session()
        for index in range(10):
            self.send(session, f"Time-limited round {index}.")
            job = self.store.claim_next("worker")
            self.assertIs(type(job["timeout_seconds"]), int)
            self.assertGreaterEqual(job["timeout_seconds"], 1)
            self.complete(job, seconds=119.5 if index == 9 else 120)
        self.send(session, "Only half a second remains.")
        self.assertIsNone(self.store.claim_next("worker"))
        conversation = self.store.get_conversation(self.task["task_id"])
        self.assertEqual(conversation["budget"]["remaining_seconds"], 0.5)
        self.assertEqual(conversation["budget"]["runs_used"], 10)
        self.assertEqual(conversation["jobs"][-1]["status"], "blocked")

    def test_observed_model_mismatch_blocks_without_engineering_acceptance(self):
        session = self.session()
        self.send(session)
        result = self.complete(self.store.claim_next("worker"), actual_model="another-model")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["session"]["state"], "blocked")
        self.assertEqual(self.store.get_task(self.task["task_id"])["engineering_result"], "unverified")
        self.assertFalse(self.store.get_task(self.task["task_id"])["release_authorized"])

    def test_native_identity_cannot_cross_role_boundaries(self):
        planner = self.session()
        reviewer = self.session("reviewer")
        self.send(planner)
        self.complete(self.store.claim_next("worker"), native="shared-native")
        self.send(reviewer)
        collision = self.complete(self.store.claim_next("worker"), native="shared-native")
        self.assertEqual(collision["status"], "blocked")
        self.assertIsNone(collision["session"]["native_session_id"])

    def test_claim_event_failure_rolls_back_run_budget_and_projection(self):
        session = self.session()
        job = self.send(session)
        with (
            patch.object(self.store, "_event", side_effect=RuntimeError("Cannot preserve claim.")),
            self.assertRaises(RuntimeError),
        ):
            self.store.claim_next("worker")
        snapshot = self.store.get_conversation(self.task["task_id"])
        self.assertEqual(snapshot["runs"], [])
        self.assertEqual(snapshot["budget"]["runs_used"], 0)
        self.assertEqual(self.store.get_conversation_job(job["job_id"])["status"], "queued")
        self.assertIsNotNone(self.store.claim_next("worker"))

    def test_context_is_frozen_bounded_and_handoff_uses_one_snapshot(self):
        session = self.session()
        queued = self.send(session)
        first = self.store.build_work_package(queued["job_id"])
        self.send(session, "A later question must not enter the earlier packet.")
        self.assertEqual(first, self.store.build_work_package(queued["job_id"]))
        self.assertNotIn("A later question", first["prompt"])
        handoff = self.store.read_handoff_snapshot(self.task["task_id"])
        self.assertEqual(handoff["conversation"]["task_version"], handoff["task"]["version"])
        self.assertTrue(all(event["seq"] <= handoff["event_seq"] for event in handoff["events"]))
        too_large = {**queued["message"], "text": "x" * 5000}
        with self.assertRaises(CollaborationError):
            build_work_package(
                task=handoff["task"],
                project=handoff["project"],
                session=session,
                message=too_large,
                history=[],
                recent_jobs=[],
                source_event_range={"first_seq": 0, "last_seq": 0},
                max_chars=4000,
            )

    def test_credentials_are_redacted_and_partial_output_is_never_persisted(self):
        session = self.session()
        secret = "sk-fixture-secret-123456789"
        self.send(session, f"api_key={secret} Authorization: Basic Zml4dHVyZTpwYXNzd29yZA==")
        job = self.store.claim_next("worker")
        self.store.mark_dispatched(job["job_id"])
        self.store.append_runner_event(job["job_id"], {"type": "output.delta", "text": "partial-secret-part-one"})
        self.store.append_runner_event(job["job_id"], {"type": "output.delta", "text": "partial-secret-part-two"})
        self.store.finish_job(
            job["job_id"], {"status": "completed", "text": f"QWEN_SERVER_TOKEN=fixture-token {secret}"}, 1
        )
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as connection:
            dumped = "\n".join(connection.iterdump())
        for value in (
            secret,
            "Zml4dHVyZTpwYXNzd29yZA==",
            "fixture-token",
            "partial-secret-part-one",
            "partial-secret-part-two",
        ):
            self.assertNotIn(value, dumped)

    def test_unverified_or_credential_bearing_profiles_are_not_accepted(self):
        for profile in (
            self.profile(capabilities={"read_only": "unverified"}),
            {**self.profile(), "api_key": "fixture-secret"},
            self.profile(roles=["reviewer"]),
        ):
            with self.subTest(profile=profile), self.assertRaises(CollaborationError):
                self.store.create_agent_session(
                    self.task["task_id"], "planner", profile, expected_version=self.version(), **self.write()
                )


if __name__ == "__main__":
    unittest.main()
