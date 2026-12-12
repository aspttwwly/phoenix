"""Tests for Antigravity CLI (agy) Gemini runner/discovery and Phoenix Internal Committee Debate Engine."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_store import ConversationStore
from collaboration.studio_service import StudioService
from runners.agy import AgyCliRunner, agy_command, parse_agy_models_output
from runners.base import RunnerRequest
from runners.discovery import clear_discovery_cache, discover_live_catalog, public_live_catalog, resolve_dynamic_profile
from runners.profiles import load_profiles, permission_subject


SAMPLE_AGY_MODELS_TSV = """Fetching available models...
gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)
gemini-4-neon-medium\tGemini 4 Neon (Medium)
gemini-4-neon-low\tGemini 4 Neon (Low)
gemini-4-carbon-medium\tGemini 4 Carbon (Medium)
gemini-4-carbon-high\tGemini 4 Carbon (High)
gemini-4-carbon-low\tGemini 4 Carbon (Low)
gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)
gemini-4-hydrogen-xhigh\tGemini 4 Hydrogen (XHigh)
gemini-4-hydrogen-medium\tGemini 4 Hydrogen (Medium)
gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)
gemini-pro-orchestrator-neon\tOrchestrator (Neon)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
claude-sonnet-5-5-high\tClaude Sonnet 5.5 (High)
"""


class AgyGeminiAndCommitteeDebateTests(unittest.TestCase):
    def setUp(self):
        clear_discovery_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(clear_discovery_cache)
        self.root = Path(self.tmp.name)
        self.codex_home = self.root / "codex_home"
        self.qwen_home = self.root / "qwen_home"
        self.codex_home.mkdir()
        self.qwen_home.mkdir()
        (self.codex_home / "auth.json").write_text("{}", encoding="utf-8")
        (self.codex_home / "config.toml").write_text('model="gpt-6.2-astra"\n', encoding="utf-8")
        self.fake_codex = self.root / "codex.exe"
        self.fake_codex.write_bytes(b"codex-bin")
        self.fake_agy = self.root / "agy.exe"
        self.fake_agy.write_bytes(b"agy-bin")
        (self.codex_home / "models_cache.json").write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "slug": "gpt-6.3-astra",
                            "display_name": "GPT-6.3-Astra",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "ultra", "persistent")],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (self.qwen_home / "settings.json").write_text(
            json.dumps(
                {
                    "env": {"BAILIAN_TOKEN_PLAN_API_KEY": "fixture-key"},
                    "providerMetadata": {
                        "token-plan": {"baseUrl": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"}
                    },
                    "modelProviders": {
                        "openai": [
                            {
                                "id": "deepseek-v4-pro",
                                "name": "[ModelStudio Token Plan] deepseek-v4-pro",
                                "baseUrl": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                                "envKey": "BAILIAN_TOKEN_PLAN_API_KEY",
                                "capabilities": {
                                    "reasoning": {
                                        "thinking": True,
                                        "efforts": ["low", "high", "max"],
                                        "defaultEffort": "max",
                                        "disableField": "enable_thinking",
                                    }
                                },
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        self.env_patch = patch.dict(
            os.environ,
            {
                "CODEX_HOME": str(self.codex_home),
                "QWEN_HOME": str(self.qwen_home),
                "PHOENIX_API_KEY": "",
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.rt_patch = patch("runners.profiles._runtime_paths", return_value=(str(self.fake_codex), None, None))
        self.rt_patch.start()
        self.addCleanup(self.rt_patch.stop)
        self.agy_patch = patch("runners.discovery.find_agy_binary", return_value=str(self.fake_agy))
        self.agy_patch.start()
        self.addCleanup(self.agy_patch.stop)
        self.agy_patch2 = patch("runners.agy.find_agy_binary", return_value=str(self.fake_agy))
        self.agy_patch2.start()
        self.addCleanup(self.agy_patch2.stop)

        profs = {p["profile_id"]: p for p in load_profiles(self.root)}
        astra = profs["codex-astra-discussion"]
        proof_dir = self.root / "collaboration_data" / "runner_probes"
        proof_dir.mkdir(parents=True, exist_ok=True)
        (proof_dir / "codex-astra-discussion.json").write_text(
            json.dumps({"permission_subject": permission_subject(astra), "read_only": "supported", "tools_empty": True}),
            encoding="utf-8",
        )

    def test_agy_parser_keeps_only_gemini_models_and_maps_efforts(self):
        parsed = parse_agy_models_output(SAMPLE_AGY_MODELS_TSV)
        ids = [item["base_id"] for item in parsed]
        self.assertEqual(ids, ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"])
        for item in parsed:
            self.assertFalse(item["base_id"].startswith("claude"))
            self.assertNotIn("orchestrator", item["base_id"])
        self.assertEqual(parsed[0]["efforts"], ["low", "medium", "high", "xhigh"])
        self.assertEqual(parsed[0]["effort_slugs"]["xhigh"], "gemini-4-neon-xhigh")
        self.assertEqual(parsed[2]["efforts"], ["low", "medium", "high"])

    def test_agy_cli_runner_command_and_json_result_parsing(self):
        prof = resolve_dynamic_profile(self.root, "agy-live:gemini-4-neon")
        self.assertIsNotNone(prof)
        self.assertTrue(prof["enabled"], prof["blocked_reasons"])
        wdir = self.root / "collaboration_data" / "agent_workspaces" / "agy_unit_1"
        wdir.mkdir(parents=True, exist_ok=True)
        req = RunnerRequest(
            run_id="ragy1",
            task_id="t1",
            session_id="agy_unit_1",
            role="reviewer",
            profile=prof,
            native_session_id=None,
            prompt="Analyze momentum conservation.",
            messages=[{"role": "user", "content": "Analyze momentum conservation."}],
            work_dir=wdir,
            timeout_seconds=180,
            data_root=self.root,
            reasoning_effort="xhigh",
        )
        cmd, slug, eff = agy_command(prof, req)
        self.assertEqual(slug, "gemini-4-neon-xhigh")
        self.assertEqual(eff, "xhigh")
        self.assertIn("--mode", cmd)
        self.assertIn("plan", cmd)
        self.assertIn("--sandbox", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon-xhigh")

        def fake_run_process(command, env, request, stdin_text, on_line, emit, cancelled):
            on_line(
                json.dumps(
                    {
                        "conversation_id": "agy-conv-123",
                        "status": "SUCCESS",
                        "response": "Momentum closes cleanly.",
                        "duration_seconds": 2.4,
                        "num_turns": 1,
                        "usage": {"input_tokens": 500, "output_tokens": 42, "thinking_tokens": 120, "cache_read_tokens": 0, "total_tokens": 662},
                    }
                )
            )
            return {"status": "exited", "exit_code": 0, "stderr": b"", "reason": ""}

        with patch("runners.agy.run_process", side_effect=fake_run_process):
            res = AgyCliRunner(prof, self.root).run(req, emit=lambda _e: None, cancelled=lambda: False)
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.actual_model, "gemini-4-neon-xhigh")
        self.assertEqual(res.text, "Momentum closes cleanly.")
        self.assertEqual(res.usage["input_tokens"], 500)
        self.assertEqual(res.usage["output_tokens"], 42)

    def test_internal_committee_debate_pause_interject_resume_and_restart_recovery(self):
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        store = ConversationStore(self.root)
        invocations: list[dict] = []

        def fake_invoker(**kwargs):
            invocations.append(kwargs)
            role = kwargs.get("role", "planner")
            prompt = kwargs.get("prompt", "")
            rid = kwargs["route_id"]
            if role == "planner":
                is_r2 = "第 2 轮答辩" in prompt
                text = json.dumps(
                    {
                        "headline": "双母线换向修正方案 R2" if is_r2 else "双母线稳态吹吸方案 R1",
                        "position_summary": "采用 $F = \\dot{m} v_e$ 核算，已回应主人裁决。" if is_r2 else "采用 $F = \\dot{m} v_e$ 给出初步可行域。",
                        "key_equations": ["F = \\dot{m} v_e"],
                        "rebuttals": [{"question_ref": "Q1", "response": "已补齐串漏压降。", "status": "resolved"}] if is_r2 else [],
                        "conceded_dead_ends": [],
                        "assumptions_and_limits": ["Ma_duct <= 0.35"],
                        "candidate_spec": {"name": None, "hypothesis": "", "failure_conditions": [], "spec": {}},
                        "questions_for_peers": ["串漏率上限如何界定？"],
                    },
                    ensure_ascii=False,
                )
            elif role == "reviewer":
                text = json.dumps(
                    {
                        "critique_summary": "两方均未给出换向过渡耗气量。",
                        "questions": [
                            {
                                "id": "Q1",
                                "target_speaker": "全体",
                                "severity": "critical",
                                "question": "双母线切换时的过渡串漏流量是否超引气配额？",
                                "falsification_test": "若过渡串漏 > 5% 满量程则判证伪",
                            }
                        ],
                        "cross_model_contradictions": ["压比假设不一致"],
                        "suspected_dead_ends": [],
                    },
                    ensure_ascii=False,
                )
            else:
                text = json.dumps(
                    {
                        "round_summary": "本轮达成基础方程共识，待主人拍板串漏预算。",
                        "verdict_trend": "needs_owner_decision",
                        "consensus_points": [
                            {"title": "动量推力基线一致", "statement": "两路均收敛于 $F = \\dot{m} v_e$ 口径。", "confidence": "high"}
                        ],
                        "dead_ends_to_seal": [],
                        "open_disputes": [{"topic": "换向串漏预算", "positions": "3% vs 8%", "what_resolves_it": "过渡流模拟"}],
                        "owner_decision_prompts": [
                            {"question": "是否将换向过渡串漏锁死在 <= 3%？", "options": ["锁死 <= 3%", "放宽至 <= 5%"], "recommendation": "锁死 <= 3%"}
                        ],
                        "next_round_focus": "闭环核算双母线切换瞬态耗气",
                    },
                    ensure_ascii=False,
                )
            return {
                "receipt_id": f"deb_rcpt_{len(invocations)}",
                "route_id": rid,
                "route_label": rid,
                "requested_model": rid.split(":", 1)[-1],
                "actual_model": rid.split(":", 1)[-1],
                "actual_model_display": rid.split(":", 1)[-1],
                "elapsed_seconds": 0.4,
                "cost_usd": 0.0,
                "text": text,
            }

        svc = StudioService(store, self.root, route_invoker=fake_invoker)
        q = svc.create_quest(title="内部委员会辩论测试课题", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        # Start synchronously for deterministic Round 1 -> pauses at paused_for_owner
        deb1 = svc.start_debate(
            qid,
            topic="评估双向吹吸 G.5a 与 G.5b 的串漏与净推力边界",
            proposers=[
                {"route_id": "codex-live:gpt-6.3-astra", "label": "GPT-6.3-Astra", "reasoning_effort": "xhigh"},
                {"route_id": "agy-live:gemini-4-neon", "label": "Gemini 4 Neon", "reasoning_effort": "xhigh"},
            ],
            examiner={"route_id": "bailian-tp:deepseek-v4-pro", "label": "DeepSeek V4 Pro", "reasoning_effort": "max"},
            arbiter={"route_id": "codex-live:gpt-6.3-astra", "label": "GPT-6.3-Astra", "reasoning_effort": "xhigh"},
            max_rounds=2,
            pause_every_rounds=1,
            synchronous=True,
        )
        self.assertEqual(deb1["status"], "paused_for_owner")
        self.assertEqual(deb1["completed_rounds"], 1)
        self.assertEqual(deb1["model_calls"], 4)  # 2 proposers + 1 examiner + 1 arbiter
        self.assertEqual(len(deb1["latest_consensus"]), 1)
        self.assertEqual(len(deb1["latest_owner_prompts"]), 1)

        # Owner interjects decision and resumes Round 2 -> completes!
        deb2 = svc.interject_and_resume_debate(
            deb1["debate_id"],
            owner_note="我拍板：过渡串漏硬锁死 <= 3%，请两位主攻手按此重新答辩。",
            resume=True,
            synchronous=True,
        )
        self.assertEqual(deb2["status"], "completed")
        self.assertEqual(deb2["completed_rounds"], 2)
        self.assertEqual(deb2["model_calls"], 8)
        self.assertTrue(any(t["phase"] == "owner_interjection" for t in deb2["turns"]))
        self.assertTrue(any("过渡串漏硬锁死 <= 3%" in inv["prompt"] for inv in invocations[4:]))

        # Verify HTTP GET /debates + stale-restart reconciliation
        deb_stale = dict(deb2)
        deb_stale["status"] = "running"
        svc._save_debate(deb_stale)
        app.dependency_overrides[get_collaboration_store] = lambda: store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))
        client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        self.addCleanup(client.close)
        r_list = client.get(f"/api/collaboration/studio/quests/{qid}/debates")
        self.assertEqual(r_list.status_code, 200)
        listed = r_list.json()["debates"]
        self.assertEqual(len(listed), 1)
        # Reconciled cleanly from stale 'running' to 'paused'!
        self.assertEqual(listed[0]["status"], "paused")

        # Verify 7-format + named ZIP export endpoint ({项目名}_{YYYYMMDD}_{6位小写字母数字}.zip)
        import base64
        import io
        import re
        import subprocess
        import sys
        import zipfile
        from PIL import Image

        csrf = client.get("/api/collaboration/session").json()["csrf_token"]
        r_zip = client.post(
            f"/api/collaboration/studio/debates/{deb2['debate_id']}/export",
            json={"format": "zip", "save_to_local": True, "include_preview_media": True},
            headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "deb-export-zip-1"},
        )
        self.assertEqual(r_zip.status_code, 200, r_zip.text)
        body = r_zip.json()
        zip_name = body["zip_filename"]
        self.assertRegex(zip_name, r"^内部委员会辩论测试课题_\d{8}_[a-z0-9]{6}\.zip$")
        self.assertTrue(body.get("saved_zip_path") and Path(body["saved_zip_path"]).is_file())
        self.assertTrue(body.get("preview_png_base64"))
        self.assertTrue(body.get("preview_gif_base64"))

        zip_bytes = base64.b64decode(body["content_base64"])
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 8)
            self.assertTrue(any(n.endswith("_report.md") for n in names))
            self.assertTrue(any(n.endswith("_evidence.json") for n in names))
            self.assertTrue(any(n.endswith("_turns.csv") for n in names))
            self.assertTrue(any(n.endswith("_consensus_disputes.csv") for n in names))
            self.assertTrue(any(n.endswith("_report.docx") for n in names))
            self.assertTrue(any(n.endswith("_dashboard.png") for n in names))
            self.assertTrue(any(n.endswith("_evolution.gif") for n in names))
            self.assertTrue(any(n.endswith("_verify.py") for n in names))

            # Validate real PNG & multi-frame animated GIF
            png_raw = zf.read(next(n for n in names if n.endswith("_dashboard.png")))
            self.assertTrue(png_raw.startswith(b"\x89PNG"))
            gif_raw = zf.read(next(n for n in names if n.endswith("_evolution.gif")))
            self.assertTrue(gif_raw.startswith((b"GIF87a", b"GIF89a")))
            gif_img = Image.open(io.BytesIO(gif_raw))
            self.assertGreaterEqual(getattr(gif_img, "n_frames", 1), 2)

            # Validate native OMML math inside Word .docx
            docx_raw = zf.read(next(n for n in names if n.endswith("_report.docx")))
            with zipfile.ZipFile(io.BytesIO(docx_raw), "r") as dz:
                doc_xml = dz.read("word/document.xml").decode("utf-8", errors="ignore")
                self.assertIn("oMath", doc_xml)

            # Execute exported .py verification script end-to-end!
            py_raw = zf.read(next(n for n in names if n.endswith("_verify.py")))
            py_file = self.root / "verify_run.py"
            py_file.write_bytes(py_raw)
            proc = subprocess.run([sys.executable, str(py_file)], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            py_out = json.loads(proc.stdout)
            self.assertEqual(py_out["debate_id"], deb2["debate_id"])
            self.assertGreaterEqual(py_out["equation_count"], 1)


if __name__ == "__main__":
    unittest.main()
