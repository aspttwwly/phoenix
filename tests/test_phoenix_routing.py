import json
import tempfile
import unittest
from pathlib import Path

from model_committee import CommitteeRunner
from phoenix_routing import build_model_profile, explain_model_selection, infer_task_requirements


def sample_config():
    return {
        "settings": {
            "orchestrator_model": "",
            "synthesizer_model": "",
            "max_workers": 1,
            "max_file_chars": 200000,
            "max_total_context_chars": 300000,
            "max_context_files": 80,
        },
        "providers": {
            "ollama_local": {
                "type": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "local": True,
                "modalities": ["text"],
                "cost_posture": "local/no direct API cost",
            },
            "deepseek_main": {
                "type": "openai_compatible",
                "base_url": "https://api.deepseek.com",
                "local": False,
                "modalities": ["text"],
                "capabilities": ["reasoning", "code"],
                "cost_posture": "remote/API cost possible",
            },
        },
        "roles": {
            "planner": {"name": "Planner", "prompt": "Plan."},
            "code_reviewer": {"name": "Code Reviewer", "prompt": "Review code."},
            "model_evaluator": {"name": "Model Evaluator", "prompt": "Evaluate."},
        },
        "models": {
            "qwen_text": {
                "provider": "ollama_local",
                "model": "qwen3:30b",
                "roles": ["planner"],
                "tags": ["reasoning"],
                "max_tokens": 2048,
            },
            "qwen_vision": {
                "provider": "ollama_local",
                "model": "qwen3-vl:30b",
                "roles": ["model_evaluator"],
                "tags": ["vision", "reasoning"],
                "context_limit": 128000,
                "max_tokens": 4096,
            },
            "deepseek_code": {
                "provider": "deepseek_main",
                "model": "deepseek-v4-pro",
                "roles": ["code_reviewer"],
                "tags": ["code_logic"],
                "max_tokens": 4096,
            },
        },
    }


class PhoenixRoutingTests(unittest.TestCase):
    def test_profile_infers_vision_modality_from_model_name_and_tags(self):
        profile = build_model_profile(sample_config(), "qwen_vision")

        self.assertIn("image", profile.modalities)
        self.assertIn("vision", profile.capabilities)
        self.assertEqual(profile.context_limit, 128000)

    def test_task_requirements_detect_image_and_code_work(self):
        requirements = infer_task_requirements(
            "请解析这张截图，并检查脚本 bug",
            mode="debug",
            attachments=[{"kind": "image", "path": "screen.png"}],
        )

        self.assertIn("image", requirements.required_modalities)
        self.assertIn("vision", requirements.desired_capabilities)
        self.assertIn("code", requirements.desired_capabilities)
        self.assertIn("debugging", requirements.desired_capabilities)

    def test_selection_explains_missing_modality_and_remote_cost(self):
        explanations = explain_model_selection(
            sample_config(),
            ["qwen_text", "qwen_vision", "deepseek_code"],
            task="请解析图片并审查脚本 bug",
            mode="debug",
            attachments=[{"kind": "image", "path": "screen.png"}],
        )
        by_alias = {item.alias: item for item in explanations}

        self.assertIn("image", by_alias["qwen_text"].missing_requirements)
        self.assertIn("vision", by_alias["qwen_vision"].matched_capabilities)
        self.assertTrue(any("Remote" in warning for warning in by_alias["deepseek_code"].warnings))

    def test_committee_dry_run_writes_routing_to_report_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run"
            runner = CommitteeRunner(sample_config())
            payload = runner.run(
                task="请审查脚本 bug 并给出修复建议",
                mode="debug",
                model_aliases=["qwen_text", "deepseek_code"],
                out_dir=out_dir,
                dry_run=True,
            )

            report = Path(payload["report_path"]).read_text(encoding="utf-8")
            committee = json.loads((out_dir / "committee.json").read_text(encoding="utf-8"))

        self.assertIn("## Routing Decision", report)
        self.assertIn("deepseek_code", report)
        self.assertEqual(len(committee["routing"]), 2)
        self.assertIn("matched_capabilities", committee["routing"][0])


if __name__ == "__main__":
    unittest.main()
