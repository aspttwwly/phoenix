import tempfile
import unittest
from pathlib import Path

from phoenix_autopilot import AutopilotRecord, PhoenixAutopilot


def sample_config():
    return {
        "settings": {},
        "providers": {
            "deepseek_main": {
                "type": "openai_compatible",
                "base_url": "https://api.deepseek.com",
                "local": False,
            },
            "deepseek_proxy_do_not_use": {
                "type": "openai_compatible",
                "base_url": "https://proxy.example/deepseek-compatible",
                "local": False,
            },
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
            "deepseek_v4_pro_remote": {
                "provider": "deepseek_main",
                "model": "deepseek-v4-pro",
                "roles": ["planner"],
            },
            "local_reasoner": {
                "provider": "ollama_local",
                "model": "qwen3:30b",
                "roles": ["planner"],
            },
        },
    }


class PhoenixAutopilotTests(unittest.TestCase):
    def test_deepseek_key_file_targets_explicit_provider_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_file = root / "deepseek_api_key.txt"
            key_file.write_text("temporary-test-key", encoding="utf-8")
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {
                    "deepseek_key_file": "deepseek_api_key.txt",
                    "deepseek_provider_ids": ["deepseek_main"],
                },
            )

            effective = autopilot._config_with_deepseek_key_file()

        self.assertEqual(effective["providers"]["deepseek_main"]["api_key_file"], str(key_file))
        self.assertNotIn("api_key_file", effective["providers"]["deepseek_proxy_do_not_use"])

    def test_dry_run_missing_deepseek_needs_attention_not_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"require_deepseek": True},
            )

            decision = autopilot._decision(
                verification=[{"ok": True}],
                committee={"ok": True, "deepseek_ok": False, "dry_run": True},
            )

        self.assertEqual(decision["status"], "NEEDS_ATTENTION")
        self.assertIn("live DeepSeek", decision["summary"])

    def test_live_missing_deepseek_still_blocks_when_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"require_deepseek": True},
            )

            decision = autopilot._decision(
                verification=[{"ok": True}],
                committee={"ok": True, "deepseek_ok": False, "dry_run": False},
            )

        self.assertEqual(decision["status"], "BLOCKED")

    def test_selected_models_use_explicit_deepseek_provider_ids(self):
        config = sample_config()
        config["models"]["deepseek_proxy_alias"] = {
            "provider": "deepseek_proxy_do_not_use",
            "model": "deepseek-compatible-proxy",
            "roles": ["planner"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                config,
                Path(tmp) / "committee_config.json",
                {"deepseek_provider_ids": ["deepseek_main"]},
            )

            selected = autopilot._selected_models()

        self.assertIn("deepseek_v4_pro_remote", selected)
        self.assertIn("local_reasoner", selected)
        self.assertNotIn("deepseek_proxy_alias", selected)

    def test_invalid_verification_command_reports_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            autopilot = PhoenixAutopilot(
                Path(tmp),
                sample_config(),
                Path(tmp) / "committee_config.json",
                {"verification_commands": [123]},
            )

            checks = autopilot._run_verification()

        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["ok"])
        self.assertIn("Invalid verification command type", checks[0]["stderr"])

    def test_autopilot_records_cycle_in_stage_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autopilot = PhoenixAutopilot(
                root,
                sample_config(),
                root / "committee_config.json",
                {"stage_plan_id": "test-v1-plan"},
            )
            plan = autopilot._ensure_stage_plan("v1.0", "v1.0")
            records = AutopilotRecord(
                cycle_id="autopilot_test",
                stage="v1.0",
                target_version="v1.0",
                status="PASS",
                summary="Verification and committee gates passed.",
                verification_path=str(root / "docs" / "verification" / "v1.0.md"),
                committee_review_path=str(root / "docs" / "committee_reviews" / "v1.0.md"),
                state_path=str(root / "docs" / "autopilot" / "autopilot_test.json"),
                report_path=str(root / "runs" / "autopilot_test" / "report.md"),
            )

            state = autopilot._record_stage_plan_cycle(
                plan=plan,
                stage="v1.0",
                target="v1.0",
                cycle_id="autopilot_test",
                selected_models=["deepseek_v4_pro_remote"],
                health=[{"provider": "deepseek_main", "ok": True, "selected": True}],
                verification=[{"ok": True, "command": ["python", "-m", "unittest"]}],
                committee={"ok": True, "deepseek_ok": True, "error": ""},
                decision={
                    "status": "PASS",
                    "summary": "Verification and committee gates passed.",
                    "verification_ok": True,
                    "deepseek_required": True,
                    "deepseek_ok": True,
                    "committee_ok": True,
                },
                records=records,
            )

        self.assertEqual(state["plan_id"], "test-v1-plan")
        self.assertEqual(state["progress_count"], 1)
        self.assertFalse(state["open_blockers"])
        self.assertIn("Continue v1.0 Autonomous R&D Loop", state["next_action"])


if __name__ == "__main__":
    unittest.main()
