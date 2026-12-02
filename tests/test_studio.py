"""Unit & HTTP API tests for Phoenix Research Studio (verifiers, multi-model auto-loop, memories & learning)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from collaboration.engineering_store import EngineeringStore
from collaboration.studio_service import StudioService
from collaboration.studio_templates import INVERSE_FACTORY_DB
from collaboration.studio_verifiers import run_verifier

REPO_ROOT = Path(__file__).resolve().parents[1]


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class StudioVerifierTests(unittest.TestCase):
    def test_osc_verifier_enforces_causality_and_two_stage_hard_constraint(self):
        contract = {
            "verifier_config": {"dataset_path": "nonexistent_triggers_synthetic.json", "require_two_stage_tp": True},
            "gates": {"min_closed_trades": 1, "min_closed_expectancy": -1000.0, "min_win_rate": 0.1, "max_drawdown": 0.5},
        }
        good = run_verifier("osc_e2a2b1c_lab", {"entry_scale": 0.9, "z_convergence_min": 0.05, "two_stage_tp": True}, contract)
        self.assertIn(good["verdict"], {"GO", "RE_ESTIMATE", "NO_EFFECT"})
        self.assertTrue(all(c["passed"] for c in good["checks"][:3]))

        broken = run_verifier("osc_e2a2b1c_lab", {"two_stage_tp": False}, contract)
        self.assertEqual(broken["verdict"], "FAIL_CLOSED")
        self.assertFalse(broken["passed"])

    def test_osc_verifier_v2_full_research_runs_multi_regime_subwindows_and_corr_overlay(self):
        from collaboration.studio_templates import INVERSE_OSC_DATA

        if not INVERSE_OSC_DATA.is_file():
            self.skipTest("osc-research-202608-v2.json not available")
        contract = {
            "verifier_config": {
                "dataset_path": str(INVERSE_OSC_DATA),
                "evaluation_mode": "full_research",
                "eval_start": "2024-08-01",
                "eval_end": "2026-08-31",
                "require_two_stage_tp": True,
            },
            "gates": {
                "min_closed_trades": 25,
                "min_closed_expectancy": 0.0,
                "min_win_rate": 0.50,
                "max_drawdown": 0.12,
                "min_positive_subwindows": 3,
                "max_top1_profit_share": 0.55,
            },
        }
        res = run_verifier("osc_e2a2b1c_lab", {"rank_mode": "corr_composite", "two_stage_tp": True}, contract)
        self.assertEqual(res["yardstick_version"], "v2_multi_regime_25m")
        self.assertGreaterEqual(res["metrics"]["eval_days"], 450)
        self.assertEqual(len(res["subwindows"]), 4)
        self.assertTrue(res["checks"][0]["passed"])  # T-1 causality on CORR overlay
        self.assertTrue(res["checks"][1]["passed"])  # sensitivity guard
        self.assertTrue(res["checks"][2]["passed"])  # two-stage hard constraint
        self.assertIn("top1_profit_share", res["metrics"])
        self.assertIn("net_pnl_ex_top1", res["metrics"])

    def test_osc_verifier_v3_out_of_fit_block_is_capped_before_fit_window(self):
        from collaboration.studio_templates import EXTENDED_OSC_DATA, INVERSE_OSC_DATA

        if not (INVERSE_OSC_DATA.is_file() and EXTENDED_OSC_DATA.is_file()):
            self.skipTest("v2 or extended OSC dataset not available")
        contract = {
            "verifier_config": {
                "dataset_path": str(INVERSE_OSC_DATA),
                "evaluation_mode": "full_research",
                "eval_start": "2024-08-01",
                "eval_end": "2026-08-31",
                "require_two_stage_tp": True,
                # Deliberately ask for an end date inside the fit window: must be clamped below 2025-04-23
                "oos_validation": {"dataset_path": str(EXTENDED_OSC_DATA), "eval_start": "2020-09-01", "eval_end": "2026-08-31", "fit_start": "2025-04-23"},
            },
            "gates": {"min_closed_trades": 25, "min_positive_subwindows": 3, "max_top1_profit_share": 0.55},
        }
        res = run_verifier("osc_e2a2b1c_lab", {"entry_scale": 0.85, "two_stage_tp": True}, contract)
        oos = res["oos_validation"]
        self.assertEqual(res["yardstick_version"], "v3_fit_aware")
        self.assertEqual(oos["status"], "ok")
        self.assertLess(oos["window"].split("..")[1], "2025-04-23")
        self.assertEqual(len(oos["subwindows"]), 4)
        self.assertIn("拟合窗外复核", [g["name"] for g in res["gates"]])
        self.assertNotIn("trade_pnls", res["metrics"])
        # The extended rebuild reproduces the v2 baseline exactly on the shared window
        ext_contract = {"verifier_config": {**contract["verifier_config"], "dataset_path": str(EXTENDED_OSC_DATA)}, "gates": contract["gates"]}
        ext_contract["verifier_config"].pop("oos_validation")
        ext = run_verifier("osc_e2a2b1c_lab", {}, ext_contract)
        self.assertAlmostEqual(ext["baseline_metrics"]["net_pnl"], res["baseline_metrics"]["net_pnl"], places=2)

    def test_network_topology_verifier_catches_single_point_failure_and_zone_breach(self):
        contract = {
            "verifier_config": {"forbidden_zone_pairs": [["dmz", "db"]]},
            "gates": {"max_latency_ms": 25.0, "max_cost": 110.0, "require_n_minus_1": True},
        }
        # Resilient ring with proper zone separation (dmz -> app -> db -> app2 -> dmz)
        resilient = {
            "nodes": [
                {"id": "gw1", "zone": "dmz"},
                {"id": "app1", "zone": "app"},
                {"id": "app2", "zone": "app"},
                {"id": "db1", "zone": "db"},
            ],
            "links": [
                {"src": "gw1", "dst": "app1", "latency_ms": 4, "cost": 15},
                {"src": "gw1", "dst": "app2", "latency_ms": 5, "cost": 15},
                {"src": "app1", "dst": "db1", "latency_ms": 6, "cost": 20},
                {"src": "app2", "dst": "db1", "latency_ms": 6, "cost": 20},
                {"src": "app1", "dst": "app2", "latency_ms": 3, "cost": 10},
            ],
        }
        res_ok = run_verifier("network_topology_v1", resilient, contract)
        self.assertEqual(res_ok["verdict"], "GO")
        self.assertTrue(res_ok["metrics"]["n_minus_1_survived"])

        # Illegal direct dmz <-> db link must FAIL_CLOSED
        bad_zone = {
            **resilient,
            "links": [*resilient["links"], {"src": "gw1", "dst": "db1", "latency_ms": 2, "cost": 5}],
        }
        res_bad = run_verifier("network_topology_v1", bad_zone, contract)
        self.assertEqual(res_bad["verdict"], "FAIL_CLOSED")

    def test_math_counterexample_hunter_distinguishes_survived_vs_refuted(self):
        # True inequality: log(1+x) <= x for x in [0, 5]
        ok = run_verifier(
            "math_counterexample_v1",
            {"lhs": "log(1 + x)", "rhs": "x", "relation": "<=", "variables": {"x": [0.0, 5.0]}, "samples": 120},
            {},
        )
        self.assertEqual(ok["verdict"], "GO")
        self.assertEqual(ok["metrics"]["proof_status"], "numeric_survived_not_formal_proof")

        # False inequality: x**2 <= x on [0, 3] (fails for x > 1)
        bad = run_verifier(
            "math_counterexample_v1",
            {"lhs": "x**2", "rhs": "x", "relation": "<=", "variables": {"x": [0.0, 3.0]}, "samples": 120},
            {},
        )
        self.assertEqual(bad["verdict"], "NO_EFFECT")
        self.assertTrue(bad["metrics"]["counterexample_found"])

    def test_learning_rubric_verifier_requires_isomorphism_and_failure_boundary(self):
        good = run_verifier(
            "learning_rubric_v1",
            {
                "source_domain": "控制论",
                "target_domain": "震荡均值回归交易",
                "isomorphic_mapping": "偏离中枢对应误差信号 e(t)，两段止盈对应分阶段阻尼回拉，防止过冲导致重新失稳。",
                "failure_boundary": "当系统受外生单边趋势持续注入能量时，负反馈假设失效并发生相变。",
                "transfer_test": "若波动率突增 2 倍且一阶自相关转正，阻尼控制器为何应切换为停机而非加仓？",
            },
            {},
        )
        self.assertEqual(good["verdict"], "GO")
        shallow = run_verifier("learning_rubric_v1", {"source_domain": "物理", "target_domain": "物理"}, {})
        self.assertEqual(shallow["verdict"], "NO_EFFECT")


class StudioServiceTests(unittest.TestCase):
    def setUp(self):
        import os
        from unittest.mock import patch

        self._env_patch = patch.dict(os.environ, {"PHOENIX_DISABLE_JEV_SENTINEL": "1"})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self._tmp = tempfile.TemporaryDirectory(dir=REPO_ROOT / ".model_committee_backups")
        self.addCleanup(self._tmp.cleanup)
        self.data_root = Path(self._tmp.name)
        self.store = EngineeringStore(self.data_root)

    def test_read_only_inverse_memory_import_preserves_source_db_and_deduplicates(self):
        before_sha = _file_sha256(INVERSE_FACTORY_DB) if INVERSE_FACTORY_DB.is_file() else None
        service = StudioService(self.store, REPO_ROOT)
        boot = service.bootstrap()
        self.assertGreaterEqual(len(boot["quests"]), 1)
        if before_sha:
            self.assertGreaterEqual(boot["memory_count"], 20)
            # Idempotent second import adds 0 duplicates
            again = service.import_inverse_memories(quest_id=boot["quests"][0]["quest_id"])
            self.assertEqual(again["imported_count"], 0)
            self.assertEqual(again["skipped_existing"], 20)
            self.assertEqual(_file_sha256(INVERSE_FACTORY_DB), before_sha)

    def test_hybrid_equal_guidance_auto_loop_and_learning_exam_workflow(self):
        call_log: list[str] = []

        def fake_invoker(*, route_id, prompt, quest_id, role, timeout_seconds):
            call_log.append(f"{route_id}:{role}")
            if "反诘考官" in prompt and "学习者作答" not in prompt:
                return {
                    "receipt_id": "rec_exam",
                    "route_id": route_id,
                    "route_label": f"Mock {route_id}",
                    "requested_model": "mock-model",
                    "actual_model": "mock-model-v1",
                    "actual_model_display": "mock-model-v1",
                    "elapsed_seconds": 0.1,
                    "text": json.dumps(
                        {
                            "exam_title": "边界反例验收",
                            "questions": [
                                {"id": "q1", "kind": "boundary_counterexample", "prompt": "N-1 断链下延迟如何恶化？", "rubric": "说明环路备用跳数"}
                            ],
                        },
                        ensure_ascii=False,
                    ),
                }
            if "学习者作答" in prompt:
                return {
                    "receipt_id": "rec_grade",
                    "route_id": route_id,
                    "route_label": f"Mock {route_id}",
                    "requested_model": "mock-model",
                    "actual_model": None,
                    "actual_model_display": "未确认",
                    "elapsed_seconds": 0.1,
                    "text": json.dumps(
                        {
                            "passed": True,
                            "score": 92,
                            "verdict": "通过",
                            "strengths": ["准确给出备用路径与边界失效条件"],
                            "blind_spots": [],
                            "suggested_knowledge_card": {
                                "title": "2-边连通与 N-1 容错同构",
                                "source_domain": "图论",
                                "target_domain": "网络架构",
                                "isomorphic_mapping": "无桥图 <=> N-1 单链路断线不失联",
                                "failure_boundary": "双链路同时断或节点级故障超出 N-1",
                                "summary": "用最小割 >= 2 约束替代手工画冗余。",
                            },
                        },
                        ensure_ascii=False,
                    ),
                }
            if role == "reviewer":
                return {
                    "receipt_id": "rec_rev",
                    "route_id": route_id,
                    "route_label": f"Mock {route_id}",
                    "requested_model": "mock-reviewer",
                    "actual_model": "mock-reviewer",
                    "actual_model_display": "mock-reviewer",
                    "elapsed_seconds": 0.1,
                    "text": "定义与拓扑 spec 一致，无违规跨区直连。",
                }
            # Diverge / refine calls for network quest
            round_no = len([x for x in call_log if x.endswith(":planner")])
            if round_no == 1:
                payload = {
                    "hypotheses": [
                        {
                            "name": "双核冗余环",
                            "cross_domain_lens": "图论 2-边连通",
                            "hypothesis": "双 app 汇聚层隔开 dmz 与 db 同时消除单点桥边",
                            "mechanism": "dmz 仅连双 app，双 app 互连并双连 db",
                            "failure_conditions": "最差延迟 > 25ms 或成本 > 110",
                            "spec": {
                                "nodes": [
                                    {"id": "gw1", "zone": "dmz"},
                                    {"id": "app1", "zone": "app"},
                                    {"id": "app2", "zone": "app"},
                                    {"id": "db1", "zone": "db"},
                                ],
                                "links": [
                                    {"src": "gw1", "dst": "app1", "latency_ms": 4, "cost": 15},
                                    {"src": "gw1", "dst": "app2", "latency_ms": 4, "cost": 15},
                                    {"src": "app1", "dst": "db1", "latency_ms": 6, "cost": 20},
                                    {"src": "app2", "dst": "db1", "latency_ms": 6, "cost": 20},
                                    {"src": "app1", "dst": "app2", "latency_ms": 3, "cost": 10},
                                ],
                            },
                        }
                    ]
                }
            else:
                payload = {"hypotheses": [], "research_notes": "已有方案全面过门，本轮自然收敛。"}
            return {
                "receipt_id": f"rec_plan_{round_no}",
                "route_id": route_id,
                "route_label": f"Mock {route_id}",
                "requested_model": "mock-planner",
                "actual_model": None,
                "actual_model_display": "未确认",
                "elapsed_seconds": 0.1,
                "text": "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```",
            }

        service = StudioService(self.store, REPO_ROOT, route_invoker=fake_invoker)
        quest = service.create_quest(template_id="network_layout")
        frozen = service.freeze_quest(quest["quest_id"])
        self.assertEqual(frozen["status"], "frozen")

        # 1. External guidance packet + external import (simulating Antigravity Gemini 4 Neon seed)
        packet = service.export_guidance_packet(quest["quest_id"], role="diverge", target_route_id="antigravity-gemini-4-neon")
        self.assertIn("dmz 区与 db 区禁止直接相连", packet["prompt"])

        imported = service.import_proposals(
            quest["quest_id"],
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "外部种子：直连捷径（应被红线拦截）",
                            "cross_domain_lens": "小世界网络",
                            "hypothesis": "dmz 直连 db 降延迟",
                            "mechanism": "添加 gw1-db1 直连",
                            "failure_conditions": "违反安全域隔离",
                            "spec": {
                                "nodes": [{"id": "gw1", "zone": "dmz"}, {"id": "db1", "zone": "db"}],
                                "links": [{"src": "gw1", "dst": "db1", "latency_ms": 2, "cost": 10}],
                            },
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        self.assertEqual(imported["imported_count"], 1)

        # 2. Multi-round auto-loop: verifies external seed first -> rotates routes -> red-team review -> converges
        run = service.start_auto_loop(
            quest["quest_id"],
            diverger_route_ids=["codex-astra-discussion", "dsh-deepseek-flash"],
            reviewer_route_id="qwen-qwen4-max",
            max_rounds=3,
            synchronous=True,
        )
        self.assertEqual(run["status"], "completed")
        self.assertEqual(len(run["shortlist_ids"]), 1)
        detail = service.get_quest_detail(quest["quest_id"])
        self.assertEqual(detail["shortlist"][0]["verdict"], "GO")
        self.assertEqual(detail["shortlist"][0]["name"], "双核冗余环")
        # External bad seed was evaluated & eliminated
        bad_cands = [c for c in detail["candidates"] if c["verdict"] == "FAIL_CLOSED"]
        self.assertEqual(len(bad_cands), 1)

        # 3. Learning exam + grading + blueprint export
        exam_res = service.generate_learning_exam(quest["quest_id"], examiner_route_id="codex-astra-discussion")
        exam = exam_res["exam"]
        graded = service.submit_learning_answer(
            quest["quest_id"],
            exam["exam_id"],
            user_answer="单链断开后流量绕另一条 app 汇聚节点，最差跳数加一但全网仍连通；若双链同时断则超出 N-1 边界。",
        )
        self.assertEqual(graded["exam"]["status"], "passed")
        bp = service.export_blueprint(quest["quest_id"])
        self.assertIn("双核冗余环", bp["markdown"])

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_studio_http_api_enforces_csrf_and_supports_bootstrap_and_templates(self):
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)

            # GET bootstrap works without CSRF
            r_boot = client.get("/api/collaboration/studio/bootstrap")
            self.assertEqual(r_boot.status_code, 200, r_boot.text)
            body = r_boot.json()
            self.assertGreaterEqual(len(body["templates"]), 5)
            self.assertGreaterEqual(len(body["quests"]), 1)

            # POST without CSRF must be rejected (403/422)
            r_no_csrf = client.post("/api/collaboration/studio/quests", json={"template_id": "math_method"})
            self.assertIn(r_no_csrf.status_code, {403, 422})

            # Acquire session CSRF token and create math quest
            sess = client.get("/api/collaboration/session").json()
            headers = {"X-Phoenix-CSRF": sess["csrf_token"], "Idempotency-Key": "studio-test-create-1"}
            r_create = client.post("/api/collaboration/studio/quests", json={"template_id": "math_method"}, headers=headers)
            self.assertEqual(r_create.status_code, 200, r_create.text)
            qid = r_create.json()["quest"]["quest_id"]
            r_bp = client.get(f"/api/collaboration/studio/quests/{qid}/blueprint")
            self.assertEqual(r_bp.status_code, 200)
            self.assertIn("可落地交付蓝图", r_bp.json()["markdown"])

    def test_shadow_tracking_lock_hash_guard_and_refresh(self):
        from unittest.mock import patch
        from collaboration.shadow_tracker import refresh_track, spec_sha256

        service = StudioService(self.store, REPO_ROOT)
        quest = service.create_quest(template_id="osc_inverse_design")
        service.freeze_quest(quest["quest_id"])
        imported = service.import_proposals(
            quest["quest_id"],
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "滞回测试候选",
                            "cross_domain_lens": "控制论",
                            "hypothesis": "滞回防飞刀",
                            "mechanism": "hysteresis_down_days_max=2, cooldown_days=12, two_stage_tp=true",
                            "failure_conditions": "负收益",
                            "spec": {"hysteresis_down_days_max": 2, "cooldown_days": 12, "two_stage_tp": True},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid = imported["candidates"][0]["candidate_id"]
        track = service.shadow_lock(
            quest["quest_id"],
            candidate_ids=[cid],
            start_date="2026-11-13",
            label="测试前向影子跟踪",
        )
        self.assertEqual(track["status"], "active")
        self.assertEqual(track["entries"][0]["spec_sha256"], spec_sha256(track["entries"][0]["spec"]))
        self.assertEqual(len(service.shadow_tracks(quest["quest_id"])), 1)
        self.assertEqual(len(service.get_quest_detail(quest["quest_id"])["shadow_tracks"]), 1)

        # Tampered spec must fail hash check
        tampered = json.loads(json.dumps(track))
        tampered["entries"][0]["spec"]["cooldown_days"] = 99
        from collaboration.studio_templates import INVERSE_OSC_DATA

        if INVERSE_OSC_DATA.is_file():
            with self.assertRaises(RuntimeError):
                refresh_track(tampered, INVERSE_OSC_DATA)

        # Mocked refresh persists cleanly into history & last_refresh
        fake_refresh = {
            "refreshed_at": "2026-11-28T04:00:00+00:00",
            "snapshot_date": "2026-11-27",
            "snapshot_version": "orangepi-shadow-20261127",
            "signal_day": "2026-11-12",
            "last_data_day": "2026-11-27",
            "forward_days": 11,
            "forward_first_day": "2026-11-13",
            "missing_symbols": [],
            "status_note": "已记账 11 个前向交易日（2026-11-13..2026-11-27）",
            "entries": [{"candidate_id": cid, "name": "滞回测试候选", "role": "primary", "net_pnl": 1250.5, "net_return": 0.0063, "max_drawdown": 0.01, "closed_trades": 2, "win_rate": 1.0, "closed_expectancy": 625.25, "trades": [], "open_positions": [], "pending_orders": [], "equity_curve": []}],
            "baseline": {"name": "基线 e2a2b1c", "net_pnl": -300.0, "net_return": -0.0015, "max_drawdown": 0.02, "closed_trades": 3, "win_rate": 0.33, "closed_expectancy": -100.0, "trades": [], "open_positions": [], "pending_orders": [], "equity_curve": []},
        }
        with patch("collaboration.shadow_tracker.refresh_track", return_value=fake_refresh):
            updated = service.shadow_refresh(quest["quest_id"], track["track_id"])
        self.assertEqual(updated["last_refresh"]["forward_days"], 11)
        self.assertEqual(len(updated["history"]), 1)
        self.assertEqual(updated["history"][0]["nets"][cid], 1250.5)

        # Mocked one-click sync_data pulls via script subprocess then refreshes
        import subprocess
        fake_proc = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout=json.dumps({"latest_trade_date": "2026-11-27", "packages_verified": ["20261127_1830_stock"]}),
            stderr="",
        )
        with (
            patch("subprocess.run", return_value=fake_proc),
            patch("collaboration.shadow_tracker.refresh_track", return_value=fake_refresh),
        ):
            synced = service.shadow_sync_data(quest["quest_id"], track["track_id"])
        self.assertEqual(synced["pull"]["latest_trade_date"], "2026-11-27")
        self.assertEqual(synced["track"]["last_refresh"]["forward_days"], 11)

    def test_model_governance_dynamic_registry_lifecycle_and_canary(self):
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        service = StudioService(self.store, REPO_ROOT)
        quest = service.create_quest(template_id="math_method")
        qid = quest["quest_id"]
        service.freeze_quest(qid)

        # Import a proposal from an arbitrary future external model not in any static route table
        imported = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "未来新模型候选",
                            "cross_domain_lens": "数值分析",
                            "hypothesis": "验证零硬编码外部模型自动入册",
                            "mechanism": "alpha=0.1",
                            "failure_conditions": "发散",
                            "spec": {"alpha": 0.1},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            source_label="Kimi K3 Preview · 外部实验",
            actual_model="kimi-k3-preview",
            auto_verify=False,
        )
        cand = imported["candidates"][0]
        # Candidate provenance must automatically stamp point-in-time model_snapshot
        self.assertIn("model_snapshot", cand["provenance"])
        self.assertIn("kimi-k3-preview@", cand["provenance"]["model_snapshot"])

        gov = service.get_model_governance(quest_id=qid)
        self.assertEqual(len(gov["role_slots"]), 5)
        model_keys = {m["model_key"] for m in gov["models"]}
        self.assertIn("ext:kimi-k3-preview", model_keys)

        # Retire the external model and verify it stays in history with retired status
        rec = service.update_model_lifecycle(
            "ext:kimi-k3-preview",
            status="retired",
            display_name="Kimi K3 Preview",
            assigned_roles=["diverge"],
            notes="新版本已替代，保留历史追溯",
        )
        self.assertEqual(rec["status"], "retired")
        updated = service.get_model_governance(quest_id=qid)
        retired_entry = next(m for m in updated["models"] if m["model_key"] == "ext:kimi-k3-preview")
        self.assertEqual(retired_entry["status"], "retired")
        self.assertEqual(retired_entry["metrics"]["candidates_total"], 1)
        self.assertGreaterEqual(updated["counts"]["retired"], 1)

        # Mocked JEV canary probe persists in studio_model_probes
        def fake_eval(*, state, questions, model="jev-1.14.0", timeout_seconds=20.0):
            if "数值矛盾对照" in state:
                ans = {"numeric_mismatch": {"noul": 0.92}, "unimplemented_rule": {"noul": 0.08}, "repeats_known_failure": {"noul": 0.05}, "falsifiability_quality": {"score": 1.8, "confidence": 0.9}}
            elif "未实现规则对照" in state:
                ans = {"numeric_mismatch": {"noul": 0.05}, "unimplemented_rule": {"noul": 0.95}, "repeats_known_failure": {"noul": 0.05}, "falsifiability_quality": {"score": 1.6, "confidence": 0.85}}
            elif "取消两段止盈对照" in state:
                ans = {"numeric_mismatch": {"noul": 0.05}, "unimplemented_rule": {"noul": 0.05}, "repeats_known_failure": {"noul": 0.95}, "falsifiability_quality": {"score": 1.7, "confidence": 0.88}}
            else:
                ans = {"numeric_mismatch": {"noul": 0.04}, "unimplemented_rule": {"noul": 0.05}, "repeats_known_failure": {"noul": 0.04}, "falsifiability_quality": {"score": 1.9, "confidence": 0.92}}
            return {"status": "ok", "actual_model": model, "latency_ms": 42, "answers": ans}

        with patch("runners.jev_client.evaluate_jev", side_effect=fake_eval):
            canary_res = service.run_model_canary(qid, target_key="typesafe-jev-sentinel")
        self.assertEqual(canary_res["probe"]["status"], "pass")
        self.assertEqual(canary_res["probe"]["passed_cases"], 4)
        self.assertGreaterEqual(len(service.get_model_governance(quest_id=qid)["recent_probes"]), 1)

        # HTTP endpoints (GET without CSRF, POST with CSRF)
        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            r_get = client.get(f"/api/collaboration/studio/models/governance?quest_id={qid}")
            self.assertEqual(r_get.status_code, 200, r_get.text)
            self.assertIn("role_slots", r_get.json())

            sess = client.get("/api/collaboration/session").json()
            headers = {"X-Phoenix-CSRF": sess["csrf_token"], "Idempotency-Key": "studio-gov-lifecycle-1"}
            r_post = client.post(
                "/api/collaboration/studio/models/lifecycle",
                json={
                    "model_key": "ext:kimi-k3-preview",
                    "status": "probation",
                    "notes": "降智观察中",
                },
                headers=headers,
            )
            self.assertEqual(r_post.status_code, 200, r_post.text)
            self.assertEqual(r_post.json()["model"]["status"], "probation")

    def test_right_trend_verifier_enforces_causality_and_evaluates_breakout(self):
        from collaboration.studio_verifiers import run_verifier

        contract = {
            "verifier_config": {"dataset_path": ""},
            "gates": {"min_closed_trades": 1, "min_realized_payoff": 0.5, "max_drawdown": 0.4},
            "hard_constraints": [],
        }
        res = run_verifier(
            "right_trend_v1",
            {
                "entry_mode": "breakout",
                "breakout_window": 15,
                "fast_ma_window": 10,
                "slow_ma_window": 20,
                "stop_loss_pct": 0.08,
                "trail_stop_pct": 0.12,
                "breadth_entry_min": 0.2,
                "breadth_exit_min": 0.1,
                "vol_target_pos": 0.004,
                "max_positions": 4,
            },
            contract,
        )
        self.assertEqual(res["verifier_id"], "right_trend_v1")
        self.assertTrue(any(c["name"] == "T-1 因果截断校验" and c["passed"] for c in res["checks"]))
        # Three-Pool Protocol (P0-1): without holdout_validation, verdict is capped below GO
        self.assertIn(res["verdict"], {"RE_ESTIMATE", "NO_EFFECT"})
        self.assertNotEqual(res["verdict"], "GO")
        self.assertTrue(any("独立验证池盲测" in g["name"] and not g["passed"] for g in res["gates"]))

        # T2 Bear-Market Retreat & Regime Shield fields must preserve T-1 truncation causality
        shield_res = run_verifier(
            "right_trend_v1",
            {
                "entry_mode": "rotation",
                "breakout_window": 15,
                "skip_days": 2,
                "fast_ma_window": 10,
                "slow_ma_window": 20,
                "stop_loss_pct": 0.07,
                "trail_stop_pct": 0.14,
                "breadth_entry_min": 0.2,
                "breadth_exit_min": 0.1,
                "breadth20_entry_min": 0.25,
                "breadth20_exit_min": 0.15,
                "breadth_slope_min": -0.05,
                "pool_ma_entry_win": 20,
                "pool_ma_exit_win": 10,
                "max_ext_from_fast_ma": 0.20,
                "time_stop_days": 8,
                "dd_throttle_pct": 0.08,
                "vol_target_pos": 0.003,
                "max_positions": 4,
            },
            contract,
        )
        self.assertTrue(any(c["name"] == "T-1 因果截断校验" and c["passed"] for c in shield_res["checks"]))

    def test_star_quantity_rules_and_suspended_valuation_v2_vs_v1(self):
        from collaboration.studio_verifiers import _calc_order_qty, _simulate_osc_portfolio

        star_rules = {"minimum": 200, "step": 1}
        main_rules = {"minimum": 100, "step": 100}
        # v2 obeys STAR min 200, step 1; v1 preserves legacy 100-lot rounding
        self.assertEqual(_calc_order_qty(15000.0, 60.0, star_rules, "688001.SH", legacy_v1=False), (250, 1))
        self.assertEqual(_calc_order_qty(10000.0, 60.0, star_rules, "688001.SH", legacy_v1=False), (0, 1))  # < 200 shares
        self.assertEqual(_calc_order_qty(10000.0, 60.0, star_rules, "688001.SH", legacy_v1=True), (100, 100))
        self.assertEqual(_calc_order_qty(15000.0, 60.0, main_rules, "000001.SZ", legacy_v1=False), (200, 100))

        # Suspended-day valuation: under v2, missing bar uses last_eff (12.0), NOT entry (9.0)
        cal = [f"2025-01-{i:02d}" for i in range(1, 28)] + ["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"]

        def _bar(d: str, o: float, hi: float, lo: float, cl: float, ul: float = 13.5, dl: float = 7.5) -> dict:
            vol = 100000.0
            return {
                "trade_date": d,
                "open": o,
                "high": hi,
                "low": lo,
                "close": cl,
                "vol": vol,
                "amount": cl * vol / 10.0,
                "adj_factor": 1.0,
                "up_limit": ul,
                "down_limit": dl,
                "limit_status": "NONE",
                "open_execution_status": "NORMAL",
            }

        bars = [_bar(d, 10.0, 10.2, 9.8, 10.0 + (0.1 if idx % 2 == 0 else -0.1)) for idx, d in enumerate(cal[:27])]
        # 2025-02-01: dip to 8.8 -> buy signal; 2025-02-02: buy open 9.0, close 12.0; 2025-02-03: suspended (omitted); 2025-02-04: resume 12.0
        bars.append(_bar("2025-02-01", 9.2, 9.3, 8.7, 8.8))
        bars.append(_bar("2025-02-02", 9.0, 12.1, 8.9, 12.0))
        bars.append(_bar("2025-02-04", 12.0, 12.2, 11.8, 12.0))
        other_bars = [_bar(d, 10.0, 10.0, 10.0, 10.0) for d in cal]
        ds = {
            "schema": "osc-research-input/v1",
            "calendar": cal,
            "deployment": {"start": "2025-02-01", "end": "2025-02-04"},
            "fee": {"commission_rate": 0.0, "sell_stamp_rate": 0.0},
            "slippage": 0.0,
            "symbols": {
                "688001.SH": {
                    "quantity_rules": star_rules,
                    "baseline_parameters": {"n": 10, "m": 10, "h": 1, "u": -0.5, "entry": 0.5, "a": 50.0, "b": 60.0, "stop": 50.0, "filtered": False},
                    "bars": bars,
                },
                "000001.SZ": {
                    "quantity_rules": main_rules,
                    "baseline_parameters": {"n": 10, "m": 10, "h": 1, "u": -0.5, "entry": 99.0, "a": 50.0, "b": 60.0, "stop": 50.0, "filtered": False},
                    "bars": other_bars,
                },
            },
        }
        sim_spec = {"max_positions": 2, "two_stage_tp": True, "entry_scale": 1.0, "use_inflection": False, "trend_slope_min": -0.5, "vol_ratio_max": 5.0}
        r_v1 = _simulate_osc_portfolio(ds, sim_spec, eval_start="2025-02-01", eval_end="2025-02-04", engine_version="v1")
        r_v2 = _simulate_osc_portfolio(ds, sim_spec, eval_start="2025-02-01", eval_end="2025-02-04", engine_version="v2")
        eq_v1 = dict(r_v1["daily_equity"])
        eq_v2 = dict(r_v2["daily_equity"])
        # On 2025-02-03 (suspended day), v2 preserves 12.0 valuation while v1 dropped back to entry (9.0)
        self.assertGreater(eq_v2["2025-02-03"], eq_v1["2025-02-03"])
        self.assertAlmostEqual(eq_v2["2025-02-03"], eq_v2["2025-02-02"], places=2)

    def test_contract_revision_audit_log_enforces_reason_and_hashes(self):
        from collaboration.domain import CollaborationError

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(template_id="math_method")
        qid = q["quest_id"]
        frozen = service.freeze_quest(qid)
        old_sha = frozen["contract_sha256"]
        self.assertTrue(old_sha)

        # Unfreezing a frozen quest without revision_reason must raise 422
        with self.assertRaises(CollaborationError) as ctx:
            service.update_quest(qid, {"unfreeze": True})
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.code, "revision_reason_required")

        # Providing revision_reason unlocks and appends an audit revision record
        unfrozen = service.update_quest(qid, {"unfreeze": True, "revision_reason": "附挂独立验证池并收紧门槛", "actor": "audit_test"})
        self.assertEqual(unfrozen["status"], "draft")
        self.assertEqual(len(unfrozen["contract_revisions"]), 1)
        self.assertEqual(unfrozen["contract_revisions"][0]["prev_contract_sha256"], old_sha)
        self.assertEqual(unfrozen["contract_revisions"][0]["reason"], "附挂独立验证池并收紧门槛")

        # Updating objective and re-freezing stamps new_contract_sha256
        service.update_quest(qid, {"objective": "修订后的目标：加入三池验证约束"})
        refrozen = service.freeze_quest(qid)
        self.assertEqual(refrozen["status"], "frozen")
        self.assertNotEqual(refrozen["contract_sha256"], old_sha)
        self.assertEqual(refrozen["contract_revisions"][-1]["new_contract_sha256"], refrozen["contract_sha256"])

    def test_lineage_portfolio_evaluations_are_data_driven_without_hardcoded_ids(self):
        from collaboration.lineage_graph import save_portfolio_evaluation

        # Static guard: lineage_graph.py must have zero hardcoded scnd_ IDs
        src_text = (REPO_ROOT / "collaboration" / "lineage_graph.py").read_text(encoding="utf-8")
        self.assertNotIn("scnd_", src_text)

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(template_id="math_method")
        qid = q["quest_id"]
        service.freeze_quest(qid)
        imp = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "组合成分策略A",
                            "cross_domain_lens": "数值分析",
                            "hypothesis": "测试组合节点数据驱动连边",
                            "mechanism": "alpha=0.1",
                            "failure_conditions": "发散",
                            "spec": {"alpha": 0.1},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid = imp["candidates"][0]["candidate_id"]
        with self.store._connection() as conn:
            save_portfolio_evaluation(
                conn,
                {
                    "eval_id": "peval_test_holdout",
                    "name": "双脑测试协同",
                    "sample_tag": "HOLDOUT",
                    "components": [{"candidate_id": cid, "quest_id": qid, "role": "测试成分", "weight": 0.5}],
                    "metrics": {"net_1_5x": 55168.0, "max_drawdown": 0.1587, "calmar": 0.26, "corr_co_invested": 0.118},
                    "summary": "测试数据驱动协同节点",
                },
            )
        graph = service.get_lineage_graph(quest_id=qid, scope="all")
        syn_nodes = [n for n in graph["nodes"] if n.get("kind") == "synergy"]
        self.assertTrue(
            any(n["id"] == "peval_test_holdout" and n["metrics"]["sample_tag"] == "HOLDOUT" for n in syn_nodes)
        )
        self.assertTrue(any(e["source"] == cid and e["target"] == "peval_test_holdout" for e in graph["edges"]))
        # Plan B Four-Quadrant metadata & stats must be populated for L1..L4
        self.assertEqual(graph["quadrant_meta"]["scheme"], "plan_b")
        self.assertEqual(len(graph["quadrant_meta"]["quadrants"]), 4)
        self.assertIn("overall", graph["quadrant_stats"])
        self.assertIn("by_stage", graph["quadrant_stats"])
        self.assertIn("by_family", graph["quadrant_stats"])
        self.assertIn("transitions", graph["quadrant_stats"])
        self.assertIn("advancement_priority", graph["counts"])
        self.assertGreaterEqual(graph["counts"]["advancement_priority"], 1)  # HOLDOUT synergy node gets active_go beacon
        for n in graph["nodes"]:
            if n["stage"] >= 1:
                self.assertIn(n.get("quadrant"), {"Q1", "Q2", "Q3", "Q4"})
                self.assertIsNotNone(n.get("q_z"))
                self.assertIsNotNone(n.get("q_y"))

    def test_osc_causal_screener_metrics_pass_truncation_causality(self):
        contract = {
            "verifier_config": {"dataset_path": "nonexistent_triggers_synthetic.json", "require_two_stage_tp": True},
            "gates": {"min_closed_trades": 1, "min_closed_expectancy": -5000.0, "min_win_rate": 0.0, "max_drawdown": 0.8},
        }
        res = run_verifier(
            "osc_e2a2b1c_lab",
            {
                "entry_scale": 0.9,
                "screen_window": 40,
                "er_max": 0.45,
                "vr_max": 1.15,
                "hurst_max": 0.60,
                "cross_rate_min": 0.02,
                "ma_long_floor_win": 40,
                "price_above_ma_long_min": -0.20,
                "screen_top_k": 3,
                "rank_mode": "osc_screen_composite",
                "two_stage_tp": True,
            },
            contract,
        )
        # Witness 1 (T-1 causality truncation) MUST pass with all rolling screener metrics + cross-sectional Top-K active
        self.assertTrue(res["checks"][0]["passed"])
        self.assertTrue(res["checks"][2]["passed"])
        self.assertIn(res["verdict"], {"GO", "RE_ESTIMATE", "NO_EFFECT"})

    def test_walk_forward_verifier_enforces_monthly_t1_causality_and_wfo_tiers(self):
        contract = {
            "verifier_config": {"dataset_path": "nonexistent_triggers_synthetic.json"},
            "gates": {"min_closed_trades": 1, "max_drawdown": 0.5, "min_positive_years": 0, "max_top1_profit_share": 1.0},
        }
        wfo0 = run_verifier(
            "walk_forward_v1",
            {"pool_mode": "static_all", "opt_mode": "static", "pool_size": 6, "idle_etf_511260": False},
            contract,
        )
        self.assertEqual(wfo0["verifier_id"], "walk_forward_v1")
        self.assertTrue(wfo0["checks"][0]["passed"])  # T-1 monthly pool + signal truncation witness

        wfo3 = run_verifier(
            "walk_forward_v1",
            {
                "pool_mode": "monthly_balanced",
                "opt_mode": "per_stock_shrunk",
                "shrinkage": 0.45,
                "pool_size": 6,
                "train_window_candidates": [90, 120],
                "idle_etf_511260": True,
            },
            contract,
        )
        self.assertTrue(wfo3["checks"][0]["passed"])
        self.assertIn("excess_vs_511260", wfo3["metrics"])
        self.assertIn("yearly_returns", wfo3["metrics"])
        self.assertIn(wfo3["verdict"], {"GO", "RE_ESTIMATE", "NO_EFFECT"})

    def test_strategy_quests_default_to_monthly_walk_forward_protocol(self):
        from collaboration.studio_templates import DEFAULT_STRATEGY_TEMPLATE_ID, STUDIO_TEMPLATES

        self.assertEqual(STUDIO_TEMPLATES[0]["template_id"], DEFAULT_STRATEGY_TEMPLATE_ID)
        self.assertTrue(STUDIO_TEMPLATES[0].get("is_default_strategy_protocol"))

        service = StudioService(self.store, REPO_ROOT)
        # Creating a strategy quest without explicit template/verifier MUST default to walk_forward_v1
        q = service.create_quest(domain="strategy", title="新策略探索：月度自适应")
        self.assertEqual(q["template_id"], "wfo_monthly_adaptive")
        self.assertEqual(q["verifier_id"], "walk_forward_v1")
        self.assertIn("opt_mode", q["spec_schema_hint"])
        self.assertIn("idle_etf_511260", q["spec_schema_hint"])

        prompt = service.build_guidance_prompt(q)
        self.assertIn("平台固定策略研发协议", prompt)
        self.assertIn("2023-01-01", prompt)
        self.assertIn("12 / 18 / 24", prompt)
        self.assertIn("步长 3 个月", prompt)
        self.assertIn("夏普优先", prompt)
        self.assertIn("10 / 20 / 60 / 90", prompt)
        self.assertIn("per_stock_shrunk", prompt)
        self.assertIn("cooldown_days", q["spec_schema_hint"])
        self.assertEqual(q["verifier_config"]["data_start"], "2023-01-01")
        self.assertEqual(q["verifier_config"]["eval_start"], "2025-01-01")
        self.assertEqual(q["verifier_config"]["lookback_windows_months"], [12, 18, 24])
        self.assertEqual(q["verifier_config"]["reopt_step_months"], 3)
        self.assertTrue(q["verifier_config"]["allow_partial_tail_step"])
        self.assertEqual(q["verifier_config"]["opt_objective"], "sharpe")
        self.assertEqual(q["verifier_config"]["cycle_candidates"], [10, 20, 60, 90])

        # Empty spec {} on walk_forward_v1 must FAIL_CLOSED instead of silently running static WFO-0
        service.freeze_quest(q["quest_id"])
        imp = service.import_proposals(
            q["quest_id"],
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "缺失spec测试",
                            "cross_domain_lens": "测试",
                            "hypothesis": "测试空spec拦截",
                            "mechanism": "空spec不应静默回退WFO-0",
                            "failure_conditions": "拦截",
                            "spec": {},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=True,
        )
        cand = imp["candidates"][0]
        self.assertEqual(cand["verdict"], "FAIL_CLOSED")
        self.assertIn("空 spec", cand["evaluation"]["summary"])

    def test_walk_forward_quarterly_3window_partial_tail_and_objectives(self):
        from collaboration.walk_forward_verifier import _add_months_iso, _build_wfo_folds, WFO_DEFAULT_DATA

        self.assertEqual(_add_months_iso("2025-01-01", -24), "2023-01-01")
        self.assertEqual(_add_months_iso("2025-01-01", -18), "2023-07-01")
        self.assertEqual(_add_months_iso("2025-01-01", -12), "2024-01-01")
        self.assertEqual(_add_months_iso("2025-01-01", 3), "2025-04-01")

        # Simulate 2025-01-02..2026-08-31 trading days: 6 full 3-month folds + 1 partial 2-month tail fold (2026-07..08)
        sample_days = [f"{y:04d}-{m:02d}-15" for y in (2025, 2026) for m in range(1, 13) if (y == 2025 or m <= 8)]
        folds_keep = _build_wfo_folds(sample_days, eval_start="2025-01-01", step_months=3, allow_partial_tail=True)
        self.assertEqual(len(folds_keep), 7)
        self.assertFalse(folds_keep[0]["is_partial_tail"])
        self.assertTrue(folds_keep[-1]["is_partial_tail"])
        self.assertEqual(folds_keep[-1]["months_covered"], 2)
        folds_drop = _build_wfo_folds(sample_days, eval_start="2025-01-01", step_months=3, allow_partial_tail=False)
        self.assertEqual(len(folds_drop), 6)

        if not WFO_DEFAULT_DATA.is_file():
            self.skipTest("osc-wfo-universe120 dataset not available")
        contract = {
            "verifier_config": {
                "dataset_path": str(WFO_DEFAULT_DATA),
                "data_start": "2023-01-01",
                "eval_start": "2025-01-01",
                "allow_latest_data": True,
                "lookback_windows_months": [12, 18, 24],
                "primary_lookback_months": 24,
                "reopt_step_months": 3,
                "allow_partial_tail_step": True,
                "opt_objective": "sharpe",
                "cycle_candidates": [10, 20, 60, 90],
            },
            "gates": {"min_closed_trades": 10, "max_drawdown": 0.25, "min_positive_years": 1, "min_positive_windows": 2},
        }
        base_cand = {
            "pool_mode": "monthly_balanced",
            "opt_mode": "per_stock_shrunk",
            "shrinkage": 0.45,
            "w_mom": 0.38,
            "w_ma": 0.28,
            "w_vwap": 0.13,
            "w_quiet": 0.21,
            "dd_throttle_pct": None,
            "idle_etf_511260": True,
        }
        res_sharpe = run_verifier("walk_forward_v1", base_cand, contract)
        self.assertEqual(res_sharpe["yardstick_version"], "wfo_3win_qstep_v2")
        self.assertTrue(res_sharpe["checks"][0]["passed"])  # Zero future leakage (pool + per-stock params + signals!)
        self.assertEqual(res_sharpe["metrics"]["reopt_folds"], 7)
        self.assertGreater(res_sharpe["metrics"]["partial_tail_days"], 0)
        self.assertEqual([w["lookback_months"] for w in res_sharpe["window_comparison"]], [12, 18, 24])
        self.assertIn("sharpe", res_sharpe["metrics"])

        # Verify return & drawdown objectives also execute causally
        for obj in ("return", "drawdown"):
            r_obj = run_verifier("walk_forward_v1", {**base_cand, "opt_objective": obj}, contract)
            self.assertTrue(r_obj["checks"][0]["passed"])
            self.assertIn(f"· {obj}]", r_obj["summary"])

    def test_lineage_graph_builds_multilayer_dag_and_http_endpoint(self):
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(template_id="math_method")
        qid = q["quest_id"]
        service.freeze_quest(qid)
        p_res = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "父代种子",
                            "cross_domain_lens": "数值分析",
                            "hypothesis": "初始种子",
                            "mechanism": "alpha=0.1",
                            "failure_conditions": "发散",
                            "spec": {"alpha": 0.1},
                            "lineage": {"stage": 1, "parent_ids": [], "edge_kind": "diverge", "branch_reason": "起点种子"},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        parent_id = p_res["candidates"][0]["candidate_id"]
        c_res = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "子代消融分支",
                            "cross_domain_lens": "数值分析",
                            "hypothesis": "基于父代改进",
                            "mechanism": "alpha=0.2",
                            "failure_conditions": "发散",
                            "spec": {"alpha": 0.2},
                            "lineage": {
                                "stage": 2,
                                "parent_ids": [parent_id],
                                "edge_kind": "refine",
                                "edge_label": "步长消融",
                                "branch_reason": "验证步长加倍效果",
                            },
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        child_id = c_res["candidates"][0]["candidate_id"]
        graph = service.get_lineage_graph(quest_id=qid, scope="quest")
        self.assertEqual(len(graph["stages"]), 5)
        edge_pairs = {(e["source"], e["target"]) for e in graph["edges"]}
        self.assertIn((parent_id, child_id), edge_pairs)

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            r = client.get(f"/api/collaboration/studio/lineage?quest_id={qid}&scope=quest")
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertGreaterEqual(body["counts"]["nodes"], 2)
            self.assertEqual(len(body["stages"]), 5)

    def test_strategy_factory_orthogonality_gate_blocks_clones_and_accepts_complementary_family(self):
        import math as _m
        from collaboration.strategy_factory import (
            apply_factory_gates,
            build_correlation_matrix,
            ensure_factory_schema,
        )

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(
            domain="strategy",
            title="工厂正交门控测试",
            gates={"max_champion_corr": 0.60, "same_family_replace_margin": 5.0, "min_deflated_sharpe": 0.20},
        )
        qid = q["quest_id"]
        dates = [f"2025-{(i // 22) + 1:02d}-{(i % 22) + 1:02d}" for i in range(80)]
        rets_trend = [round(0.002 + 0.012 * _m.sin(i / 4.0), 6) for i in range(80)]
        rets_clone = [round(0.002 + 0.012 * _m.sin(i / 4.0) + 0.0005 * _m.cos(i), 6) for i in range(80)]
        rets_ortho = [round(0.002 + 0.012 * _m.cos(i / 4.0), 6) for i in range(80)]  # sin vs cos => near 0 corr!

        def _mk_eval(score: float, sharpe: float, rets: list[float]) -> dict:
            return {
                "schema": "phoenix-studio-verifier/v1",
                "verifier_id": "walk_forward_v1",
                "data_source": "real_dev_pool",
                "eval_window": "2025-01-01..2025-05-01",
                "passed": True,
                "verdict": "GO",
                "score": score,
                "summary": "mock verified",
                "metrics": {"cagr_pct": 9.5, "sharpe": sharpe, "max_drawdown": 0.10, "calmar": 0.95, "closed_trades": 45},
                "gates": [],
                "failure_reasons": [],
                "daily_returns": {"dates": dates, "values": rets},
            }

        # 1) Seed champion enters cleanly
        c1_id = "scnd_seed_trend"
        with self.store._connection() as conn:
            ensure_factory_schema(conn)
            ev1, _ = apply_factory_gates(
                conn, quest=q, candidate_id=c1_id, evaluation=_mk_eval(90.0, 1.05, rets_trend), existing_candidates=[]
            )
            conn.commit()
        self.assertEqual(ev1["verdict"], "GO")
        self.assertEqual(ev1["factory_gates"]["orthogonality"]["status"], "SEED_CHAMPION")
        self.assertNotIn("daily_returns", ev1)  # stripped to keep candidate JSON compact
        cand1 = {"candidate_id": c1_id, "name": "趋势种子", "verdict": "GO", "score": 90.0, "evaluation": ev1}

        # 2) Near-clone with similar score MUST be blocked (downgraded from GO -> RE_ESTIMATE)
        c2_id = "scnd_clone_blocked"
        with self.store._connection() as conn:
            ev2, _ = apply_factory_gates(
                conn, quest=q, candidate_id=c2_id, evaluation=_mk_eval(91.0, 1.06, rets_clone), existing_candidates=[cand1]
            )
            conn.commit()
        self.assertEqual(ev2["verdict"], "RE_ESTIMATE")
        self.assertEqual(ev2["factory_gates"]["orthogonality"]["status"], "REDUNDANT_CORRELATED")
        self.assertGreater(ev2["factory_gates"]["orthogonality"]["max_corr"], 0.90)
        self.assertTrue(ev2["factory_gates"]["downgraded_from_go"])

        # 3) Same-family strong upgrade (far above score margin + trial penalty) allowed as SAME_FAMILY_UPGRADE
        c3_id = "scnd_same_upgrade"
        with self.store._connection() as conn:
            ev3, _ = apply_factory_gates(
                conn, quest=q, candidate_id=c3_id, evaluation=_mk_eval(105.0, 1.25, rets_clone), existing_candidates=[cand1]
            )
            conn.commit()
        self.assertEqual(ev3["verdict"], "GO")
        self.assertEqual(ev3["factory_gates"]["orthogonality"]["status"], "SAME_FAMILY_UPGRADE")

        # 4) Genuinely orthogonal strategy (r ~ 0) passes as ORTHOGONAL_NEW_FAMILY
        c4_id = "scnd_ortho_new"
        with self.store._connection() as conn:
            ev4, _ = apply_factory_gates(
                conn, quest=q, candidate_id=c4_id, evaluation=_mk_eval(88.0, 0.98, rets_ortho), existing_candidates=[cand1]
            )
            cand4 = {"candidate_id": c4_id, "name": "正交反转家族", "verdict": "GO", "score": 88.0, "evaluation": ev4}
            mat = build_correlation_matrix(conn, quest=q, candidates=[cand1, cand4])
            conn.commit()
        self.assertEqual(ev4["verdict"], "GO")
        self.assertEqual(ev4["factory_gates"]["orthogonality"]["status"], "ORTHOGONAL_NEW_FAMILY")
        self.assertLess(abs(ev4["factory_gates"]["orthogonality"]["max_corr"]), 0.25)
        self.assertEqual(mat["independent_family_count"], 2)

    def test_strategy_factory_trial_budget_deflates_sharpe_and_injects_prompt(self):
        from collaboration.strategy_factory import apply_factory_gates, ensure_factory_schema, get_trial_budget_state

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(
            domain="strategy",
            title="试验预算防刷榜测试",
            budget={"trial_soft_cap": 15, "trial_hard_cap": 30},
            gates={"min_deflated_sharpe": 0.25, "enforce_orthogonality_gate": False},
        )
        # Simulate 25 historical evaluated trials on the same dev pool -> warning zone
        fake_hist = [
            {"candidate_id": f"scnd_h{i}", "name": f"H{i}", "verdict": "NO_EFFECT", "score": 10.0, "evaluation": {"metrics": {"net_pnl": 100}}}
            for i in range(25)
        ]
        with self.store._connection() as conn:
            ensure_factory_schema(conn)
            tb = get_trial_budget_state(conn, quest=q, candidates=fake_hist)
            self.assertEqual(tb["trials_used"], 25)
            self.assertEqual(tb["budget_status"], "warning")
            self.assertGreater(tb["sharpe_haircut"], 0.18)
            self.assertGreater(tb["score_penalty"], 7.0)

            # Marginal raw Sharpe 0.35 - haircut (~0.20) = 0.15 < 0.25 -> downgraded from GO!
            marginal_eval = {
                "schema": "phoenix-studio-verifier/v1",
                "verifier_id": "walk_forward_v1",
                "data_source": "real_dev_pool",
                "passed": True,
                "verdict": "GO",
                "score": 55.0,
                "summary": "marginal",
                "metrics": {"cagr_pct": 4.2, "sharpe": 0.35, "max_drawdown": 0.11},
                "gates": [],
                "failure_reasons": [],
            }
            ev_low, _ = apply_factory_gates(conn, quest=q, candidate_id="scnd_marginal", evaluation=marginal_eval, existing_candidates=fake_hist)
            # Strong raw Sharpe 0.95 - haircut (~0.20) = 0.75 >= 0.25 -> survives!
            strong_eval = {**marginal_eval, "score": 92.0, "metrics": {"cagr_pct": 9.8, "sharpe": 0.95, "max_drawdown": 0.11}}
            ev_hi, _ = apply_factory_gates(conn, quest=q, candidate_id="scnd_strong", evaluation=strong_eval, existing_candidates=fake_hist)
            conn.commit()

        self.assertEqual(ev_low["verdict"], "RE_ESTIMATE")
        self.assertFalse(ev_low["factory_gates"]["trial_budget"]["passed"])
        self.assertEqual(ev_hi["verdict"], "GO")
        self.assertTrue(ev_hi["factory_gates"]["trial_budget"]["passed"])

        prompt = service.build_guidance_prompt(q, candidates=fake_hist)
        self.assertIn("策略工厂护栏", prompt)
        self.assertIn("试验预算", prompt)
        self.assertIn("正交性/低相关家族门控", prompt)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_strategy_factory_three_stage_pipeline_decay_one_shot_seal_and_http_api(self):
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(domain="strategy", title="三阶段闭环与盲测锁测试")
        qid = q["quest_id"]
        service.freeze_quest(qid)

        # Register 2 prototype candidates directly (without invoking full market backtest)
        imp = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "稳健胚子A",
                            "cross_domain_lens": "贝叶斯收缩",
                            "hypothesis": "低衰减候选",
                            "mechanism": "per_stock_shrunk",
                            "failure_conditions": "衰减>35%",
                            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_shrunk", "shrinkage": 0.45},
                        },
                        {
                            "name": "过拟合胚子B",
                            "cross_domain_lens": "高频追涨",
                            "hypothesis": "高衰减候选",
                            "mechanism": "per_stock_free",
                            "failure_conditions": "衰减>35%",
                            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_free"},
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid_a, cid_b = imp["candidates"][0]["candidate_id"], imp["candidates"][1]["candidate_id"]
        # Stamp realistic Stage 1 raw metrics & GO verdict
        with self.store._connection() as conn:
            for cid, sh, cg in ((cid_a, 0.91, 7.98), (cid_b, 0.88, 8.10)):
                row = json.loads(conn.execute("SELECT data_json FROM studio_candidates WHERE candidate_id=?", (cid,)).fetchone()[0])
                row["verdict"] = "GO"
                row["status"] = "verified"
                row["score"] = 92.0
                row["evaluation"] = {
                    "verdict": "GO",
                    "score": 92.0,
                    "eval_window": "2020-09-01..2026-08-31",
                    "metrics": {"cagr_pct": cg, "sharpe": sh, "max_drawdown": 0.13, "calmar": 0.62, "stress_1_5x_net_pnl": 116000, "closed_trades": 400},
                }
                conn.execute("UPDATE studio_candidates SET verdict='GO', status='verified', score=92.0, data_json=? WHERE candidate_id=?", (json.dumps(row, ensure_ascii=False), cid))
            conn.commit()

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            sess = client.get("/api/collaboration/session").json()
            csrf = sess["csrf_token"]
            _idem_n = 0

            def _hdr() -> dict[str, str]:
                nonlocal _idem_n
                _idem_n += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"factory-test-{_idem_n}"}

            # 1) Initial factory overview shows 2 PROTOTYPE items
            r0 = client.get(f"/api/collaboration/studio/quests/{qid}/factory")
            self.assertEqual(r0.status_code, 200, r0.text)
            self.assertEqual(r0.json()["factory"]["pipeline"]["counts"]["PROTOTYPE"], 2)

            # 2) Candidate A: Stage 2 optimized (sharpe 1.10, cagr 10.5%) -> OPTIMIZED
            r2 = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/stage",
                json={"stage": "optimized", "cagr_pct": 10.5, "sharpe": 1.10, "max_drawdown": 0.11, "param_dof": 4, "optimizer_engine": "optuna_wfo_v1"},
                headers=_hdr(),
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(r2.json()["item"]["lifecycle_stage"], "OPTIMIZED")

            # 3) Candidate A: Stage 3 one-shot blind test (sharpe 0.92, cagr 8.8% => decay ~16.4% <= 35%) -> PAPER_LIVE_READY
            r3 = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/stage",
                json={"stage": "blind", "cagr_pct": 8.8, "sharpe": 0.92, "max_drawdown": 0.12, "sealed_pool_name": "osc-b2-sealed60"},
                headers=_hdr(),
            )
            self.assertEqual(r3.status_code, 200, r3.text)
            item_a = r3.json()["item"]
            self.assertEqual(item_a["lifecycle_stage"], "PAPER_LIVE_READY")
            self.assertAlmostEqual(item_a["decay"]["blind_vs_opt_sharpe_decay"], round(1 - 0.92 / 1.10, 4), places=3)

            # 4) Anti-snooping one-shot lock blocks second blind test without explicit override
            r3_dup = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/stage",
                json={"stage": "blind", "cagr_pct": 9.5, "sharpe": 1.0, "max_drawdown": 0.10},
                headers=_hdr(),
            )
            self.assertEqual(r3_dup.status_code, 409)

            # 5) Promote Candidate A into Paper/Live pool
            rp = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/promote",
                json={"promote": True, "note": "低衰减达标，入模拟盘"},
                headers=_hdr(),
            )
            self.assertEqual(rp.status_code, 200, rp.text)
            self.assertEqual(rp.json()["item"]["lifecycle_stage"], "PAPER_LIVE_PROMOTED")

            # 6) Candidate B: high blind decay (opt sharpe 1.20 -> blind 0.50 => 58.3% decay > 35%) -> DECAY_REJECTED & cannot promote
            client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_b}/stage",
                json={"stage": "optimized", "cagr_pct": 12.0, "sharpe": 1.20, "max_drawdown": 0.10, "param_dof": 8},
                headers=_hdr(),
            )
            rb = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_b}/stage",
                json={"stage": "blind", "cagr_pct": 3.0, "sharpe": 0.50, "max_drawdown": 0.14},
                headers=_hdr(),
            )
            self.assertEqual(rb.status_code, 200)
            self.assertEqual(rb.json()["item"]["lifecycle_stage"], "DECAY_REJECTED")
            self.assertTrue(rb.json()["item"]["decay"]["overfit_stretch_alert"])
            rb_prom = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_b}/promote",
                json={"promote": True},
                headers=_hdr(),
            )
            self.assertEqual(rb_prom.status_code, 409)

            # 7) Export structured handoff JSON for Candidate A (v3 with 6+1 gate & optimizer contract)
            rh = client.get(f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/handoff")
            self.assertEqual(rh.status_code, 200, rh.text)
            handoff = rh.json()
            self.assertEqual(handoff["schema"], "phoenix-strategy-handoff/v3")
            self.assertEqual(handoff["wfo_protocol"]["medium_freq_indicator_cycles"], [10, 20, 60, 90])
            self.assertIn("graduation_verdict", handoff)
            self.assertEqual(handoff["graduation_verdict"]["total_gates"], 7)
            self.assertGreaterEqual(len(handoff["active_live_baselines"]), 2)
            self.assertLessEqual(handoff["parameter_contract"]["dof_count"], 6)
            self.assertGreaterEqual(len(handoff["parameter_contract"]["tunable_search_space"]), 3)
            self.assertIn("paradigm", handoff["recommended_optimizer"])

            # 8) Explicit audit override on Candidate A permanently marks contaminated & revokes promotion
            r_ov = client.post(
                f"/api/collaboration/studio/quests/{qid}/factory/pipeline/{cid_a}/stage",
                json={"stage": "blind", "cagr_pct": 9.1, "sharpe": 0.95, "max_drawdown": 0.11, "allow_audit_override": True, "override_reason": "事后审计核对"},
                headers=_hdr(),
            )
            self.assertEqual(r_ov.status_code, 200, r_ov.text)
            self.assertTrue(r_ov.json()["item"]["contaminated"])
            self.assertFalse(r_ov.json()["item"]["paper_live_promoted"])
            self.assertEqual(r_ov.json()["item"]["lifecycle_stage"], "DECAY_REJECTED")

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_strategy_factory_live_baselines_and_graduation_gate_http_api(self) -> None:
        """Production Baselines CRUD + G7 Hard Veto Gate + v3 Optimizer Contract on both WFO and OSC styles."""
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        service = StudioService(self.store, REPO_ROOT)

        # 1) Create a broad-pool walk_forward_v1 quest (right_trend style)
        q_wfo = service.create_quest(
            title="广域 WFO 毕业体检测试",
            domain="strategy",
            objective="测试 6+1 毕业体检与在役上线基线 G7 一票否决",
            hard_constraints=["严禁未来函数，所有信号 T 日收盘仅用 <=T 数据"],
            verifier_id="walk_forward_v1",
            verifier_config={"dataset_path": "osc-wfo-universe120-2020-202608.json"},
            gates={"max_drawdown": 0.18},
        )
        qid_wfo = q_wfo["quest_id"]
        service.freeze_quest(qid_wfo)
        imp_wfo = service.import_proposals(
            qid_wfo,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "WFO 广域稳健胚子",
                            "cross_domain_lens": "经验贝叶斯",
                            "hypothesis": "超越上线右侧基线",
                            "mechanism": "per_stock_shrunk",
                            "failure_conditions": "大盘极端单边跌",
                            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_shrunk", "shrinkage": 0.45},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid_wfo = imp_wfo["candidates"][0]["candidate_id"]

        # 2) Create a 13-stock osc_e2a2b1c_lab quest (left_osc style -> G4 conditional sandbox)
        q_osc = service.create_quest(
            title="左侧震荡 13 股沙盒体检测试",
            domain="strategy",
            objective="验证小池左侧震荡走 CONDITIONAL_SANDBOX 与两阶段解耦契约",
            hard_constraints=["必须保留两段止盈，禁止前视泄露"],
            verifier_id="osc_e2a2b1c_lab",
            verifier_config={"dataset_path": "osc-research-202608-v2.json"},
        )
        qid_osc = q_osc["quest_id"]
        service.freeze_quest(qid_osc)
        imp_osc = service.import_proposals(
            qid_osc,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "左侧低吸胚子1",
                            "cross_domain_lens": "筹码偏离回归",
                            "hypothesis": "震荡低吸",
                            "mechanism": "vwap_mad_two_stage",
                            "failure_conditions": "大池退化",
                            "spec": {"trend_ma_window": 15, "entry_scale": 0.86, "max_positions": 4, "rank_mode": "composite"},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid_osc = imp_osc["candidates"][0]["candidate_id"]

        with self.store._connection() as conn:
            row_wfo = json.loads(conn.execute("SELECT data_json FROM studio_candidates WHERE candidate_id=?", (cid_wfo,)).fetchone()[0])
            row_wfo["verdict"] = "GO"
            row_wfo["status"] = "verified"
            row_wfo["score"] = 93.5
            row_wfo["evaluation"] = {
                "verdict": "GO",
                "score": 93.5,
                "data_source": "osc-wfo-universe120-2020-202608.json",
                "eval_window": "2020-09-01..2026-08-31",
                "checks": [{"name": "T-1 因果截断防泄露校验", "passed": True}],
                "metrics": {
                    "cagr_pct": 7.61,
                    "sharpe": 0.91,
                    "max_drawdown": 0.1273,
                    "calmar": 0.60,
                    "net_pnl_1x": 118000.0,
                    "stress_1_5x_net_pnl": 110201.0,
                    "closed_trades": 398,
                    "top1_profit_share": 0.18,
                },
            }
            conn.execute("UPDATE studio_candidates SET verdict='GO', status='verified', score=93.5, data_json=? WHERE candidate_id=?", (json.dumps(row_wfo, ensure_ascii=False), cid_wfo))

            row_osc = json.loads(conn.execute("SELECT data_json FROM studio_candidates WHERE candidate_id=?", (cid_osc,)).fetchone()[0])
            row_osc["verdict"] = "GO"
            row_osc["status"] = "verified"
            row_osc["score"] = 107.2
            row_osc["robustness_audit"] = {"label": "ROBUST"}
            row_osc["evaluation"] = {
                "verdict": "GO",
                "score": 107.2,
                "data_source": "osc-research-202608-v2.json",
                "eval_window": "2024-08-01..2026-08-31",
                "checks": [{"name": "T-1 因果截断校验", "passed": True}],
                "metrics": {
                    "net_return": 0.2217,
                    "eval_days": 507,
                    "sharpe": 1.15,
                    "max_drawdown": 0.0543,
                    "net_pnl": 22170.0,
                    "stress_1_5x_net_pnl": 20973.0,
                    "closed_trades": 29,
                    "top1_profit_share": 0.24,
                },
            }
            conn.execute("UPDATE studio_candidates SET verdict='GO', status='verified', score=107.2, data_json=? WHERE candidate_id=?", (json.dumps(row_osc, ensure_ascii=False), cid_osc))
            conn.commit()

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            sess = client.get("/api/collaboration/session").json()
            csrf = sess["csrf_token"]
            _idem_n = 0

            def _hdr() -> dict[str, str]:
                nonlocal _idem_n
                _idem_n += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"bl-test-{_idem_n}"}

            # A) Auto-seeded 3 active live production baselines (1 osc + 2 trend)
            r_bl = client.get("/api/collaboration/studio/factory/baselines")
            self.assertEqual(r_bl.status_code, 200, r_bl.text)
            baselines = r_bl.json()["baselines"]
            ids = {b["baseline_id"] for b in baselines}
            self.assertIn("bl_live_osc_nextopen", ids)
            self.assertIn("bl_live_left_trend", ids)
            self.assertIn("bl_live_right_trend", ids)

            # B) Broad-pool WFO candidate passes all 7 gates (incl. G7 beating default right_trend Sh 0.65)
            rf1 = client.get(f"/api/collaboration/studio/quests/{qid_wfo}/factory")
            self.assertEqual(rf1.status_code, 200, rf1.text)
            item_wfo = rf1.json()["factory"]["pipeline"]["items"][0]
            self.assertEqual(item_wfo["graduation"]["status"], "READY_FOR_OPTIMIZER")
            self.assertEqual(item_wfo["graduation"]["passed_count"], 7)
            self.assertTrue(item_wfo["graduation"]["handoff_authorized"])
            self.assertEqual(rf1.json()["factory"]["pipeline"]["graduation_counts"]["READY_FOR_OPTIMIZER"], 1)

            # C) Raise live right_trend baseline Sharpe above candidate (1.20 > 0.91) -> G7 HARD VETO blocks optimizer entry!
            r_up = client.post(
                "/api/collaboration/studio/factory/baselines",
                json={
                    "baseline_id": "bl_live_right_trend",
                    "name": "线上右侧趋势 · 升级严苛基线",
                    "style_scope": "right_trend",
                    "enabled": True,
                    "beat_rule": "sharpe",
                    "sharpe": 1.20,
                    "cagr_pct": 10.0,
                    "max_drawdown": 0.12,
                },
                headers=_hdr(),
            )
            self.assertEqual(r_up.status_code, 200, r_up.text)

            rf2 = client.get(f"/api/collaboration/studio/quests/{qid_wfo}/factory")
            item_wfo_blocked = rf2.json()["factory"]["pipeline"]["items"][0]
            self.assertEqual(item_wfo_blocked["graduation"]["status"], "BLOCKED_BY_LIVE_BASELINE")
            self.assertIn("G7", item_wfo_blocked["graduation"]["failed_ids"])
            self.assertFalse(item_wfo_blocked["graduation"]["handoff_authorized"])

            rh_blocked = client.get(f"/api/collaboration/studio/quests/{qid_wfo}/factory/pipeline/{cid_wfo}/handoff")
            self.assertEqual(rh_blocked.status_code, 200)
            self.assertEqual(rh_blocked.json()["graduation_verdict"]["status"], "BLOCKED_BY_LIVE_BASELINE")

            # D) Create a 3rd custom baseline & delete it
            r_new = client.post(
                "/api/collaboration/studio/factory/baselines",
                json={"name": "临时全局对照基线", "style_scope": "all", "beat_rule": "return", "cagr_pct": 6.0, "max_drawdown": 0.15},
                headers=_hdr(),
            )
            self.assertEqual(r_new.status_code, 200, r_new.text)
            custom_bid = r_new.json()["baseline"]["baseline_id"]
            r_del = client.delete(f"/api/collaboration/studio/factory/baselines/{custom_bid}", headers=_hdr())
            self.assertEqual(r_del.status_code, 200, r_del.text)
            self.assertTrue(r_del.json()["deleted"])
            self.assertNotIn(custom_bid, {b["baseline_id"] for b in r_del.json()["baselines"]})

            # E) 13-stock osc_e2a2b1c_lab beats osc baseline (G7 pass) but G4 is conditional -> CONDITIONAL_SANDBOX
            rf_osc = client.get(f"/api/collaboration/studio/quests/{qid_osc}/factory")
            self.assertEqual(rf_osc.status_code, 200, rf_osc.text)
            item_osc = rf_osc.json()["factory"]["pipeline"]["items"][0]
            self.assertEqual(item_osc["style_scope"], "osc")
            self.assertIsNotNone(item_osc["stage1_raw"]["cagr_pct"])  # derived from net_return + eval_days
            self.assertEqual(item_osc["graduation"]["status"], "CONDITIONAL_SANDBOX")
            self.assertEqual(item_osc["graduation"]["conditional_ids"], ["G4"])
            self.assertEqual(item_osc["graduation"]["failed_ids"], [])

            rh_osc = client.get(f"/api/collaboration/studio/quests/{qid_osc}/factory/pipeline/{cid_osc}/handoff")
            self.assertEqual(rh_osc.status_code, 200)
            self.assertEqual(rh_osc.json()["recommended_optimizer"]["paradigm"], "two_stage_nsga2_plus_fixed_overlay")
            self.assertEqual(rh_osc.json()["parameter_contract"]["fixed_overlay_params"]["trend_ma_window"], 15)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_strategy_factory_segmented_baseline_tracks_admission_and_three_channel_g7(self) -> None:
        """Segmented daily track admission (REPLAY lock), WFO+Shadow+Live stitching, 3-channel G7 (A/B/C), & compare API."""
        import datetime
        import math
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from collaboration.strategy_factory import save_candidate_returns
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        service = StudioService(self.store, REPO_ROOT)
        q = service.create_quest(
            title="分段基线与三通道 G7 裁决测试",
            domain="strategy",
            objective="验证 IN_SAMPLE_REPLAY 硬锁、分段拼接轨、通道A/B/C 与遥测对比接口",
            hard_constraints=["严禁样本内重放参与裁决"],
            verifier_id="walk_forward_v1",
            verifier_config={"dataset_path": "osc-wfo-universe120-2020-202608.json"},
        )
        qid = q["quest_id"]
        service.freeze_quest(qid)
        imp = service.import_proposals(
            qid,
            raw_text=json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "通道A 全面碾压候选",
                            "cross_domain_lens": "贝叶斯收缩",
                            "hypothesis": "全周期风险调整胜出",
                            "mechanism": "per_stock_shrunk",
                            "failure_conditions": "无",
                            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_shrunk", "shrinkage": 0.45},
                        },
                        {
                            "name": "通道BC 痛苦期保护+低相关候选",
                            "cross_domain_lens": "正交对冲",
                            "hypothesis": "基线回撤期大赚且与基线低相关",
                            "mechanism": "orthogonal_regime_hedge",
                            "failure_conditions": "无",
                            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_shrunk", "shrinkage": 0.50},
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            auto_verify=False,
        )
        cid_a = imp["candidates"][0]["candidate_id"]
        cid_bc = imp["candidates"][1]["candidate_id"]

        # Build 360 deterministic synthetic trading dates (2025-01-02 .. 2026-06-xx)
        dates: list[str] = []
        d0 = datetime.date(2025, 1, 2)
        cur = d0
        while len(dates) < 360:
            if cur.weekday() < 5:
                dates.append(cur.isoformat())
            cur += datetime.timedelta(days=1)

        # Baseline daily returns: positive drift overall, with a sharp pain slump in days [63..125] (Q2)
        base_rets: list[float] = []
        for i in range(360):
            cyc = 0.004 * math.sin(i * 0.45)
            if 63 <= i < 126:
                base_rets.append(round(-0.0022 + cyc, 6))  # pain quarter (~-13% slump)
            else:
                base_rets.append(round(0.0008 + cyc, 6))

        # Candidate A: strictly beats baseline consistently with higher drift & lower volatility
        cand_a_rets = [round(r * 0.72 + 0.00055, 6) for r in base_rets]

        # Candidate BC: orthogonal oscillation (cos vs sin -> low corr), shines strongly in baseline's pain quarter [63..125]
        cand_bc_rets: list[float] = []
        for i in range(360):
            ortho_wave = 0.0032 * math.cos(i * 0.45)
            if 63 <= i < 126:
                cand_bc_rets.append(round(0.0018 + ortho_wave, 6))  # strong gain while baseline bleeds
            else:
                cand_bc_rets.append(round(0.00035 + ortho_wave, 6))

        with self.store._connection() as conn:
            for cid, rvals in ((cid_a, cand_a_rets), (cid_bc, cand_bc_rets)):
                row = json.loads(conn.execute("SELECT data_json FROM studio_candidates WHERE candidate_id=?", (cid,)).fetchone()[0])
                row["verdict"] = "GO"
                row["status"] = "verified"
                row["score"] = 94.0
                row["evaluation"] = {
                    "verdict": "GO",
                    "score": 94.0,
                    "data_source": "osc-wfo-universe120-2020-202608.json",
                    "eval_window": f"{dates[0]}..{dates[-1]}",
                    "checks": [{"name": "T-1 因果截断校验", "passed": True}],
                    "metrics": {"net_pnl_1x": 120000.0, "stress_1_5x_net_pnl": 112000.0, "closed_trades": 220, "top1_profit_share": 0.16},
                }
                conn.execute("UPDATE studio_candidates SET verdict='GO', status='verified', score=94.0, data_json=? WHERE candidate_id=?", (json.dumps(row, ensure_ascii=False), cid))
                save_candidate_returns(
                    conn,
                    candidate_id=cid,
                    quest_id=qid,
                    verifier_id="walk_forward_v1",
                    eval_window=f"{dates[0]}..{dates[-1]}",
                    daily_returns={"dates": dates, "values": rvals},
                )
            conn.commit()

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            _n = 0

            def _hdr() -> dict[str, str]:
                nonlocal _n
                _n += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"seg-test-{_n}"}

            # 1) Hard admission lock: importing IN_SAMPLE_REPLAY-only CSV auto-disables & blocks enabling
            replay_csv = "date,daily_return,segment\n" + "\n".join(
                f"{dates[i]},{base_rets[i]},IN_SAMPLE_REPLAY" for i in range(30)
            )
            r_rep = client.post(
                "/api/collaboration/studio/factory/baselines/bl_live_osc_nextopen/import-track",
                json={"csv_text": replay_csv, "default_segment": "IN_SAMPLE_REPLAY", "merge_mode": "replace"},
                headers=_hdr(),
            )
            self.assertEqual(r_rep.status_code, 200, r_rep.text)
            self.assertFalse(r_rep.json()["baseline"]["verdict_eligible"])
            self.assertFalse(r_rep.json()["baseline"]["enabled"])
            self.assertEqual(r_rep.json()["baseline"]["track_summary"]["confidence_tier"], "REPLAY_LOCKED")

            # Attempting to force-enable a REPLAY_LOCKED baseline must fail with 422
            r_force = client.post(
                "/api/collaboration/studio/factory/baselines",
                json={"baseline_id": "bl_live_osc_nextopen", "name": "震荡回放测试", "style_scope": "osc", "enabled": True, "sharpe": 0.55},
                headers=_hdr(),
            )
            self.assertEqual(r_force.status_code, 422)

            # 2) Import stitched track into bl_live_right_trend: 295d STRICT_WFO_OOS + append 40d PAPER_SHADOW + 25d LIVE_REAL
            wfo_records = [{"date": dates[i], "daily_return": base_rets[i], "segment": "STRICT_WFO_OOS", "release_id": "r261003"} for i in range(295)]
            r_wfo = client.post(
                "/api/collaboration/studio/factory/baselines/bl_live_right_trend/import-track",
                json={"records": wfo_records, "default_segment": "STRICT_WFO_OOS", "merge_mode": "replace"},
                headers=_hdr(),
            )
            self.assertEqual(r_wfo.status_code, 200, r_wfo.text)

            tail_records = (
                [{"date": dates[i], "daily_return": base_rets[i], "segment": "PAPER_SHADOW", "release_id": "r261104"} for i in range(295, 335)]
                + [{"date": dates[i], "daily_return": base_rets[i], "segment": "LIVE_REAL", "release_id": "r261201"} for i in range(335, 360)]
            )
            r_app = client.post(
                "/api/collaboration/studio/factory/baselines/bl_live_right_trend/import-track",
                json={"records": tail_records, "default_segment": "LIVE_REAL", "merge_mode": "append"},
                headers=_hdr(),
            )
            self.assertEqual(r_app.status_code, 200, r_app.text)
            ts = r_app.json()["baseline"]["track_summary"]
            self.assertTrue(ts["verdict_eligible"])
            self.assertEqual(ts["wfo_days"], 295)
            self.assertEqual(ts["shadow_days"], 40)
            self.assertEqual(ts["live_days"], 25)
            self.assertEqual(ts["confidence_tier"], "LIVE_EARLY_WFO_PRIMARY")
            self.assertGreaterEqual(len(ts["sparkline"]), 10)

            # 3) Verify 3-channel aligned G7 adjudication on both candidates via compare endpoint
            r_cmp_a = client.get(f"/api/collaboration/studio/quests/{qid}/factory/compare/{cid_a}?baseline_id=bl_live_right_trend")
            self.assertEqual(r_cmp_a.status_code, 200, r_cmp_a.text)
            cmp_a = r_cmp_a.json()["comparisons"][0]
            self.assertEqual(cmp_a["comparison_mode"], "aligned_track")
            self.assertEqual(cmp_a["overlap_days"], 360)
            self.assertTrue(cmp_a["channels"]["A"]["passed"])
            self.assertTrue(cmp_a["passed"])
            self.assertGreaterEqual(len(cmp_a["chart"]["series"]), 40)

            r_cmp_bc = client.get(f"/api/collaboration/studio/quests/{qid}/factory/compare/{cid_bc}?baseline_id=bl_live_right_trend")
            self.assertEqual(r_cmp_bc.status_code, 200, r_cmp_bc.text)
            cmp_bc = r_cmp_bc.json()["comparisons"][0]
            self.assertEqual(cmp_bc["comparison_mode"], "aligned_track")
            self.assertTrue(cmp_bc["channels"]["B"]["passed"], cmp_bc["channels"]["B"])
            self.assertTrue(cmp_bc["channels"]["C"]["passed"], cmp_bc["channels"]["C"])
            self.assertTrue(cmp_bc["passed"])
            self.assertTrue(any(p["in_pain"] for p in cmp_bc["chart"]["series"]))

            # 3b) When baseline has no daily track yet, compare endpoint falls back to candidate_only OOS curve
            r_cmp_solo = client.get(f"/api/collaboration/studio/quests/{qid}/factory/compare/{cid_a}?baseline_id=bl_live_left_trend")
            self.assertEqual(r_cmp_solo.status_code, 200, r_cmp_solo.text)
            cmp_solo = r_cmp_solo.json()["comparisons"][0]
            self.assertEqual(cmp_solo["comparison_mode"], "scalar_fallback")
            self.assertEqual(cmp_solo["chart"]["chart_mode"], "candidate_only")
            self.assertGreaterEqual(len(cmp_solo["chart"]["series"]), 40)
            self.assertIsNotNone(cmp_solo["chart"]["series"][-1]["cand_nav"])
            self.assertIsNone(cmp_solo["chart"]["series"][-1]["base_nav"])

            # 4) Read-only M600 discovery endpoint responds cleanly
            r_disc = client.get("/api/collaboration/studio/factory/baselines/discover-m600")
            self.assertEqual(r_disc.status_code, 200, r_disc.text)
            self.assertIn("discovered", r_disc.json())


if __name__ == "__main__":
    unittest.main()
