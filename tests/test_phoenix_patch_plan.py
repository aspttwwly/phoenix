import json
import tempfile
import unittest
from pathlib import Path

from phoenix_autopilot import PhoenixAutopilot
from phoenix_patch_plan import PhoenixPatchPlanStore


def sample_config():
    return {
        "settings": {},
        "providers": {
            "ollama_local": {
                "type": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "local": True,
            },
        },
        "roles": {
            "planner": {"name": "Planner", "prompt": "Plan."},
        },
        "models": {
            "local_reasoner": {
                "provider": "ollama_local",
                "model": "qwen3:30b",
                "roles": ["planner"],
            },
        },
    }


class PhoenixPatchPlanStoreTests(unittest.TestCase):
    def test_work_order_filters_private_and_runtime_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)

            work_order = store.build_work_order(
                target_version="v1.6",
                active_stage="v1.6",
                editable_paths=[
                    "model_committee_gui.py",
                    "committee_config.json",
                    "runs/runtime_report.md",
                ],
                requirement="Prepare a small patch.",
            )

        self.assertEqual(work_order["status"], "planned")
        self.assertEqual(work_order["editable_paths"], ["model_committee_gui.py"])
        rejected = "\n".join(item["path"] for item in work_order["rejected_paths"])
        self.assertIn("committee_config.json", rejected)
        self.assertIn("runs/runtime_report.md", rejected)

    def test_write_work_order_creates_json_markdown_and_latest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            work_order = store.build_work_order(
                target_version="v1.6",
                active_stage="v1.6",
                editable_paths=["phoenix_autopilot.py"],
                requirement="Create work order.",
            )

            paths = store.write_work_order(work_order)

            self.assertTrue(Path(paths["json_path"]).exists())
            self.assertTrue(Path(paths["summary_path"]).exists())
            self.assertTrue(Path(paths["latest_json_path"]).exists())
            self.assertIn("Phoenix Patch Work Order", Path(paths["summary_path"]).read_text(encoding="utf-8"))
            self.assertEqual(
                json.loads(Path(paths["json_path"]).read_text(encoding="utf-8"))["schema"],
                "phoenix_patch_work_order_v1",
            )

    def test_read_latest_work_order_returns_schema_checked_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            work_order = store.build_work_order(
                target_version="v1.7",
                active_stage="v1.7",
                editable_paths=["model_committee_gui.py"],
                requirement="Drive Patch Lab from a work order.",
            )
            store.write_work_order(work_order)

            loaded = store.read_latest_work_order()

            self.assertEqual(loaded["schema"], "phoenix_patch_work_order_v1")
            self.assertEqual(loaded["work_order_id"], work_order["work_order_id"])

    def test_patch_lab_inputs_convert_work_order_to_gui_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            work_order = store.build_work_order(
                target_version="v1.7",
                active_stage="v1.7",
                editable_paths=["model_committee_gui.py"],
                requirement="Create a direct work-order-to-patch flow.",
            )
            work_order["acceptance_criteria"] = ["Patch Lab can load the latest Work Order."]

            inputs = store.patch_lab_inputs(work_order)

            self.assertEqual(inputs["allowed_root"], str(root.resolve()))
            self.assertEqual(inputs["editable_paths"], ["model_committee_gui.py"])
            self.assertEqual(inputs["target_files"], [str((root / "model_committee_gui.py").resolve())])
            self.assertIn("Patch Work Order", inputs["requirement"])
            self.assertIn("Patch Lab can load", inputs["requirement"])

    def test_patch_lab_inputs_rejects_work_order_without_safe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PhoenixPatchPlanStore(Path(tmp))
            work_order = store.build_work_order(
                target_version="v1.7",
                active_stage="v1.7",
                editable_paths=["committee_config.json"],
                requirement="This should be blocked.",
            )

            with self.assertRaisesRegex(ValueError, "no safe editable paths"):
                store.patch_lab_inputs(work_order)

    def test_build_repair_work_order_from_verification_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            original = store.build_work_order(
                target_version="v1.9",
                active_stage="v1.9",
                editable_paths=["model_committee_gui.py"],
                requirement="Implement repair loop.",
            )
            failure_sample = {
                "schema": "phoenix_verification_failure_v1",
                "requirement": original["requirement"],
                "touched_files": ["model_committee_gui.py", "committee_config.json"],
                "failure_files": {"failure_path": str(root / "patch_sessions" / "x" / "verification_failure.json")},
                "verify_result": {
                    "ok": False,
                    "command": "python -m py_compile <touched .py files>",
                    "stdout": "",
                    "stderr": "SyntaxError: invalid syntax",
                },
            }

            repair = store.build_repair_work_order_from_failure(
                original_work_order=original,
                failure_sample=failure_sample,
            )
            inputs = store.patch_lab_inputs(repair)

            self.assertEqual(repair["source"], "verification_failure_repair")
            self.assertEqual(repair["parent_work_order_id"], original["work_order_id"])
            self.assertEqual(repair["editable_paths"], ["model_committee_gui.py"])
            self.assertEqual(repair["status"], "planned")
            self.assertIn("SyntaxError", repair["repair_context"]["failure_stderr"])
            self.assertIn("Repair context", inputs["requirement"])
            rejected = "\n".join(item["path"] for item in repair["rejected_paths"])
            self.assertIn("committee_config.json", rejected)

    def test_work_order_queue_records_status_blockers_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            first = store.build_work_order(
                target_version="v2.4",
                active_stage="v2.4",
                editable_paths=["phoenix_autopilot.py"],
                requirement="First queued task.",
            )
            second = store.build_work_order(
                target_version="v2.4",
                active_stage="v2.4",
                editable_paths=["committee_config.json"],
                requirement="Blocked queued task.",
            )

            queue = store.build_work_order_queue([first, second], title="v2.4 queue")
            paths = store.write_work_order_queue(queue)
            loaded = store.read_latest_work_order_queue()
            markdown = Path(paths["summary_path"]).read_text(encoding="utf-8")

        self.assertEqual(loaded["schema"], "phoenix_work_order_queue_v1")
        self.assertEqual(loaded["status"], "blocked")
        self.assertEqual(len(loaded["items"]), 2)
        self.assertEqual(loaded["items"][0]["status"], "queued")
        self.assertEqual(loaded["items"][1]["status"], "blocked")
        self.assertEqual(loaded["items"][0]["attempts"], 0)
        self.assertEqual(loaded["items"][0]["retry_count"], 0)
        self.assertTrue(loaded["items"][0]["evidence_chain"])
        self.assertIn("Phoenix Work Order Queue", markdown)
        self.assertIn("Blocked queued task", json.dumps(loaded, ensure_ascii=False))

    def test_work_order_queue_dossier_summarizes_readiness_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            first = store.build_work_order(
                target_version="v2.8",
                active_stage="v2.8",
                editable_paths=["phoenix_autopilot.py"],
                requirement="First task completed.",
            )
            second = store.build_work_order(
                target_version="v2.8",
                active_stage="v2.8",
                editable_paths=["model_committee_gui.py"],
                requirement="Second task blocked.",
            )
            queue = store.build_work_order_queue([first, second], title="v2.8 queue")
            queue["items"][0]["status"] = "completed"
            queue["items"][0]["memory_summary"] = "Research Memory project=p records=2 errors=0"
            queue["items"][0]["evidence_chain"].append({"kind": "patch_loop", "summary": "verified"})
            queue["items"][1]["status"] = "semantic_review_blocked"
            queue["items"][1]["blockers"] = ["Needs semantic approval."]
            queue["items"][1]["eval_regression_summary"] = "ok=False passed=0 failed=1 inconclusive=0"

            dossier = store.build_work_order_queue_dossier(queue, target_version="v2.8")
            paths = store.write_work_order_queue_dossier(dossier)
            latest_exists = Path(paths["latest_json_path"]).exists()
            markdown = Path(paths["summary_path"]).read_text(encoding="utf-8")

        self.assertEqual(dossier["schema"], "phoenix_work_order_queue_dossier_v1")
        self.assertEqual(dossier["readiness"], "blocked")
        self.assertEqual(dossier["counts"]["completed"], 1)
        self.assertEqual(dossier["counts"]["blocked"], 1)
        self.assertEqual(dossier["completion_percent"], 50.0)
        self.assertEqual(dossier["failed_eval_tasks"], [second["work_order_id"]])
        self.assertGreaterEqual(dossier["evidence_count"], 3)
        self.assertTrue(latest_exists)
        self.assertIn("Phoenix Work Order Queue Dossier", markdown)
        self.assertIn("Retry or skip blocked task", "\n".join(dossier["recommended_actions"]))


