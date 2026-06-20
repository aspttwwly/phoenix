import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from phoenix_web import PhoenixWebState


class PhoenixWebStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write("README.md", "# Phoenix\n")
        self.write("ROADMAP.md", "# Roadmap\n")
        self.write("VERSION_LOG.md", "# Version Log\n")
        self.write("docs/releases/v2.9.md", "# Phoenix v2.9 Release Notes\n")
        self.write("docs/verification/v2.9.md", "# Phoenix v2.9 Verification\n")
        self.write("docs/committee_reviews/v2.9-final.md", "# Phoenix v2.9 Committee Review\n")
        self.write(
            "committee_config.json",
            json.dumps(
                {
                    "providers": {
                        "deepseek_main": {
                            "type": "openai_compatible",
                            "base_url": "https://api.deepseek.com",
                            "api_key": "SECRET_INLINE_KEY",
                            "api_key_env": "DEEPSEEK_API_KEY",
                            "local": False,
                        }
                    },
                    "roles": {},
                    "models": {
                        "deepseek_review": {
                            "provider": "deepseek_main",
                            "model": "deepseek-v4-pro",
                            "roles": ["code_reviewer"],
                        }
                    },
                },
                ensure_ascii=False,
            ),
        )
        self.write(
            "autopilot_config.json",
            json.dumps({"active_stage": "v3.0", "target_version": "v3.0"}, ensure_ascii=False),
        )
        self.run_git("init")
        self.run_git("config", "user.email", "phoenix@example.test")
        self.run_git("config", "user.name", "Phoenix Test")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "initial")
        self.run_git("tag", "v2.9")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True)

    def test_state_sanitizes_config_and_preserves_release_anchor(self) -> None:
        state = PhoenixWebState(self.root).state()
        config_text = json.dumps(state["config"], ensure_ascii=False)

        self.assertNotIn("SECRET_INLINE_KEY", config_text)
        self.assertEqual(state["git"]["latest_tag"], "v2.9")
        self.assertEqual(state["release"]["official_version"], "v2.9")
        self.assertTrue(any(node["id"] == "tag" for node in state["graph"]["nodes"]))
        self.assertTrue(state["config"]["providers"][0]["key_configured"])

    def test_graph_surfaces_semantic_gate_and_evidence(self) -> None:
        evidence_path = self.write("patch_sessions/patch_1/semantic_review.md", "# Semantic\nBLOCK\n")
        self.write(
            "patch_sessions/autopilot_loops/latest.json",
            json.dumps(
                {
                    "loop_id": "patch_loop_test",
                    "status": "semantic_review_blocked",
                    "semantic_review_required": True,
                    "iterations": [
                        {
                            "iteration": 1,
                            "session_id": "patch_1",
                            "status": "semantic_review_blocked",
                            "semantic_review": {
                                "required": True,
                                "ok": False,
                                "verdict": "BLOCK",
                                "reason": "Scope expanded.",
                                "models": ["semantic_model"],
                                "apply_blocked": True,
                                "evidence_files": {"summary_path": str(evidence_path)},
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        )

        state = PhoenixWebState(self.root).state()
        semantic = state["semantic_gate"]
        semantic_node = next(node for node in state["graph"]["nodes"] if node["id"] == "semantic")

        self.assertEqual(semantic["verdict"], "BLOCK")
        self.assertTrue(semantic["apply_blocked"])
        self.assertEqual(semantic_node["status"], "blocked")
        self.assertTrue(any(item["path"] == "patch_sessions/patch_1/semantic_review.md" for item in state["evidence"]))

    def test_evidence_reader_allows_docs_and_blocks_private_files(self) -> None:
        web_state = PhoenixWebState(self.root)
        self.write("deepseek_api_key.txt", "secret")

        allowed = web_state.read_evidence("docs/releases/v2.9.md")
        blocked = web_state.read_evidence("deepseek_api_key.txt")

        self.assertTrue(allowed["ok"])
        self.assertIn("Phoenix v2.9", allowed["content"])
        self.assertFalse(blocked["ok"])
        self.assertIn("refuses", blocked["error"])


if __name__ == "__main__":
    unittest.main()
