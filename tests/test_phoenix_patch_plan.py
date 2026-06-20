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
            self.assertEqual(json.loads(Path(paths["json_path"]).read_text(encoding="utf-8"))["schema"], "phoenix_patch_work_order_v1")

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


if __name__ == "__main__":
    unittest.main()
