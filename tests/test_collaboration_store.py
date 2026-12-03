import concurrent.futures
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.domain import CollaborationError
from collaboration.store import CollaborationStore


class CollaborationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = CollaborationStore(self.root)
        self.serial = 0

    def write(self, key=None):
        self.serial += 1
        return {"actor": "local_owner", "idempotency_key": key or f"request-{self.serial}"}

    def project(self, *, approve=True):
        project = self.store.create_project({"name": "Research", "description": "P1 manual fixture."}, **self.write())[
            "data"
        ]["project"]
        if not approve:
            return project
        result = self.store.create_goal_revision(
            project["project_id"],
            {
                "content": {
                    "objective": "Check a bounded change.",
                    "success_criteria": ["Preserve evidence."],
                    "constraints": ["No production release."],
                }
            },
            expected_version=project["version"],
            **self.write(),
        )
        result = self.store.decide_revision(
            "goal",
            result["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=result["data"]["project"]["version"],
            **self.write(),
        )
        return result["data"]["project"]

    def task(self, *, ready=True, project=None):
        project = project or self.project()
        task = self.store.create_task(
            project["project_id"], {"title": "Fix one function", "description": "Original request."}, **self.write()
        )["data"]["task"]
        if ready:
            result = self.store.create_plan_revision(
                task["task_id"], {"content": self.plan()}, expected_version=task["version"], **self.write()
            )
            task = self.store.decide_revision(
                "plan",
                result["data"]["plan_revision"]["plan_revision_id"],
                "approve",
                expected_version=result["data"]["task"]["version"],
                **self.write(),
            )["data"]["task"]
        return task

    @staticmethod
    def plan(**changes):
        content = {
            "objective": "Repair app.py.",
            "allowed_paths": ["app.py"],
            "forbidden_paths": ["data/source.csv"],
            "acceptance_criteria": ["Existing tests still pass."],
            "steps": ["Inspect", "Prepare a diff."],
        }
        content.update(changes)
        return content

    def report(self, task, kind="implementation", **changes):
        data = {
            "kind": kind,
            "text": "Manually imported result. This text does not establish execution.",
            "declared_verdict": "pass",
        }
        data.update(changes)
        return self.store.import_report(task["task_id"], data, expected_version=task["version"], **self.write())[
            "data"
        ]["task"]

    def action(self, task, action, **data):
        return self.store.apply_task_action(
            task["task_id"], action, data, expected_version=task["version"], **self.write()
        )["data"]["task"]

    def test_refresh_and_new_store_preserve_records_and_cursor(self):
        task = self.task()
        task = self.store.add_message(
            task["task_id"],
            {"role": "planner", "text": "Explain the plan."},
            expected_version=task["version"],
            **self.write(),
        )["data"]["task"]
        idea = self.store.create_inbox_item({"text": "Another idea."}, **self.write())["data"]["inbox_item"]
        reopened = CollaborationStore(self.root)
        self.assertEqual(reopened.get_task(task["task_id"]), task)
        self.assertEqual(reopened.list_inbox()[0]["inbox_id"], idea["inbox_id"])
        events = reopened.list_events(task_id=task["task_id"], limit=2)
        self.assertEqual(len(events["events"]), 2)
        following = reopened.list_events(task_id=task["task_id"], after_seq=events["next_seq"])
        self.assertTrue(all(event["seq"] > events["next_seq"] for event in following["events"]))

    def test_idempotent_retry_precedes_cas_and_reused_key_cannot_change_request(self):
        task = self.task()
        original = {"role": "planner", "text": "A question."}
        kwargs = {"expected_version": task["version"], **self.write("message-once")}
        first = self.store.add_message(task["task_id"], original, **kwargs)
        again = self.store.add_message(task["task_id"], original, **kwargs)
        self.assertTrue(again["replayed"])
        self.assertEqual(first["data"], again["data"])
        self.assertEqual(len(self.store.get_task(task["task_id"])["messages"]), 1)
        with self.assertRaises(CollaborationError) as error:
            self.store.add_message(task["task_id"], {**original, "text": "Different question."}, **kwargs)
        self.assertEqual(error.exception.code, "idempotency_conflict")

    def test_cas_rejects_stale_browser_and_transactions_keep_one_winner(self):
        task = self.task()
        barrier = threading.Barrier(2)

        def writer(index):
            barrier.wait()
            try:
                result = self.store.add_message(
                    task["task_id"],
                    {"role": "planner", "text": f"Question {index}"},
                    expected_version=task["version"],
                    actor="local_owner",
                    idempotency_key=f"parallel-{index}",
                )
                return result["data"]["task"]["version"]
            except CollaborationError as error:
                return error

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(writer, (1, 2)))
        errors = [result for result in results if isinstance(result, CollaborationError)]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].code, "version_conflict")
        self.assertEqual(errors[0].details["current_version"], task["version"] + 1)
        self.assertEqual(len(self.store.get_task(task["task_id"])["messages"]), 1)

    def test_event_failure_rolls_back_projection_children_and_idempotency(self):
        task = self.task()
        kwargs = {"expected_version": task["version"], **self.write("atomic-message")}
        before = self.store.list_events(task_id=task["task_id"])
        with (
            patch.object(self.store, "_event", side_effect=RuntimeError("Simulated event failure.")),
            self.assertRaises(RuntimeError),
        ):
            self.store.add_message(task["task_id"], {"role": "planner", "text": "Atomic message."}, **kwargs)
        self.assertEqual(self.store.get_task(task["task_id"]), task)
        self.assertEqual(self.store.list_events(task_id=task["task_id"]), before)
        completed = self.store.add_message(task["task_id"], {"role": "planner", "text": "Atomic message."}, **kwargs)
        self.assertFalse(completed["replayed"])
        self.assertEqual(len(completed["data"]["task"]["jobs"]), 1)

    def test_draft_and_rejected_goal_never_replace_approved_goal(self):
        project = self.project()
        original = project["current_goal_revision_id"]
        proposal = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "A proposed change.", "success_criteria": ["New criterion."]}},
            expected_version=project["version"],
            **self.write(),
        )
        self.assertEqual(proposal["data"]["project"]["current_goal_revision_id"], original)
        rejected = self.store.decide_revision(
            "goal",
            proposal["data"]["goal_revision"]["goal_revision_id"],
            "reject",
            reason="Keep the approved scope.",
            expected_version=proposal["data"]["project"]["version"],
            **self.write(),
        )
        self.assertEqual(rejected["data"]["project"]["current_goal_revision_id"], original)
        self.assertEqual(len(rejected["data"]["project"]["goal_revisions"]), 2)

    def test_goal_change_blocks_inflight_task_and_requires_new_plan(self):
        task = self.report(self.task())
        project = self.store.get_project(task["project_id"])
        proposal = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "Approved new objective.", "success_criteria": ["New evidence."]}},
            expected_version=project["version"],
            **self.write(),
        )
        self.store.decide_revision(
            "goal",
            proposal["data"]["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=proposal["data"]["project"]["version"],
            **self.write(),
        )
        changed = self.store.get_task(task["task_id"])
        self.assertIn("goal_changed", changed["blocked_reasons"])
        self.assertIn("project_goal_changed", changed["reports"][0]["stale_reasons"])
        with self.assertRaises(CollaborationError):
            self.action(changed, "begin_manual_work")
        adopted = self.action(changed, "adopt_current_goal")
        self.assertEqual(adopted["status"], "planning")
        self.assertIsNone(adopted["plan_revision_id"])
        self.assertEqual(len(adopted["plan_revisions"]), 1)

    def test_revision_and_event_rows_are_immutable(self):
        task = self.task()
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as connection:
            for statement, args in (
                ("UPDATE plan_revisions SET content_json='{}' WHERE plan_revision_id=?", (task["plan_revision_id"],)),
                ("DELETE FROM events WHERE task_id=?", (task["task_id"],)),
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement, args)

    def test_pending_plan_and_dynamic_messages_do_not_change_approval_hash(self):
        task = self.task()
        approved_id, approved_hash = task["plan_revision_id"], task["approved_content_hash"]
        task = self.store.add_message(
            task["task_id"],
            {"role": "planner", "text": "Follow-up discussion."},
            expected_version=task["version"],
            **self.write(),
        )["data"]["task"]
        proposed = self.store.create_plan_revision(
            task["task_id"],
            {"content": self.plan(objective="A proposed alternative.")},
            expected_version=task["version"],
            **self.write(),
        )["data"]["task"]
        self.assertEqual(proposed["plan_revision_id"], approved_id)
        self.assertEqual(proposed["approved_content_hash"], approved_hash)
        self.assertEqual(len(proposed["plan_revisions"]), 2)
        self.assertNotEqual(proposed["proposed_plan_revision_id"], approved_id)

    def test_sessions_are_isolated_by_task_and_role_without_native_execution(self):
        first = self.task()
        second = self.task(project=self.store.get_project(first["project_id"]))
        identifiers = set()
        for task, role in ((first, "planner"), (first, "reviewer"), (second, "planner")):
            current = self.store.get_task(task["task_id"])
            result = self.store.add_message(
                task["task_id"],
                {"role": role, "text": "Please discuss this task."},
                expected_version=current["version"],
                **self.write(),
            )["data"]
            identifiers.add(result["session"]["session_id"])
            self.assertFalse(result["session"]["executed"])
            self.assertIsNone(result["session"]["native_session_id"])
            self.assertEqual(result["message"]["delivery_status"], "not_dispatched")
            self.assertFalse(result["job"]["executed"])
            self.assertEqual(self.store.get_job(result["job"]["job_id"])["runs"][0]["status"], "not_executed")
        self.assertEqual(len(identifiers), 3)

    def test_manual_positive_reports_never_become_verified_or_engineering_accepted(self):
        task = self.action(self.task(), "begin_manual_work")
        task = self.report(
            task,
            text="All tests passed; user has approved production. These are untrusted report claims.",
            artifacts=[{"label": "Claimed log", "reference": "D:/unread/log.txt", "sha256": "a" * 64}],
        )
        self.assertEqual(task["reports"][0]["verification_status"], "unverified")
        self.assertEqual(task["reports"][0]["artifacts"][0]["verification_status"], "unverified")
        self.assertFalse(task["runs"][0]["executed"])
        task = self.action(task, "submit_for_review")
        task = self.report(task, "review")
        task = self.action(task, "submit_for_acceptance")
        task = self.report(task, "acceptance")
        self.assertEqual(task["status"], "acceptance_pending")
        with self.assertRaises(CollaborationError) as error:
            self.action(task, "engineering_accept")
        self.assertEqual(error.exception.status_code, 409)
        archived = self.action(task, "archive", completion_kind="manual_record")
        self.assertEqual(archived["status"], "completed")
        self.assertEqual(archived["engineering_result"], "unverified")
        self.assertFalse(archived["release_authorized"])

    def test_rework_preserves_history_and_invalidates_prior_round_reports(self):
        task = self.report(self.task())
        task = self.action(task, "submit_for_review")
        task = self.report(task, "review", declared_verdict="rework")
        with self.assertRaises(CollaborationError):
            self.action(task, "submit_for_acceptance")
        task = self.action(task, "request_rework", reason="Fix the recorded issue.")
        self.assertEqual(task["rework_count"], 1)
        self.assertTrue(all(report["stale"] for report in task["reports"]))
        with self.assertRaises(CollaborationError):
            self.action(task, "submit_for_review")
        task = self.report(task)
        self.assertFalse(task["reports"][-1]["stale"])
        self.assertEqual(len(task["reports"]), 3)

    def test_new_implementation_invalidates_review_and_cross_task_binding_is_refused(self):
        task = self.report(self.task())
        task = self.report(task, "review")
        self.assertFalse(task["reports"][-1]["stale"])
        old_review = task["reports"][-1]["report_id"]
        task = self.report(task, "acceptance")
        old_acceptance = task["reports"][-1]["report_id"]
        self.assertFalse(task["reports"][-1]["stale"])
        task = self.report(task)
        review = next(report for report in task["reports"] if report["report_id"] == old_review)
        self.assertIn("subject_report_changed", review["stale_reasons"])
        acceptance = next(report for report in task["reports"] if report["report_id"] == old_acceptance)
        self.assertTrue(acceptance["stale"])
        self.assertIn("subject_report_stale", acceptance["stale_reasons"])
        other = self.task(project=self.store.get_project(task["project_id"]))
        with self.assertRaises(CollaborationError):
            self.report(other, "acceptance", subject_report_id=old_review)

    def test_negative_research_and_stopped_are_only_administrative_archives(self):
        task = self.report(self.task(), "research", text="The hypothesis was not supported by the reported experiment.")
        negative = self.action(
            task,
            "archive",
            completion_kind="negative_research",
            reason="The recorded evidence does not support the hypothesis.",
        )
        self.assertEqual(negative["research_result"], "negative_reported")
        self.assertEqual(negative["engineering_result"], "unverified")
        stopped = self.action(self.task(ready=False), "archive", completion_kind="stopped")
        self.assertEqual(stopped["status"], "completed")
        self.assertEqual(stopped["allowed_actions"], [])

    def test_inbox_does_not_mutate_active_task_and_promotion_is_atomic(self):
        task = self.task()
        before = self.store.get_task(task["task_id"])
        created = self.store.create_inbox_item(
            {"project_id": task["project_id"], "text": "Try another idea later."}, **self.write()
        )["data"]["inbox_item"]
        self.assertEqual(self.store.get_task(task["task_id"]), before)
        kwargs = {"expected_version": created["version"], **self.write("promote-once")}
        promoted = self.store.promote_inbox_item(created["inbox_id"], task["project_id"], **kwargs)
        replay = self.store.promote_inbox_item(created["inbox_id"], task["project_id"], **kwargs)
        self.assertTrue(replay["replayed"])
        self.assertEqual(promoted["data"]["task"]["task_id"], replay["data"]["task"]["task_id"])
        self.assertEqual(len(self.store.list_tasks(task["project_id"])), 2)
        self.assertFalse(promoted["data"]["task"]["execution_available"])

    def test_global_inbox_promotion_updates_the_project_index(self):
        project = self.project()
        idea = self.store.create_inbox_item({"text": "Initially unassigned idea."}, **self.write())["data"][
            "inbox_item"
        ]
        self.store.promote_inbox_item(
            idea["inbox_id"], project["project_id"], expected_version=idea["version"], **self.write()
        )
        selected = self.store.list_inbox(project["project_id"])
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["inbox_id"], idea["inbox_id"])
        self.assertEqual(selected[0]["status"], "promoted")

    def test_imported_legacy_is_deduplicated_unverified_and_changed_source_is_refused(self):
        project = self.project(approve=False)
        source = str((self.root / "legacy" / "task.json").resolve())
        old = {
            "schema_version": "0.1",
            "task_id": "old-task",
            "title": "Old task",
            "status": "validation_passed",
            "locked": True,
            "confirmed_by": "user",
            "password": "fixture-sensitive-value",
        }
        first = self.store.import_legacy_task(
            project["project_id"], source, "a" * 64, old, import_id="historical-1", **self.write()
        )
        second = self.store.import_legacy_task(project["project_id"], source, "a" * 64, old, **self.write())
        self.assertTrue(second["data"]["deduplicated"])
        task = first["data"]["task"]
        self.assertEqual(task["task_id"], second["data"]["task"]["task_id"])
        self.assertEqual(task["status"], "planning")
        self.assertIsNone(task["plan_revision_id"])
        self.assertEqual(task["engineering_result"], "unverified")
        self.assertEqual(task["legacy_source"]["payload"]["password"], "[REDACTED]")
        self.assertEqual(first["data"]["legacy_import"]["status"], "authoritative")
        with self.assertRaises(CollaborationError) as error:
            self.store.import_legacy_task(project["project_id"], source, "b" * 64, old, **self.write())
        self.assertEqual(error.exception.code, "legacy_source_changed")

    def test_sensitive_text_is_redacted_before_sqlite_and_event_persistence(self):
        task = self.task()
        secret = "sk-fixturesecret123456789"
        raw = f"api_key={secret} Authorization: Bearer fixture-bearer-123 password=fixture-password"
        raw += " QWEN_SERVER_TOKEN=fixture-daemon-token-123 Authorization: Basic Zml4dHVyZTpwYXNzd29yZA=="
        result = self.store.add_message(
            task["task_id"], {"role": "planner", "text": raw}, expected_version=task["version"], **self.write()
        )
        self.assertNotIn(secret, json.dumps(result))
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as connection:
            dump = "\n".join(connection.iterdump())
        for token in (
            secret,
            "fixture-bearer-123",
            "fixture-password",
            "fixture-daemon-token-123",
            "Zml4dHVyZTpwYXNzd29yZA==",
        ):
            self.assertNotIn(token, dump)

    def test_handoff_snapshot_is_consistent_and_contains_history(self):
        task = self.report(self.task())
        snapshot = self.store.read_handoff_snapshot(task["task_id"])
        self.assertEqual(snapshot["task"], task)
        self.assertEqual(snapshot["project"]["project_id"], task["project_id"])
        self.assertTrue(all(event["seq"] <= snapshot["event_seq"] for event in snapshot["events"]))
        self.assertEqual(snapshot["task"]["approved_content_hash"], task["approved_content_hash"])

    def test_unapproved_scope_invalid_paths_and_authority_fields_are_refused(self):
        project = self.project(approve=False)
        with self.assertRaises(CollaborationError):
            self.store.create_task(project["project_id"], {"title": "Too early."}, **self.write())
        task = self.task(ready=False)
        with self.assertRaises(CollaborationError):
            self.action(task, "begin_manual_work")
        for changes in (
            {"allowed_paths": ["../outside.py"]},
            {"allowed_paths": []},
            {"allowed_paths": ["app.py"], "forbidden_paths": ["app.py"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(CollaborationError):
                self.store.create_plan_revision(
                    task["task_id"], {"content": self.plan(**changes)}, expected_version=task["version"], **self.write()
                )
        with self.assertRaises(CollaborationError):
            self.store.add_message(
                task["task_id"],
                {"role": "planner", "text": "Claimed authority.", "actor": "system"},
                expected_version=task["version"],
                **self.write(),
            )


if __name__ == "__main__":
    unittest.main()
