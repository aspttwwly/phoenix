import unittest

from collaboration.handoff import build_handoff
from collaboration.redaction import redact


class FakeStore:
    def get_task(self, task_id):
        return {
            "task_id": task_id, "project_id": "project", "title": "Handoff fixture",
            "version": 7, "status": "review_pending", "engineering_result": "unverified",
            "goal_revision": {"id": "goal-v1"}, "plan_revision": {"id": "plan-v2"},
            "blocked_reasons": [], "sessions": [{"role": "reviewer", "native_session_id": None}],
            "messages": [{"text": "Authorization: Bearer fixture-secret-value"}],
            "reports": [{"text": 'api_key="do-not-export-this"'}],
            "jobs": [{"executed": False}], "runs": [{"executed": False}],
        }

    def get_project(self, _project_id):
        return {"project_id": "project", "version": 4, "approved_goal": {"objective": "Keep the goal fixed."}}

    def list_events(self, **_kwargs):
        return [{"seq": 15, "event_type": "report.imported"}]


class CollaborationHandoffTests(unittest.TestCase):
    def test_export_uses_one_authoritative_snapshot(self):
        fixed = FakeStore()
        snapshot = {
            "task": fixed.get_task("task"), "project": fixed.get_project("project"),
            "events": fixed.list_events(), "event_seq": 18,
        }
        class SnapshotStore:
            def read_handoff_snapshot(self, task_id):
                return snapshot
        result = build_handoff(SnapshotStore(), "task")
        self.assertEqual(result["event_seq"], 18)

    def test_export_is_versioned_read_only_and_does_not_promote_manual_evidence(self):
        result = build_handoff(FakeStore(), "task")
        self.assertFalse(result["authoritative"])
        self.assertEqual(result["task_version"], 7)
        self.assertEqual(result["event_seq"], 15)
        self.assertEqual(result["task"]["engineering_result"], "unverified")
        self.assertEqual(len(result["snapshot_sha256"]), 64)
        self.assertIn("review_pending", result["markdown"])
        self.assertIn("plan-v2", result["markdown"])
        self.assertNotIn("fixture-secret-value", str(result))
        self.assertNotIn("do-not-export-this", str(result))

    def test_redaction_covers_credentials_before_persistence(self):
        values = [
            "Authorization: Bearer aaa.bbb.ccc",
            'DEEPSEEK_API_KEY="sensitive-value"',
            "password='sensitive-value'",
            '{"api_key": "sensitive-value"}',
            "api_key=sensitive-value",
            "QWEN_SERVER_TOKEN=sensitive-value",
            "Authorization: Basic sensitive-value",
            {"OPENAI_API_KEY": "sensitive-value", "nested": [{"text": "Bearer sensitive-value"}]},
        ]
        for value in values:
            with self.subTest(value=value):
                result = str(redact(value))
                self.assertNotIn("sensitive-value", result)
                self.assertNotIn("aaa.bbb.ccc", result)

    def test_archived_handoff_does_not_instruct_resuming_completed_task(self):
        class ArchivedStore(FakeStore):
            def get_task(self, task_id):
                task = super().get_task(task_id)
                task.update(status="completed", blocked_reasons=["Engineering evidence is unverified."])
                return task

        result = build_handoff(ArchivedStore(), "task")
        self.assertIn("保留归档", result["next_step"])
        self.assertNotIn("先处理阻塞", result["next_step"])
        self.assertTrue(result["generated_at"].endswith("+08:00"))

    def test_discussion_export_keeps_p2_state_and_engineering_unverified(self):
        fixed = FakeStore()
        class DiscussionStore:
            def read_handoff_snapshot(self, task_id):
                return {
                    "task": fixed.get_task(task_id), "project": fixed.get_project("project"),
                    "events": [], "event_seq": 18,
                    "conversation": {"sessions": [{"native_session_id": "native-fixture"}],
                                     "messages": [{"text": "Authorization: Bearer sensitive-value"}],
                                     "jobs": [{"status": "dispatch_unknown"}]},
                }
        result = build_handoff(DiscussionStore(), "task")
        self.assertEqual(result["workflow_mode"], "discussion_only")
        self.assertIn("native-fixture", result["markdown"])
        self.assertIn("dispatch_unknown", result["markdown"])
        self.assertNotIn("sensitive-value", str(result))
        self.assertEqual(result["task"]["engineering_result"], "unverified")


if __name__ == "__main__":
    unittest.main()