class PhoenixAutopilotPatchWorkOrderTests(unittest.TestCase):
    def test_autopilot_creates_patch_work_order_and_stage_plan_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "active_stage": "v1.6",
                    "target_version": "v1.6",
                    "stage_plan_id": "v1.6-autonomous-rd-loop",
                    "patch_work_order_files": ["phoenix_autopilot.py", "deepseek_api_key.txt"],
                },
            )

            result = autopilot.create_patch_work_order("Connect Autopilot to Patch Lab.")

            self.assertEqual(result["status"], "planned")
            self.assertTrue(Path(result["paths"]["json_path"]).exists())
            self.assertEqual(result["work_order"]["editable_paths"], ["phoenix_autopilot.py"])
            progress = autopilot.stage_plan_store.read_records("v1.6-autonomous-rd-loop", "progress")
            self.assertTrue(any(item.get("event_type") == "patch_work_order_created" for item in progress))

    def test_autopilot_runs_work_order_queue_until_blocked(self) -> None:
        class QueueAutopilot(PhoenixAutopilot):
            def __init__(self, *args, statuses: list[str], **kwargs):
                super().__init__(*args, **kwargs)
                self.statuses = list(statuses)
                self.seen_work_orders: list[str] = []

            def run_patch_repair_loop(self, proposal_diff: str = "", semantic_review=None):
                work_order = self.patch_plan_store.read_latest_work_order()
                self.seen_work_orders.append(work_order["work_order_id"])
                status = self.statuses.pop(0)
                return {
                    "schema": "phoenix_autopilot_patch_loop_v1",
                    "loop_id": f"loop-{len(self.seen_work_orders)}",
                    "status": status,
                    "records": {
                        "json_path": str(self.root / f"loop-{len(self.seen_work_orders)}.json"),
                        "summary_path": str(self.root / f"loop-{len(self.seen_work_orders)}.md"),
                    },
                    "blockers": [] if status == "verified" else ["simulated blocker"],
                    "next_action": "done" if status == "verified" else "fix blocker",
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            first = store.build_work_order(
                target_version="v2.4",
                active_stage="v2.4",
                editable_paths=["phoenix_autopilot.py"],
                requirement="First queued task.",
            )
            second = store.build_work_order(
                target_version="v2.4",
                active_stage="v2.4",
                editable_paths=["model_committee_gui.py"],
                requirement="Second queued task.",
            )
            autopilot = QueueAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"auto_stage_plan": False},
                statuses=["verified", "semantic_review_blocked"],
            )
            queue = store.build_work_order_queue([first, second], title="v2.4 queue")

            result = autopilot.run_work_order_queue(queue)
            loaded = autopilot.patch_plan_store.read_latest_work_order_queue()
            dossier_exists = Path(result["dossier_paths"]["json_path"]).exists()

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["dossier"]["readiness"], "blocked")
        self.assertTrue(dossier_exists)
        self.assertEqual(result["executed"], 2)
        self.assertEqual(loaded["items"][0]["status"], "completed")
        self.assertEqual(loaded["items"][1]["status"], "semantic_review_blocked")
        self.assertEqual(loaded["items"][1]["blockers"], ["simulated blocker"])
        self.assertEqual(loaded["items"][0]["attempts"], 1)
        self.assertEqual(loaded["items"][1]["attempts"], 1)
        self.assertGreaterEqual(len(loaded["items"][0]["evidence_chain"]), 4)
        self.assertGreaterEqual(len(loaded["items"][1]["evidence_chain"]), 4)
        self.assertEqual(autopilot.seen_work_orders, [first["work_order_id"], second["work_order_id"]])

    def test_work_order_queue_retry_blocked_task_then_resume(self) -> None:
        class QueueAutopilot(PhoenixAutopilot):
            def __init__(self, *args, statuses: list[str], **kwargs):
                super().__init__(*args, **kwargs)
                self.statuses = list(statuses)
                self.seen_work_orders: list[str] = []

            def run_patch_repair_loop(self, proposal_diff: str = "", semantic_review=None):
                work_order = self.patch_plan_store.read_latest_work_order()
                self.seen_work_orders.append(work_order["work_order_id"])
                status = self.statuses.pop(0)
                return {
                    "schema": "phoenix_autopilot_patch_loop_v1",
                    "loop_id": f"loop-{len(self.seen_work_orders)}",
                    "status": status,
                    "records": {
                        "json_path": str(self.root / f"loop-{len(self.seen_work_orders)}.json"),
                        "summary_path": str(self.root / f"loop-{len(self.seen_work_orders)}.md"),
                    },
                    "blockers": [] if status == "verified" else ["needs another try"],
                    "next_action": "done" if status == "verified" else "retry after repair",
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            work_order = store.build_work_order(
                target_version="v2.7",
                active_stage="v2.7",
                editable_paths=["phoenix_autopilot.py"],
                requirement="Retry blocked task.",
            )
            autopilot = QueueAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"auto_stage_plan": False},
                statuses=["semantic_review_blocked", "verified"],
            )
            queue = store.build_work_order_queue([work_order], title="v2.7 queue")

            first = autopilot.run_work_order_queue(queue)
            retry = autopilot.retry_work_order_queue_task(reason="Fix is ready.")
            resumed = autopilot.resume_work_order_queue()
            loaded = autopilot.patch_plan_store.read_latest_work_order_queue()

        self.assertEqual(first["status"], "blocked")
        self.assertEqual(retry["task"]["status"], "retry_ready")
        self.assertEqual(loaded["status"], "completed")
        self.assertEqual(loaded["items"][0]["status"], "completed")
        self.assertEqual(loaded["items"][0]["attempts"], 2)
        self.assertEqual(loaded["items"][0]["retry_count"], 1)
        self.assertEqual(autopilot.seen_work_orders, [work_order["work_order_id"], work_order["work_order_id"]])
        self.assertIn("All queued Work Orders", resumed["next_action"])

    def test_work_order_queue_skip_blocked_task_allows_later_resume(self) -> None:
        class QueueAutopilot(PhoenixAutopilot):
            def __init__(self, *args, statuses: list[str], **kwargs):
                super().__init__(*args, **kwargs)
                self.statuses = list(statuses)
                self.seen_work_orders: list[str] = []

            def run_patch_repair_loop(self, proposal_diff: str = "", semantic_review=None):
                work_order = self.patch_plan_store.read_latest_work_order()
                self.seen_work_orders.append(work_order["work_order_id"])
                status = self.statuses.pop(0)
                return {
                    "schema": "phoenix_autopilot_patch_loop_v1",
                    "loop_id": f"loop-{len(self.seen_work_orders)}",
                    "status": status,
                    "records": {
                        "json_path": str(self.root / f"loop-{len(self.seen_work_orders)}.json"),
                        "summary_path": str(self.root / f"loop-{len(self.seen_work_orders)}.md"),
                    },
                    "blockers": [] if status == "verified" else ["blocked by scope"],
                    "next_action": "done" if status == "verified" else "skip or retry",
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PhoenixPatchPlanStore(root)
            first = store.build_work_order(
                target_version="v2.7",
                active_stage="v2.7",
                editable_paths=["phoenix_autopilot.py"],
                requirement="First task blocks.",
            )
            second = store.build_work_order(
                target_version="v2.7",
                active_stage="v2.7",
                editable_paths=["model_committee_gui.py"],
                requirement="Second task can continue.",
            )
            autopilot = QueueAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"auto_stage_plan": False},
                statuses=["semantic_review_blocked", "verified"],
            )
            queue = store.build_work_order_queue([first, second], title="v2.7 queue")

            blocked = autopilot.run_work_order_queue(queue)
            still_blocked = autopilot.resume_work_order_queue()
            skipped = autopilot.skip_work_order_queue_task(reason="Defer unsafe scope.")
            resumed = autopilot.resume_work_order_queue()
            loaded = autopilot.patch_plan_store.read_latest_work_order_queue()

        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(still_blocked["status"], "blocked")
        self.assertEqual(still_blocked["executed"], 0)
        self.assertEqual(skipped["task"]["status"], "skipped")
        self.assertEqual(skipped["status"], "paused")
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual(loaded["items"][0]["status"], "skipped")
        self.assertEqual(loaded["items"][0]["skip_reason"], "Defer unsafe scope.")
        self.assertEqual(loaded["items"][1]["status"], "completed")
        self.assertEqual(autopilot.seen_work_orders, [first["work_order_id"], second["work_order_id"]])


if __name__ == "__main__":
    unittest.main()
