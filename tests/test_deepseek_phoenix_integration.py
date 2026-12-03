"""Offline verification for DeepSeek / DeepInfer technologies integrated into Phoenix.

Covers:
1. phoenix_cost: deepseek-flash pricing, cache_hit_input discount, off-peak & multi-vendor cache normalization.
2. runners/api + base: TTFT ms, system_fingerprint, nested cached_tokens, explicit deterministic temperature=0 + seed.
3. collaboration/context: stable_prefix vs volatile turn_snapshot split + 4-message block-aligned history eviction.
4. collaboration/conversation_store: 5-minute TTL prefix-affinity queue scheduling across tasks/profiles.
5. collaboration/studio_service + HTTP router: byte-identical system prefix across rounds, prefix-affinity auto-loop,
   telemetry SQLite ledger, GET /deepseek/telemetry & POST /deepseek/probe-cache.
6. collaboration/walk_forward_verifier: causal composite vector reuse & batch-invariant order-independent optimization.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from collaboration.context import HISTORY_EVICTION_BLOCK, build_work_package
from collaboration.conversation_store import ConversationStore
from collaboration.domain import content_hash
from collaboration.store import CollaborationStore
from collaboration.studio_service import StudioService, _build_prefix_affinity_schedule
from collaboration.walk_forward_verifier import (
    _optimize_month_params,
    _precompute_wfo_features,
    _synthetic_wfo_dataset,
    get_wfo_engine_stats,
)
from phoenix_cost import PRICE_TABLE, calculate_cost, calculate_usage_cost, extract_cache_stats, format_cost_summary
from runners.api import ApiChatRunner
from runners.base import RunnerRequest, usage_values
from runners.cli import CliOutput
from runners.probes import FIXTURE_KEY, FixtureServer
from web.api.app import app
from web.api.routers.collaboration import get_collaboration_store

REPO_ROOT = Path(__file__).resolve().parents[1]


class DeepSeekCostAndCacheStatsTests(unittest.TestCase):
    def test_deepseek_flash_pricing_and_cache_discount(self):
        self.assertIn("deepseek-flash", PRICE_TABLE)
        self.assertLess(PRICE_TABLE["deepseek-flash"]["cache_hit_input"], PRICE_TABLE["deepseek-flash"]["input"])
        cold = calculate_cost("deepseek-flash", 1_000_000, 100_000, cached_prompt_tokens=0)
        warm = calculate_cost("deepseek-flash", 1_000_000, 100_000, cached_prompt_tokens=900_000)
        self.assertLess(warm, cold)
        off_peak = calculate_cost("deepseek-flash", 1_000_000, 100_000, cached_prompt_tokens=900_000, off_peak=True)
        self.assertAlmostEqual(off_peak, warm * 0.5, places=6)

    def test_extract_cache_stats_normalizes_deepseek_openai_and_anthropic(self):
        ds = extract_cache_stats(
            {"prompt_tokens": 10000, "prompt_cache_hit_tokens": 9200, "prompt_cache_miss_tokens": 800, "completion_tokens": 200}
        )
        self.assertEqual(ds["cached_tokens"], 9200)
        self.assertEqual(ds["uncached_tokens"], 800)
        self.assertAlmostEqual(ds["cache_hit_rate"], 0.92, places=4)
        self.assertTrue(ds["cache_reported"])

        oa = extract_cache_stats(
            {"prompt_tokens": 5000, "prompt_tokens_details": {"cached_tokens": 4000}, "completion_tokens": 100}
        )
        self.assertEqual(oa["cached_tokens"], 4000)
        self.assertAlmostEqual(oa["cache_hit_rate"], 0.80, places=4)

        an = extract_cache_stats({"input_tokens": 2000, "cache_read_input_tokens": 1500, "output_tokens": 50})
        self.assertEqual(an["cached_tokens"], 1500)
        self.assertAlmostEqual(an["cache_hit_rate"], 0.75, places=4)

        cost_info = calculate_usage_cost(
            "deepseek-flash",
            {"prompt_tokens": 100_000, "prompt_cache_hit_tokens": 90_000, "prompt_cache_miss_tokens": 10_000, "completion_tokens": 1000},
        )
        self.assertGreater(cost_info["savings_usd"], 0.0)
        self.assertGreater(cost_info["uncached_cost_usd"], cost_info["cost_usd"])

    def test_format_cost_summary_aggregates_cached_tokens_and_savings(self):
        @dataclass
        class FakeCall:
            alias: str
            prompt_tokens: int
            cached_prompt_tokens: int
            completion_tokens: int
            cost_usd: float
            savings_usd: float

        summary = format_cost_summary(
            [
                FakeCall("ds", 10000, 8000, 300, 0.0005, 0.0010),
                FakeCall("ds", 10000, 9000, 200, 0.0004, 0.0011),
            ]
        )
        self.assertEqual(summary["total_cached_tokens"], 17000)
        self.assertAlmostEqual(summary["overall_cache_hit_rate"], 0.85, places=4)
        self.assertAlmostEqual(summary["total_savings_usd"], 0.0021, places=6)


class ApiRunnerDeterminismAndTelemetryTests(unittest.TestCase):
    def setUp(self):
        parent = REPO_ROOT / ".model_committee_backups" / "deepinfer_runner_tests"
        parent.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.profile = {
            "profile_id": "ds-fixture",
            "runner": "api_chat",
            "model": "deepseek-flash",
            "provider": "deepseek",
            "roles": ["planner"],
            "enabled": True,
            "capabilities": {"read_only": "supported"},
            "fingerprint": "ds-fp",
            "credential_ref": {"kind": "environment", "name": "PHOENIX_DEEPINFER_TEST_KEY"},
        }

    def test_usage_values_extracts_nested_cached_tokens(self):
        parsed = usage_values(
            {"prompt_tokens": 1200, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 960}}
        )
        self.assertEqual(parsed, {"prompt_tokens": 1200, "completion_tokens": 50, "cached_input_tokens": 960})

    def test_dsh_cli_output_preserves_camelcase_cache_tokens_and_ttft(self):
        events = []
        import time as _t

        out = CliOutput("dsh_headless", events.append, started_at=_t.monotonic() - 0.12)
        self.assertTrue(out.consume(json.dumps({"type": "text", "text": "ATR 14日", "systemFingerprint": "fp_dsh_950"})))
        self.assertIsNotNone(out.ttft_ms)
        self.assertGreaterEqual(out.ttft_ms, 80)
        self.assertEqual(out.system_fingerprint, "fp_dsh_950")
        self.assertTrue(
            out.consume(
                json.dumps(
                    {
                        "type": "status",
                        "phase": "turn_end",
                        "usage": {
                            "inputTokens": 2400,
                            "outputTokens": 20,
                            "totalTokens": 2420,
                            "cacheReadInputTokens": 2000,
                        },
                    }
                )
            )
        )
        self.assertEqual(out.usage["input_tokens"], 2400)
        self.assertEqual(out.usage["cache_read_input_tokens"], 2000)
        stats = extract_cache_stats(out.usage)
        self.assertEqual(stats["cached_tokens"], 2000)
        self.assertAlmostEqual(stats["cache_hit_rate"], round(2000 / 2400, 4), places=4)

        # Also verify uncached-only input_tokens + cache_read_input_tokens == total - output normalization
        uncached_only = extract_cache_stats(
            {"input_tokens": 400, "cache_read_input_tokens": 2000, "output_tokens": 20, "total_tokens": 2420}
        )
        self.assertEqual(uncached_only["prompt_tokens"], 2400)
        self.assertEqual(uncached_only["cached_tokens"], 2000)
        self.assertAlmostEqual(uncached_only["cache_hit_rate"], round(2000 / 2400, 4), places=4)

    def test_api_runner_captures_ttft_fingerprint_and_explicit_deterministic_seed(self):
        captured_bodies: list[dict] = []

        class TelemetryFixture(FixtureServer):
            def completions(self, stream):
                self.send(
                    stream,
                    {
                        "model": "deepseek-flash",
                        "system_fingerprint": "fp_ascend950_v41",
                        "choices": [{"delta": {"content": "OK"}, "finish_reason": None}],
                    },
                )
                self.send(
                    stream,
                    {
                        "model": "deepseek-flash",
                        "system_fingerprint": "fp_ascend950_v41",
                        "choices": [{"delta": {}, "finish_reason": "stop"}],
                        "usage": {
                            "prompt_tokens": 2000,
                            "prompt_cache_hit_tokens": 1800,
                            "prompt_cache_miss_tokens": 200,
                            "completion_tokens": 20,
                            "total_tokens": 2020,
                        },
                    },
                )
                stream.write(b"data: [DONE]\n\n")
                stream.flush()

        real_build_opener = urllib.request.build_opener

        def spy_opener(*handlers):
            opener = real_build_opener(*handlers)
            orig_open = opener.open

            def wrapped_open(req, *args, **kwargs):
                if getattr(req, "data", None):
                    captured_bodies.append(json.loads(req.data.decode("utf-8")))
                return orig_open(req, *args, **kwargs)

            opener.open = wrapped_open
            return opener

        with (
            TelemetryFixture("deepseek-flash", canary=self.root / "never") as server,
            patch.dict(os.environ, {"PHOENIX_DEEPINFER_TEST_KEY": FIXTURE_KEY}),
            patch("runners.api.urllib.request.build_opener", side_effect=spy_opener),
        ):
            profile = {**self.profile, "base_url": server.url}
            req = RunnerRequest(
                run_id="run_det",
                task_id="task_det",
                session_id="sess_det",
                role="planner",
                profile=profile,
                native_session_id=None,
                prompt="hi",
                messages=[{"role": "system", "content": "stable"}, {"role": "user", "content": "hi"}],
                work_dir=self.root / "collaboration_data" / "agent_workspaces" / "sess_det",
                timeout_seconds=5,
                deterministic=True,
                seed=77,
            )
            res = ApiChatRunner(profile, self.root).run(req, lambda _: None, lambda: False)

        self.assertEqual(res.status, "completed")
        self.assertEqual(res.system_fingerprint, "fp_ascend950_v41")
        self.assertIsNotNone(res.ttft_ms)
        self.assertGreaterEqual(res.ttft_ms, 0)
        self.assertEqual(res.usage["prompt_cache_hit_tokens"], 1800)
        self.assertEqual(captured_bodies[0]["temperature"], 0)
        self.assertEqual(captured_bodies[0]["seed"], 77)


class PrefixSplitAndAffinityTests(unittest.TestCase):
    def test_p2_context_keeps_system_prefix_byte_identical_and_evicts_by_block(self):
        task = {
            "task_id": "task_1",
            "title": "DeepInfer Prefix Test",
            "description": "Original frozen task description.",
            "status": "planning",
            "goal_revision": {"goal_revision_id": "gr_1"},
            "plan_revision": None,
            "approvals": [],
            "blocked_reasons": [],
            "reports": [],
        }
        project = {"project_id": "prj_1", "current_goal_revision_id": "gr_1"}
        session = {
            "session_id": "sess_1",
            "role": "planner",
            "profile_id": "dsh-deepseek-flash",
            "fingerprint": "fp_1",
        }
        msg1 = {"message_id": "m1", "text": "Question 1", "binding": {"task_version": 1, "event_seq": 10}}
        msg2 = {"message_id": "m2", "text": "Question 2", "binding": {"task_version": 2, "event_seq": 25}}

        p1 = build_work_package(
            task=task,
            project=project,
            session=session,
            message=msg1,
            history=[],
            recent_jobs=[],
            source_event_range={"first_seq": 1, "last_seq": 10},
        )
        p2 = build_work_package(
            task={**task, "status": "in_progress", "blocked_reasons": ["waiting_review"]},
            project=project,
            session=session,
            message=msg2,
            history=[],
            recent_jobs=[{"job_id": "j0", "status": "failed", "reason": "transient"}],
            source_event_range={"first_seq": 1, "last_seq": 25},
        )
        # Volatile binding / status / failures / event_range changed, yet messages[0] is 100% byte-identical!
        self.assertEqual(p1["messages"][0]["content"], p2["messages"][0]["content"])
        self.assertEqual(p1["prefix_cache"]["stable_prefix_hash"], p2["prefix_cache"]["stable_prefix_hash"])
        self.assertEqual(p2["messages"][-1]["content"], "Question 2")

        # Block-aligned history eviction (HISTORY_EVICTION_BLOCK == 4)
        big_hist = [
            {
                "session_id": "sess_1",
                "task_id": "task_1",
                "message_id": f"h{i}",
                "role": "user" if i % 2 == 0 else "assistant",
                "status": "completed",
                "text": f"MSG_{i:02d}_" + ("a" * 350),
            }
            for i in range(10)
        ]
        # Fit around 6 messages (6*358=2148 chars) inside a tight 4600-char package -> should drop exactly 1 aligned block (4 msgs)!
        p_trim = build_work_package(
            task=task,
            project=project,
            session=session,
            message=msg2,
            history=big_hist,
            recent_jobs=[],
            source_event_range={"first_seq": 1, "last_seq": 25},
            max_chars=4600,
        )
        self.assertEqual(p_trim["selection"]["history_eviction_block"], HISTORY_EVICTION_BLOCK)
        self.assertGreaterEqual(p_trim["selection"]["history_evicted_blocks"], 1)
        # First surviving history message starts on a block boundary (index 4 or 8)
        hist_msgs = p_trim["messages"][1:-2]
        self.assertTrue(hist_msgs[0]["content"].startswith(("MSG_04_", "MSG_08_")))

    def test_conversation_store_claim_next_uses_prefix_affinity_within_ttl(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = ConversationStore(Path(temp.name))
        counter = [0]

        def w():
            counter[0] += 1
            return {"actor": "local_owner", "idempotency_key": f"aff-{counter[0]}"}

        proj = store.create_project({"name": "Affinity"}, **w())["data"]["project"]
        g = store.create_goal_revision(proj["project_id"], {"content": {"objective": "Test", "success_criteria": ["ok"]}}, expected_version=proj["version"], **w())
        proj = store.decide_revision("goal", g["data"]["goal_revision"]["goal_revision_id"], "approve", expected_version=g["data"]["project"]["version"], **w())["data"]["project"]
        t_a = store.create_task(proj["project_id"], {"title": "Task A"}, **w())["data"]["task"]
        t_b = store.create_task(proj["project_id"], {"title": "Task B"}, **w())["data"]["task"]

        def mk_prof(pid: str):
            p = {
                "profile_id": pid,
                "label": pid,
                "runner": "api_chat",
                "model": f"model-{pid}",
                "provider": "fixture",
                "roles": ["planner"],
                "capabilities": {"read_only": "supported", "resume": "supported", "message_ack": "supported"},
            }
            p["fingerprint"] = content_hash(p)
            return p

        s_a = store.create_agent_session(t_a["task_id"], "planner", mk_prof("prof-a"), expected_version=store.get_conversation(t_a["task_id"])["task_version"], **w())["data"]["session"]
        s_b = store.create_agent_session(t_b["task_id"], "planner", mk_prof("prof-b"), expected_version=store.get_conversation(t_b["task_id"])["task_version"], **w())["data"]["session"]

        # Warm up session B by completing a job on B
        store.enqueue_message(t_b["task_id"], s_b["session_id"], "Warm B1", expected_version=store.get_conversation(t_b["task_id"])["task_version"], **w())
        warm_job = store.claim_next("worker-1")
        store.mark_dispatched(warm_job["job_id"])
        store.finish_job(
            warm_job["job_id"],
            {"status": "completed", "text": "ok", "actual_model": "model-prof-b", "provider": "fixture", "exit_code": 0},
            0.2,
        )

        # Now enqueue A FIRST, then B SECOND -> prefix-affinity should claim warm B before cold A!
        j_a = store.enqueue_message(t_a["task_id"], s_a["session_id"], "Cold A1", expected_version=store.get_conversation(t_a["task_id"])["task_version"], **w())["data"]["job"]
        j_b = store.enqueue_message(t_b["task_id"], s_b["session_id"], "Warm B2", expected_version=store.get_conversation(t_b["task_id"])["task_version"], **w())["data"]["job"]

        first_claimed = store.claim_next("worker-1")
        self.assertEqual(first_claimed["job_id"], j_b["job_id"])
        second_claimed = store.claim_next("worker-2")
        self.assertEqual(second_claimed["job_id"], j_a["job_id"])


class StudioDeepInferAndWfoDeterminismTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = CollaborationStore(self.root)

    def test_studio_guidance_prefix_is_byte_identical_across_rounds_and_affinity_schedule(self):
        self.assertEqual(_build_prefix_affinity_schedule(["ds", "qwen"], 4), ["ds", "ds", "qwen", "qwen"])
        self.assertEqual(_build_prefix_affinity_schedule(["ds", "qwen"], 2), ["ds", "qwen"])

        svc = StudioService(self.store, REPO_ROOT)
        quest = svc.create_quest(template_id="wfo_monthly_strategy")
        m1 = svc.build_guidance_messages(quest, role="diverge", focus_note="focus A", candidates=[], memories=[], round_index=1)
        m2 = svc.build_guidance_messages(
            quest,
            role="refine",
            focus_note="focus B changed",
            candidates=[{"candidate_id": "c1", "verdict": "NO_EFFECT", "name": "Old", "score": 30, "spec": {"a": 1}}],
            memories=[{"kind": "failure", "title": "Trap", "conclusion": "bad", "summary": "failed"}],
            round_index=2,
        )
        # System prefix MUST remain 100% byte-identical across Round 1 and Round 2!
        self.assertEqual(m1["system"], m2["system"])
        self.assertEqual(m1["prefix_hash"], m2["prefix_hash"])
        self.assertNotEqual(m1["user"], m2["user"])
        self.assertIn("第 2 轮", m2["user"])
        self.assertNotIn("第 2 轮", m2["system"])
        self.assertGreater(m1["prefix_chars"], 600)

    def test_studio_deepseek_probe_and_telemetry_http_api(self):
        call_idx = [0]

        def fake_invoker(route_id, prompt, quest_id, role, timeout_seconds, messages=None, deterministic=False, seed=None):
            call_idx[0] += 1
            self.assertEqual(len(messages), 2)
            self.assertEqual(messages[0]["role"], "system")
            self.assertTrue(deterministic)
            self.assertEqual(seed, 42)
            is_warm = call_idx[0] >= 2
            usage = {
                "prompt_tokens": 2200,
                "prompt_cache_hit_tokens": 1980 if is_warm else 0,
                "prompt_cache_miss_tokens": 220 if is_warm else 2200,
                "completion_tokens": 18,
                "total_tokens": 2218,
            }
            return {
                "receipt_id": f"rec_probe_{call_idx[0]}",
                "route_id": route_id,
                "route_label": "DeepSeek V4.1 Flash · Mock",
                "requested_model": "deepseek-flash",
                "actual_model": "deepseek-flash",
                "actual_model_display": "deepseek-flash",
                "elapsed_seconds": 0.35 if is_warm else 0.95,
                "elapsed_ms": 350 if is_warm else 950,
                "ttft_ms": 210 if is_warm else 630,
                "system_fingerprint": "fp_ds_v41_prod",
                "usage": usage,
                "cached_tokens": 1980 if is_warm else 0,
                "cache_hit_rate": 0.9 if is_warm else 0.0,
                "cost_usd": 0.000066 if is_warm else 0.000316,
                "savings_usd": 0.00025 if is_warm else 0.0,
                "text": "ATR 14日，长均线 90日" if not is_warm else "70%基线 + 30%新策略",
            }

        svc = StudioService(self.store, REPO_ROOT, route_invoker=fake_invoker)
        q = svc.create_quest(template_id="wfo_monthly_strategy")

        # Direct probe check
        probe = svc.probe_deepseek_prefix_cache(route_id="dsh-deepseek-flash", deterministic=True, seed=42, quest_id=q["quest_id"])
        self.assertEqual(probe["verdict"], "PREFIX_CACHE_CONFIRMED")
        self.assertTrue(probe["cache_confirmed"])
        self.assertEqual(probe["ttft_speedup"], 3.0)
        self.assertEqual(len(probe["rounds"]), 2)

        # HTTP GET /deepseek/telemetry check
        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            r = client.get(f"/api/collaboration/studio/deepseek/telemetry?quest_id={q['quest_id']}")
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(body["summary"]["total_calls"], 2)
            self.assertEqual(body["summary"]["total_cached_tokens"], 1980)
            self.assertGreater(body["summary"]["total_savings_usd"], 0.0)
            self.assertIsNotNone(body["quest_prefix_preview"])
            self.assertIn("suffix_breakdown", body["quest_prefix_preview"])
            self.assertIsInstance(body.get("deepseek_routes"), list)
            self.assertEqual(len(body["pillars"]), 5)

    def test_wfo_causal_vector_reuse_and_batch_invariant_pool_order(self):
        ds = _synthetic_wfo_dataset()
        feats = _precompute_wfo_features(ds, truncate_before=None)
        syms = sorted(feats["syms"].keys())[:9]
        cut_day = feats["calendar"][260]
        default_params = {
            "cycle_w": 20,
            "entry_th": 0.85,
            "trail_stop": 0.10,
            "w_mom": 0.35,
            "w_ma": 0.30,
            "w_vwap": 0.20,
            "w_quiet": 0.15,
        }
        before = get_wfo_engine_stats()["comp_vector_reuses"]
        map_fwd, meta_fwd = _optimize_month_params(
            feats,
            syms,
            cut_day,
            opt_mode="per_stock_shrunk",
            train_windows=[180],
            default_params=default_params,
            shrinkage=0.35,
            style="trend",
            opt_objective="sharpe",
        )
        map_rev, meta_rev = _optimize_month_params(
            feats,
            list(reversed(syms)),
            cut_day,
            opt_mode="per_stock_shrunk",
            train_windows=[180],
            default_params=default_params,
            shrinkage=0.35,
            style="trend",
            opt_objective="sharpe",
        )
        after = get_wfo_engine_stats()["comp_vector_reuses"]
        self.assertGreater(after, before)
        self.assertEqual(meta_fwd, meta_rev)
        for s in syms:
            self.assertEqual(map_fwd[s], map_rev[s])

    def test_p2_frozen_episodic_archive_stays_byte_identical_between_block_flips(self):
        project = {
            "project_id": "proj_ep",
            "name": "Episodic Archive Test",
            "approved_goal": {"objective": "Verify frozen episodic summary preserves KV prefix"},
            "approved_spec": {"architecture": "Prefix-first"},
        }
        task = {"task_id": "task_ep", "title": "Long-horizon chat", "status": "open", "blocked_reasons": []}
        session = {"session_id": "sess_ep", "role": "planner", "profile_id": "api-deepseek-flash", "fingerprint": "fp_ep"}

        def mk_hist(n: int):
            return [
                {
                    "session_id": "sess_ep",
                    "task_id": "task_ep",
                    "message_id": f"m{i}",
                    "role": "user" if i % 2 == 0 else "assistant",
                    "status": "completed",
                    "text": f"TURN_{i:02d}_" + ("x" * 340),
                }
                for i in range(n)
            ]

        # 10 turns inside 4600 chars evicts 1 aligned block (4 turns) and freezes them into messages[0]
        p_a = build_work_package(
            task=task,
            project=project,
            session=session,
            message={"message_id": "u1", "text": "Followup A", "binding": {"task_version": 1, "event_seq": 10}},
            history=mk_hist(10),
            recent_jobs=[],
            source_event_range={"first_seq": 1, "last_seq": 10},
            max_chars=4600,
        )
        # 11 turns inside 4950 chars still keeps 7 surviving turns -> STILL exactly 1 evicted block (same 4 archived turns!)
        p_b = build_work_package(
            task=task,
            project=project,
            session=session,
            message={"message_id": "u2", "text": "Followup B", "binding": {"task_version": 2, "event_seq": 12}},
            history=mk_hist(11),
            recent_jobs=[],
            source_event_range={"first_seq": 1, "last_seq": 12},
            max_chars=4950,
        )
        self.assertEqual(p_a["selection"]["history_evicted_blocks"], 1)
        self.assertEqual(p_b["selection"]["history_evicted_blocks"], 1)
        self.assertEqual(p_a["selection"]["episodic_archive_turns"], HISTORY_EVICTION_BLOCK)
        self.assertGreater(p_a["selection"]["episodic_archive_chars"], 40)
        self.assertIn("Phoenix P2 frozen episodic archive", p_a["messages"][0]["content"])
        self.assertEqual(p_a["messages"][0]["content"], p_b["messages"][0]["content"])
        self.assertEqual(p_a["prefix_cache"]["episodic_archive_hash"], p_b["prefix_cache"]["episodic_archive_hash"])
        self.assertEqual(p_a["prefix_cache"]["stable_prefix_hash"], p_b["prefix_cache"]["stable_prefix_hash"])
        self.assertTrue(p_a["messages"][1]["content"].startswith("TURN_04_"))
        self.assertEqual(p_b["messages"][-1]["content"], "Followup B")

    def test_numba_fused_kernel_parity_determinism_funnel_and_async_writer(self):
        import hashlib
        import numpy as np
        from collaboration.walk_forward_verifier import _fast_stock_window_score
        from collaboration.wfo_fast_kernel import (
            AsyncEvidenceWriter,
            NUMBA_AVAILABLE,
            fused_stock_window_score_nb,
            parallel_stock_grid_sweep_9950,
            two_stage_funnel_sweep,
        )

        ds = _synthetic_wfo_dataset()
        feats = _precompute_wfo_features(ds, truncate_before=None)
        syms = sorted(feats["syms"].keys())[:8]
        cut_day = feats["calendar"][260]
        weights = (0.35, 0.22, 0.15, 0.28)
        cycles = (10, 20, 60)

        # Build contiguous stock_slices for cut_day window [si-180 : si+1]
        stock_slices: dict[str, dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
        for sym in syms:
            sf = feats["syms"][sym]
            si = sf["idx"][cut_day]
            start_i = max(20, si - 180)
            stock_slices[sym] = {}
            for cw in cycles:
                cyc = sf["by_cycle"][cw]
                comp = (
                    weights[0] * cyc["i_mom"][start_i : si + 1]
                    + weights[1] * cyc["i_ma"][start_i : si + 1]
                    + weights[2] * cyc["i_vwap"][start_i : si + 1]
                    + weights[3] * sf["i_quiet"][start_i : si + 1]
                )
                stock_slices[sym][cw] = (
                    np.ascontiguousarray(comp, dtype=np.float64),
                    np.ascontiguousarray(sf["ac"][start_i : si + 1], dtype=np.float64),
                    np.ascontiguousarray(cyc["ma_s"][start_i : si + 1], dtype=np.float64),
                )

        # 1. Numba vs Python parity across all 4 objectives & both styles
        sf0 = feats["syms"][syms[0]]
        si0 = sf0["idx"][cut_day]
        sl0 = stock_slices[syms[0]][20]
        max_diff = 0.0
        for style in ("trend", "oscillation"):
            for obj in ("sharpe", "return", "drawdown", "balanced"):
                for th in (0.60, 0.85, 1.10):
                    for ts in (0.10, 0.14):
                        s_py, t_py = _fast_stock_window_score(
                            sf0, si0, 180, 20, th, ts, weights, style, opt_objective=obj, precomputed_slice=sl0, use_numba=False
                        )
                        s_nb, t_nb = fused_stock_window_score_nb(
                            sl0[0], sl0[1], sl0[2], th, ts, style=style, opt_objective=obj
                        )
                        self.assertEqual(t_py, t_nb, f"trade mismatch for {style}/{obj}/{th}/{ts}")
                        max_diff = max(max_diff, abs(s_py - s_nb))
        self.assertLess(max_diff, 1e-12)
        if NUMBA_AVAILABLE:
            self.assertEqual(get_wfo_engine_stats()["kernel_backend"], "numba_njit_float64")

        # 2. 1-core vs 4-core canonical SHA-256 bit-exactness (independent of dict insertion order!)
        grid = [
            (cw, th, ts)
            for cw in cycles
            for th in (0.55, 0.70, 0.85, 1.00, 1.15)
            for ts in (0.09, 0.12, 0.15, 0.18)
        ]
        rev_slices = {s: stock_slices[s] for s in reversed(syms)}
        res_1 = parallel_stock_grid_sweep_9950(stock_slices, grid, style="trend", opt_objective="sharpe", max_workers=1)
        res_4 = parallel_stock_grid_sweep_9950(rev_slices, grid, style="trend", opt_objective="sharpe", max_workers=4)
        self.assertEqual(res_1["surface_sha256"], res_4["surface_sha256"])
        self.assertEqual(res_1["best_cfg"], res_4["best_cfg"])

        # 3. Two-stage speculative funnel pruning & deterministic surface
        funnel_1 = two_stage_funnel_sweep(
            stock_slices, grid, style="trend", opt_objective="sharpe", keep_ratio=0.25, min_keep=8, max_workers=1
        )
        funnel_4 = two_stage_funnel_sweep(
            rev_slices, grid, style="trend", opt_objective="sharpe", keep_ratio=0.25, min_keep=8, max_workers=4
        )
        self.assertGreater(funnel_1["pruned_pct"], 0.0)
        self.assertEqual(funnel_1["surface_sha256"], funnel_4["surface_sha256"])
        self.assertEqual(funnel_1["best_cfg"], funnel_4["best_cfg"])

        # 4. AsyncEvidenceWriter atomic write + SHA-256 receipt
        out_file = self.root / "evidence" / "receipt_test.json"
        payload = {"schema": "test/v1", "sha_check": res_1["surface_sha256"], "ok": True}
        with AsyncEvidenceWriter() as writer:
            rec = writer.submit_json(out_file, payload).result(timeout=10)
        self.assertTrue(out_file.exists())
        self.assertEqual(rec["sha256"], hashlib.sha256(out_file.read_bytes()).hexdigest())
        self.assertEqual(json.loads(out_file.read_text(encoding="utf-8"))["sha_check"], res_1["surface_sha256"])

    def test_smooth_drawdown_damping_causality_and_g3_pass(self):
        from collaboration.strategy_factory import evaluate_graduation_gate
        from collaboration.walk_forward_verifier import verify_walk_forward

        ds = _synthetic_wfo_dataset()
        quest = {
            "quest_id": "q_smooth",
            "domain": "strategy",
            "verifier_id": "walk_forward_v1",
            "verifier_config": {"dataset_obj": ds},
            "gates": {"min_closed_trades": 5, "max_drawdown": 0.35},
        }
        base_spec = {
            "pool_mode": "monthly_balanced",
            "opt_mode": "per_stock_shrunk",
            "strategy_style": "momentum",
            "pool_size": 9,
            "shrinkage": 0.45,
            "dd_throttle_pct": None,
            "dd_smooth_span": 0.12,
            "dd_smooth_floor": 0.50,
        }
        ev = verify_walk_forward(base_spec, quest)
        # Midpoint truncation causality witness MUST pass 100%
        causality_checks = [c for c in ev["checks"] if "因果" in c["name"]]
        self.assertTrue(causality_checks and all(c["passed"] for c in causality_checks))

        # G3: smooth damping earns 'pass' (when 1.0x >= 1.5x > 0), whereas discrete dd_throttle_pct earns 'conditional'
        fake_ev = {
            "checks": [{"name": "T-1 滚动因果截断校验", "passed": True}],
            "metrics": {"net_pnl_1x": 50000.0, "net_pnl": 42000.0, "top1_profit_share": 0.25},
            "data_source": "osc-wfo-universe120",
        }
        stage1 = {"sharpe": 0.95, "deflated_sharpe": 0.80, "max_drawdown": 0.10, "net_pnl_1_5x": 42000.0, "closed_trades": 60}
        tb = {"trials_used": 5, "soft_cap": 20, "budget_status": "healthy", "sharpe_haircut": 0.0}

        grad_smooth = evaluate_graduation_gate(
            quest=quest,
            candidate={"candidate_id": "c_sm", "verdict": "GO", "spec": base_spec, "evaluation": fake_ev},
            stage1_raw=stage1,
            trial_budget=tb,
            baselines=[],
        )
        grad_discrete = evaluate_graduation_gate(
            quest=quest,
            candidate={"candidate_id": "c_di", "verdict": "GO", "spec": {**base_spec, "dd_smooth_span": None, "dd_throttle_pct": 0.10}, "evaluation": fake_ev},
            stage1_raw=stage1,
            trial_budget=tb,
            baselines=[],
        )
        g3_sm = next(g for g in grad_smooth["gates"] if g["id"] == "G3")
        g3_di = next(g for g in grad_discrete["gates"] if g["id"] == "G3")
        self.assertEqual(g3_sm["status"], "pass")
        self.assertIn("dd_smooth_span", g3_sm["detail"])
        self.assertEqual(g3_di["status"], "conditional")

    def test_wfo_opt_cache_includes_stop_loss_and_supports_dataset_obj_routing(self):
        from collaboration.walk_forward_verifier import _simulate_walk_forward, verify_walk_forward

        ds = _synthetic_wfo_dataset()
        spec_a = {
            "pool_mode": "monthly_balanced",
            "opt_mode": "per_stock_shrunk",
            "strategy_style": "momentum",
            "pool_size": 9,
            "shrinkage": 0.45,
            "stop_loss_pct": 0.05,
        }
        spec_b = {**spec_a, "stop_loss_pct": 0.09}
        # Populate _WFO_OPT_CACHE with stop_loss=0.05, then verify stop_loss=0.09 stays 100% causal (no stale cache hit!)
        _simulate_walk_forward(ds, spec_a, cost_multiplier=1.0)
        quest = {
            "quest_id": "q_cache_reg",
            "domain": "strategy",
            "verifier_id": "walk_forward_v1",
            "verifier_config": {
                "dataset_path": "nonexistent_should_not_be_loaded.json",
                "dataset_obj": ds,
                "dataset_label": "SEALED_UNIT_ROUTE_TEST",
            },
            "gates": {"min_closed_trades": 5, "max_drawdown": 0.35},
        }
        ev = verify_walk_forward(spec_b, quest)
        self.assertEqual(ev["data_source"], "SEALED_UNIT_ROUTE_TEST")
        causality_checks = [c for c in ev["checks"] if "因果" in c["name"]]
        self.assertTrue(causality_checks and all(c["passed"] for c in causality_checks))

    def test_m600_csv_incremental_1day_append_with_bom_and_chinese_headers(self):
        from collaboration.strategy_factory import import_production_baseline_track, upsert_production_baseline

        with self.store._connection() as conn:
            bl = upsert_production_baseline(
                conn,
                {
                    "baseline_id": "bl_test_csv",
                    "strategy_uid": "STRAT-TEST-CSV-01",
                    "name": "Test CSV Baseline",
                    "style_scope": "osc",
                    "sharpe": 0.5,
                    "cagr_pct": 4.0,
                    "max_drawdown": 0.12,
                },
            )
            seed_rows = [
                {"date": f"2026-11-{d:02d}", "daily_return": 0.002 if d % 2 == 0 else -0.001, "segment": "STRICT_WFO_OOS"}
                for d in range(10, 20)
            ]
            r0 = import_production_baseline_track(
                conn, bl["baseline_id"], records=seed_rows, default_segment="STRICT_WFO_OOS", merge_mode="replace"
            )
            self.assertEqual(r0["total_points"], 10)

            # Append 2 live days with UTF-8 BOM, comment line, slash date, comma-formatted asset & Chinese headers
            live_csv = "\ufeff# comment line ignored\n交易日,总资产,阶段\n2026/11/20,\"200,000.00\",LIVE_REAL\n20261123,\"201,600.00\",LIVE_REAL\n"
            r1 = import_production_baseline_track(
                conn, bl["baseline_id"], csv_text=live_csv, default_segment="LIVE_REAL", merge_mode="append"
            )
            self.assertEqual(r1["imported_points"], 2)
            self.assertEqual(r1["total_points"], 12)
            self.assertEqual(r1["baseline"]["track_summary"]["wfo_days"], 10)
            self.assertEqual(r1["baseline"]["track_summary"]["live_days"], 2)

            # Append a SINGLE 1-day LIVE_REAL update (must succeed when merge_mode='append'!)
            one_day_csv = "\ufeffdate,daily_return\n2026-11-24,0.45%\n"
            r2 = import_production_baseline_track(
                conn, bl["baseline_id"], csv_text=one_day_csv, default_segment="LIVE_REAL", merge_mode="append"
            )
            self.assertEqual(r2["imported_points"], 1)
            self.assertEqual(r2["total_points"], 13)
            self.assertEqual(r2["baseline"]["track_summary"]["live_days"], 3)

    def test_wfo_oscillation_max_hold_days_is_strictly_causal(self):
        from collaboration.strategy_factory import build_optimizer_contract
        from collaboration.walk_forward_verifier import verify_walk_forward

        ds = _synthetic_wfo_dataset()
        quest = {
            "quest_id": "q_osc_mh",
            "domain": "strategy",
            "verifier_id": "walk_forward_v1",
            "verifier_config": {"dataset_obj": ds, "dataset_label": "SYNTH_OSC_MH"},
            "gates": {"min_closed_trades": 5, "max_drawdown": 0.35},
        }
        spec = {
            "pool_mode": "monthly_balanced",
            "opt_mode": "per_stock_shrunk",
            "strategy_style": "oscillation",
            "pool_size": 9,
            "shrinkage": 0.55,
            "w_mom": 0.15,
            "w_ma": 0.50,
            "w_vwap": -0.20,
            "w_quiet": 0.40,
            "dd_throttle_pct": None,
            "dd_smooth_span": 0.12,
            "dd_smooth_floor": 0.50,
            "max_hold_days": 15,
        }
        ev = verify_walk_forward(spec, quest)
        causality_checks = [c for c in ev["checks"] if "因果" in c["name"]]
        self.assertTrue(causality_checks and all(c["passed"] for c in causality_checks))
        contract = build_optimizer_contract(quest, {"spec": spec}, {"sharpe": 0.8})
        self.assertLessEqual(contract["dof_count"], 6)
        self.assertEqual(contract["fixed_overlay_params"]["max_hold_days"], 15)


if __name__ == "__main__":
    unittest.main()
