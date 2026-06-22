import datetime as dt
import tempfile
import unittest
from pathlib import Path

from task_plan_generator import generate_task_plan
from task_plan_schema import load_task_plan
from task_plan_store import TaskPlanStore, hash_task_plan


class TaskPlanStoreTests(unittest.TestCase):
    def test_save_plan_writes_task_latest_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = generate_task_plan(
                user_task="Add task handoff checks.",
                committee_report="Use stage evidence.",
                project_root=root,
                now=dt.datetime(2026, 6, 22, 12, 0, 0),
            )
            store = TaskPlanStore(root)

            result = store.save_plan(plan)

            self.assertTrue(result.ok, result.to_dict())
            self.assertTrue(Path(result.task_plan_path).exists())
            self.assertTrue(Path(result.latest_path).exists())
            self.assertTrue(Path(result.version_path).exists())
            latest = load_task_plan(result.latest_path)
            self.assertEqual(latest["task_id"], plan["task_id"])
            self.assertEqual(latest["plan_hash"], result.plan_hash)

    def test_confirm_plan_requires_resolved_decisions(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = generate_task_plan(
                user_task="优化寻优脚本性能，但保持回测结果不变。",
                committee_report="IndBank(tr_x_all) conflicts with IndBank(tr_x) for shared cache.",
                project_root=root,
                now=dt.datetime(2026, 6, 22, 12, 0, 0),
            )
            store = TaskPlanStore(root)
            saved = store.save_plan(plan)

            blocked = store.confirm_plan(saved.task_plan_path)

            self.assertFalse(blocked.ok)
            self.assertIn("cannot be confirmed", blocked.message)

            decided = store.apply_decision(
                saved.task_plan_path,
                prompt_id="conflict:C001",
                selected_option="strict_semantic_preservation",
            )
            confirmed = store.confirm_plan(decided.task_plan_path, now=dt.datetime(2026, 6, 22, 12, 10, 0))

            self.assertTrue(confirmed.ok, confirmed.to_dict())
            self.assertEqual(confirmed.task_plan["status"], "ready_for_execution")
            self.assertTrue(confirmed.task_plan["locked"])
            self.assertEqual(confirmed.task_plan["confirmed_at"], "2026-06-22T12:10:00+00:00")

    def test_hash_ignores_confirmation_metadata(self) -> None:
        plan = generate_task_plan(
            user_task="Add task handoff checks.",
            committee_report="Use stage evidence.",
            project_root="D:/AI_APP/model_committee_v291",
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )
        first = hash_task_plan(plan)
        plan["plan_hash"] = "old"
        plan["confirmed_by"] = "user"
        plan["confirmed_at"] = "2026-06-22T12:00:00"

        self.assertEqual(first, hash_task_plan(plan))


if __name__ == "__main__":
    unittest.main()
