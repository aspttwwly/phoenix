"""Tests for Plan-A multi-platform live model discovery, Bailian Token Plan unified key,
and dynamic Codex (gpt-6.3-astra + persistent) routing."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_store import ConversationStore
from collaboration.studio_service import StudioService
from runners.api import _request_options
from runners.base import RunnerRequest, validate_request
from runners.cli import codex_command
from runners.discovery import (
    clear_discovery_cache,
    discover_live_catalog,
    public_live_catalog,
    resolve_dynamic_profile,
)
from runners.profiles import load_profiles, permission_subject


class LiveDiscoveryAndDynamicRouteTests(unittest.TestCase):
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
        self.fake_codex.write_bytes(b"offline codex binary fixture")
        self.fake_qwen_node = self.root / "node.exe"
        self.fake_qwen_node.write_bytes(b"node")
        self.fake_qwen_cli = self.root / "cli.js"
        self.fake_qwen_cli.write_text("// cli", encoding="utf-8")

        # Write realistic ~/.codex/models_cache.json containing gpt-6.3-astra + persistent & hidden slugs
        (self.codex_home / "models_cache.json").write_text(
            json.dumps(
                {
                    "fetched_at": "2026-12-12T00:00:00Z",
                    "models": [
                        {
                            "slug": "gpt-6.3-astra",
                            "display_name": "GPT-6.3-Astra",
                            "visibility": "list",
                            "supported_reasoning_levels": [
                                {"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
                            ],
                        },
                        {
                            "slug": "gpt-6.2-astra",
                            "display_name": "GPT-6.2-Astra",
                            "visibility": "list",
                            "supported_reasoning_levels": [
                                {"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")
                            ],
                        },
                        {
                            "slug": "gpt-reserve",
                            "display_name": "GPT-Reserve",
                            "visibility": "hide",
                            "supported_reasoning_levels": [{"effort": "medium"}],
                        },
                        {
                            "slug": "codex-auto-review",
                            "display_name": "Codex Auto Review",
                            "visibility": "hide",
                            "supported_reasoning_levels": [{"effort": "medium"}],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        # Write realistic ~/.qwen/settings.json with Bailian Token Plan unified API key
        (self.qwen_home / "settings.json").write_text(
            json.dumps(
                {
                    "env": {"BAILIAN_TOKEN_PLAN_API_KEY": "fixture-bailian-key"},
                    "providerMetadata": {
                        "token-plan": {
                            "baseUrl": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
                        }
                    },
                    "modelProviders": {
                        "openai": [
                            {
                                "id": "qwen4-max",
                                "name": "[ModelStudio Token Plan] qwen4-max",
                                "baseUrl": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                                "envKey": "BAILIAN_TOKEN_PLAN_API_KEY",
                                "capabilities": {
                                    "reasoning": {
                                        "thinking": True,
                                        "efforts": ["low", "high", "xhigh"],
                                        "defaultEffort": "xhigh",
                                        "disableField": "reasoning_effort",
                                    }
                                },
                            },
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
                            },
                            {
                                "id": "glm-5.3",
                                "name": "[ModelStudio Token Plan] glm-5.3",
                                "baseUrl": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                                "envKey": "BAILIAN_TOKEN_PLAN_API_KEY",
                                "capabilities": {
                                    "reasoning": {
                                        "thinking": True,
                                        "toggleOnly": True,
                                        "canDisable": False,
                                        "disableField": "enable_thinking",
                                    }
                                },
                            },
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

        self.rt_patch = patch(
            "runners.profiles._runtime_paths",
            return_value=(str(self.fake_codex), str(self.fake_qwen_node), str(self.fake_qwen_cli)),
        )
        self.rt_patch.start()
        self.addCleanup(self.rt_patch.stop)

        # Create a verified static proof for codex-astra-discussion so runtime-verified dynamic Codex routes unlock
        profs = {p["profile_id"]: p for p in load_profiles(self.root)}
        astra = profs["codex-astra-discussion"]
        proof_dir = self.root / "collaboration_data" / "runner_probes"
        proof_dir.mkdir(parents=True, exist_ok=True)
        (proof_dir / "codex-astra-discussion.json").write_text(
            json.dumps(
                {
                    "permission_subject": permission_subject(astra),
                    "read_only": "supported",
                    "tools_empty": True,
                }
            ),
            encoding="utf-8",
        )

    def test_multi_platform_live_discovery_filters_media_and_exposes_new_models(self):
        fake_bailian_live = [
            "qwen4-max",
            "deepseek-v4-pro",
            "deepseek-v4-pro-0813",
            "glm-5.4",
            "glm-5.3",
            "wan2.7-image",
            "wan3.0-video",
            "qwen-audio-3.0-tts-plus",
            "auto",
            "decision-model",
            "happywan",
        ]

        def fake_http_get(url, *, api_key=None, timeout_seconds=5.0):
            if "token-plan.cn-beijing.maas.aliyuncs.com" in url:
                return fake_bailian_live, 120, None
            return None, 5, "offline"

        with (
            patch("runners.discovery._http_get_models", side_effect=fake_http_get),
            patch("runners.discovery._fetch_codex_live_models", return_value=(None, 0)),
        ):
            cat = public_live_catalog(discover_live_catalog(self.root, force_refresh=True, allow_network=True))

        by_plat = {p["platform_id"]: p for p in cat["platforms"]}
        self.assertIn("codex", by_plat)
        self.assertIn("bailian_token_plan", by_plat)
        self.assertIn("antigravity_manual", by_plat)

        # Codex: gpt-6.3-astra is #1 (new=True, persistent=600s), hidden slugs filtered out
        codex_models = by_plat["codex"]["models"]
        codex_ids = [m["route_id"] for m in codex_models]
        self.assertEqual(codex_ids[0], "codex-live:gpt-6.3-astra")
        self.assertIn("codex-astra-discussion", codex_ids)
        self.assertNotIn("codex-live:gpt-reserve", codex_ids)
        self.assertNotIn("codex-live:codex-auto-review", codex_ids)
        gpt63 = codex_models[0]
        self.assertTrue(gpt63["is_new"])
        self.assertEqual(
            [o["value"] for o in gpt63["reasoning_capabilities"]["options"]],
            ["low", "medium", "high", "xhigh", "ultra", "persistent"],
        )
        self.assertEqual(gpt63["reasoning_capabilities"]["options"][-1]["timeout_seconds"], 600)

        # Bailian Token Plan: media/router stripped; deepseek-v4-pro* allowed; glm-5.4 marked NEW + toggle
        bailian_models = {m["model_id"]: m for m in by_plat["bailian_token_plan"]["models"]}
        self.assertIn("qwen4-max", bailian_models)
        self.assertIn("deepseek-v4-pro", bailian_models)
        self.assertIn("deepseek-v4-pro-0813", bailian_models)
        self.assertIn("glm-5.4", bailian_models)
        self.assertIn("glm-5.3", bailian_models)
        for bad in ("wan2.7-image", "wan3.0-video", "qwen-audio-3.0-tts-plus", "auto", "decision-model", "happywan"):
            self.assertNotIn(bad, bailian_models)
        self.assertTrue(bailian_models["glm-5.4"]["is_new"])
        self.assertEqual(bailian_models["glm-5.4"]["reasoning_capabilities"]["mode"], "toggle")
        self.assertEqual(
            [o["value"] for o in bailian_models["glm-5.4"]["reasoning_capabilities"]["options"]],
            ["off", "on"],
        )
        self.assertEqual(bailian_models["glm-5.3"]["reasoning_capabilities"]["mode"], "toggle_locked")
        self.assertEqual([o["value"] for o in bailian_models["glm-5.3"]["reasoning_capabilities"]["options"]], ["on"])
        self.assertEqual(
            [o["value"] for o in bailian_models["deepseek-v4-pro"]["reasoning_capabilities"]["options"]],
            ["low", "high", "max"],
        )

    def test_bailian_api_request_options_and_codex_persistent_validation(self):
        # Bailian qwen4-max sends reasoning_effort directly
        p_qwen = resolve_dynamic_profile(self.root, "bailian-tp:qwen4-max")
        self.assertIsNotNone(p_qwen)
        self.assertTrue(p_qwen["enabled"], p_qwen["blocked_reasons"])
        self.assertEqual(_request_options(p_qwen, reasoning_effort="xhigh"), {"reasoning_effort": "xhigh"})

        # Bailian deepseek-v4-pro sends enable_thinking + reasoning_effort (unblocked!)
        p_dspro = resolve_dynamic_profile(self.root, "bailian-tp:deepseek-v4-pro")
        self.assertIsNotNone(p_dspro)
        self.assertTrue(p_dspro["enabled"], p_dspro["blocked_reasons"])
        self.assertEqual(
            _request_options(p_dspro, reasoning_effort="max"),
            {"enable_thinking": True, "reasoning_effort": "max"},
        )

        # Bailian glm-5.4 toggle mode sends enable_thinking True/False
        p_glm54 = resolve_dynamic_profile(self.root, "bailian-tp:glm-5.4")
        self.assertIsNotNone(p_glm54)
        self.assertEqual(_request_options(p_glm54, reasoning_effort="on"), {"enable_thinking": True})
        self.assertEqual(_request_options(p_glm54, reasoning_effort="off"), {"enable_thinking": False})

        # Codex gpt-6.3-astra accepts persistent + 600s timeout
        p_63 = resolve_dynamic_profile(self.root, "codex-live:gpt-6.3-astra")
        self.assertIsNotNone(p_63)
        self.assertTrue(p_63["enabled"], p_63["blocked_reasons"])
        wdir = self.root / "collaboration_data" / "agent_workspaces" / "sess_63"
        wdir.mkdir(parents=True, exist_ok=True)
        req = RunnerRequest(
            run_id="r63",
            task_id="t63",
            session_id="sess_63",
            role="reviewer",
            profile=p_63,
            native_session_id=None,
            prompt="Review this.",
            messages=[{"role": "user", "content": "Review this."}],
            work_dir=wdir,
            timeout_seconds=600,
            data_root=self.root,
            reasoning_effort="persistent",
        )
        self.assertIsNone(validate_request(req, self.root, p_63))
        cmd = codex_command(p_63, req)
        self.assertIn('model_reasoning_effort="persistent"', cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-6.3-astra")

    def test_studio_api_refresh_and_dynamic_route_ai_review(self):
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        store = ConversationStore(self.root)
        calls: list[dict] = []

        def fake_invoker(**kwargs):
            calls.append(kwargs)
            return {
                "receipt_id": f"sturun_{len(calls)}",
                "route_id": kwargs["route_id"],
                "route_label": kwargs["route_id"],
                "requested_model": kwargs["route_id"].split(":", 1)[-1],
                "actual_model": kwargs["route_id"].split(":", 1)[-1],
                "actual_model_display": kwargs["route_id"].split(":", 1)[-1],
                "elapsed_seconds": 0.9,
                "cost_usd": 0.0,
                "text": '{"executive_summary":"ok","consensus_comprehension":[],"redteam_findings":[],"verdict_recommendations":[],"stop_directives":[],"target_question":"next"}',
            }

        svc = StudioService(store, self.root, route_invoker=fake_invoker)
        q = svc.create_quest(title="动态模型发现测试", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        app.dependency_overrides[get_collaboration_store] = lambda: store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        def fake_http_get(url, *, api_key=None, timeout_seconds=5.0):
            if "token-plan.cn-beijing.maas.aliyuncs.com" in url:
                return ["qwen4-max", "deepseek-v4-pro", "glm-5.4", "wan3.0-video"], 50, None
            return None, 5, "offline"

        with (
            patch("runners.discovery._http_get_models", side_effect=fake_http_get),
            patch("runners.discovery._fetch_codex_live_models", return_value=(None, 0)),
        ):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]

            r_ref = client.post(
                "/api/collaboration/studio/models/refresh",
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "refresh-models-1"},
            )
            self.assertEqual(r_ref.status_code, 200, r_ref.text)
            plats = {p["platform_id"]: p for p in r_ref.json()["platforms"]}
            self.assertEqual(plats["codex"]["models"][0]["route_id"], "codex-live:gpt-6.3-astra")
            self.assertIn("bailian-tp:glm-5.4", [m["route_id"] for m in plats["bailian_token_plan"]["models"]])

            # Invoke dynamic gpt-6.3-astra with persistent + 600s timeout!
            r63 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "codex-live:gpt-6.3-astra",
                    "day_number": 6,
                    "scope": "draft",
                    "raw_text": "测试 GPT 6.3 Astra Persistent",
                    "reasoning_effort": "persistent",
                    "timeout_seconds": 600,
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "rev-gpt63-1"},
            )
            self.assertEqual(r63.status_code, 200, r63.text)
            self.assertEqual(calls[-1]["reasoning_effort"], "persistent")
            self.assertEqual(calls[-1]["timeout_seconds"], 600)

            # Invoke Bailian Token Plan deepseek-v4-pro!
            rpro = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "bailian-tp:deepseek-v4-pro",
                    "day_number": 6,
                    "scope": "draft",
                    "raw_text": "测试百炼 DeepSeek V4 Pro",
                    "reasoning_effort": "max",
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "rev-dspro-1"},
            )
            self.assertEqual(rpro.status_code, 200, rpro.text)
            self.assertEqual(calls[-1]["route_id"], "bailian-tp:deepseek-v4-pro")
            self.assertEqual(calls[-1]["reasoning_effort"], "max")


if __name__ == "__main__":
    unittest.main()
