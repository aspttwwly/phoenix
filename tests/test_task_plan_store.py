import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path

from task_plan_generator import generate_task_plan
from task_plan_schema import load_task_plan
from task_plan_store import TaskPlanReadError, TaskPlanStore, hash_task_plan


class TaskPlanStoreTests(unittest.TestCase):
    def _save_plan(self, store: TaskPlanStore, task_id: str = "TASK-read"):
        plan = generate_task_plan(
            user_task="Add task handoff checks.",
            committee_report="Use stage evidence.",
            project_root=store.project_root,
            now=dt.datetime(2026, 6, 22, 12, 0, 0),
        )
        plan["task_id"] = task_id
        result = store.save_plan(plan)
        self.assertTrue(result.ok, result.to_dict())
        return result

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

    def test_empty_store_lists_without_creating_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)

            self.assertEqual(store.list_latest(), [])
            self.assertFalse(store.root.exists())
            with self.assertRaises(FileNotFoundError):
                store.load("TASK-missing")

    def test_load_reads_the_snapshot_written_under_project_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            saved = self._save_plan(store)

            self.assertEqual(store.load("TASK-read"), saved.task_plan)
            self.assertEqual(Path(saved.task_plan_path), Path(temp_dir) / "task_plans/TASK-read/task_plan.json")

    def test_list_latest_sorts_limits_and_omits_versions_and_global_latest(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            older = self._save_plan(store, "TASK-older")
            newer = self._save_plan(store, "TASK-newer")
            self._save_plan(store, "TASK-newer")
            os.utime(older.task_plan_path, ns=(1_000_000_000, 1_000_000_000))
            os.utime(newer.task_plan_path, ns=(2_000_000_000, 2_000_000_000))

            self.assertEqual([item["task_id"] for item in store.list_latest()], ["TASK-newer", "TASK-older"])
            self.assertEqual([item["task_id"] for item in store.list_latest(1)], ["TASK-newer"])

    def test_invalid_list_limits_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            for limit in (0, -1, 101, True, "20"):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    store.list_latest(limit)

    def test_load_rejects_path_like_and_ambiguous_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            for task_id in ("", ".", "..", "../outside", "..\\outside", "D:\\outside", "TASK/name", "CON", "TASK."):
                with self.subTest(task_id=task_id), self.assertRaises(ValueError):
                    store.load(task_id)

    def test_save_rejects_dot_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            saved = self._save_plan(store)
            for task_id in (".", ".."):
                plan = dict(saved.task_plan, task_id=task_id)
                with self.subTest(task_id=task_id):
                    result = store.save_plan(plan)
                    self.assertFalse(result.ok)
                    self.assertIn("path is invalid", result.message)
            self.assertFalse((Path(temp_dir) / "task_plan.json").exists())

    def test_corrupt_snapshot_is_an_explicit_error_for_load_and_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            saved = self._save_plan(store)
            for content in ("not valid JSON", "[]", '{"task_id": "TASK-somewhere-else"}'):
                Path(saved.task_plan_path).write_text(content, encoding="utf-8")
                with self.subTest(content=content):
                    with self.assertRaises(TaskPlanReadError):
                        store.load("TASK-read")
                    with self.assertRaises(TaskPlanReadError):
                        store.list_latest()

    def test_snapshot_link_cannot_escape_the_store(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TaskPlanStore(temp_dir)
            saved = self._save_plan(store)
            outside = Path(temp_dir) / "outside.json"
            outside.write_text(json.dumps(saved.task_plan), encoding="utf-8")
            task_path = Path(saved.task_plan_path)
            task_path.unlink()
            try:
                task_path.symlink_to(outside)
            except OSError as exc:
                self.skipTest(f"Creating symlinks is unavailable: {exc}")

            with self.assertRaises(ValueError):
                store.load("TASK-read")
            with self.assertRaises(TaskPlanReadError):
                store.list_latest()
            result = store.save_plan(saved.task_plan)
            self.assertFalse(result.ok)
            self.assertEqual(json.loads(outside.read_text(encoding="utf-8")), saved.task_plan)


if __name__ == "__main__":
    unittest.main()
