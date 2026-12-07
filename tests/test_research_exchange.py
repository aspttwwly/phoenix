"""Unit & HTTP integration tests for Phoenix Research Exchange v1 and Physics Envelope Verifier."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.store import CollaborationStore
from collaboration.studio_service import StudioService
from collaboration.studio_templates import get_template
from collaboration.studio_verifiers import run_verifier

REPO_ROOT = Path(__file__).resolve().parents[1]


class PhysicsEnvelopeVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tpl = get_template("physics_envelope_inverse")
        assert self.tpl is not None
        self.contract = {
            "verifier_config": self.tpl["verifier_config"],
            "gates": self.tpl["gates"],
        }

    def test_physics_envelope_go_with_safety_margin(self) -> None:
        res = run_verifier(
            "physics_envelope_v1",
            {
                "architecture": "dual_cavity_air_synthetic_jet",
                "metrics": {
                    "skin_thickness_mm": 1.65,     # <= 2.0 (17.5% margin)
                    "avg_thrust_uN": 0.048,        # >= 0.03 (60% margin)
                    "power_thermal_index": 0.72,   # <= 1.0 (28% margin)
                    "low_end_continuity": 0.96,    # >= 0.90 (6.7% margin)
                },
            },
            self.contract,
        )
        self.assertEqual(res["verdict"], "GO")
        self.assertTrue(res["passed"])
        self.assertEqual(res["metrics"]["constraints_passed"], 4)
        self.assertEqual(res["metrics"]["hard_violations"], 0)
        self.assertGreaterEqual(res["metrics"]["min_margin_pct"], 5.0)

    def test_physics_envelope_re_estimate_on_razor_thin_margin(self) -> None:
        res = run_verifier(
            "physics_envelope_v1",
            {
                "metrics": {
                    "skin_thickness_mm": 1.98,     # <= 2.0 (only 1.0% margin < 5%)
                    "avg_thrust_uN": 0.045,
                    "power_thermal_index": 0.80,
                    "low_end_continuity": 0.96,
                }
            },
            self.contract,
        )
        self.assertEqual(res["verdict"], "RE_ESTIMATE")
        self.assertFalse(res["passed"])
        self.assertEqual(res["metrics"]["hard_violations"], 0)
        self.assertLess(res["metrics"]["min_margin_pct"], 5.0)

    def test_physics_envelope_falsifies_hard_violation(self) -> None:
        res = run_verifier(
            "physics_envelope_v1",
            {
                "metrics": {
                    "skin_thickness_mm": 2.6,      # violates <= 2.0 mm!
                    "avg_thrust_uN": 0.05,
                    "power_thermal_index": 0.80,
                    "low_end_continuity": 0.95,
                }
            },
            self.contract,
        )
        self.assertEqual(res["verdict"], "NO_EFFECT")
        self.assertFalse(res["passed"])
        self.assertEqual(res["metrics"]["hard_violations"], 1)
        self.assertTrue(any("蒙皮集成厚度" in r for r in res["failure_reasons"]))

    def test_physics_envelope_fail_closed_when_metric_missing(self) -> None:
        res = run_verifier(
            "physics_envelope_v1",
            {"metrics": {"skin_thickness_mm": 1.5, "avg_thrust_uN": 0.05}},
            self.contract,
        )
        self.assertEqual(res["verdict"], "FAIL_CLOSED")
        self.assertFalse(res["passed"])
        self.assertTrue(any("power_thermal_index" in r for r in res["failure_reasons"]))


class ResearchExchangeRoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = CollaborationStore(Path(self.tmp.name) / "studio_exchange.sqlite3")
        self.service = StudioService(self.store, REPO_ROOT)

    def test_export_and_import_bermuda_report_auto_verifies_and_infers_verdict(self) -> None:
        q = self.service.create_quest(template_id="physics_envelope_inverse")
        qid = q["quest_id"]
        self.service.freeze_quest(qid)

        # 1) Export outbound briefing for Alibaba Bermuda shared/
        exp = self.service.export_research_exchange(
            qid,
            target_platform="alibaba_bermuda_shared",
            custom_question="请推导串联双腔空气射流在 2.0mm 蒙皮厚度内的平均推力与低端连续性上界。",
            persist=True,
        )
        self.assertIn("schema: phoenix-research-exchange/v1", exp["markdown"])
        self.assertIn("direction: REVERSE_DIAGNOSIS_OUT", exp["markdown"])
        self.assertIn("target_platform: alibaba_bermuda_shared", exp["markdown"])
        self.assertIn("2.0 mm", exp["markdown"])
        self.assertTrue(exp["filename_md"].endswith(".md"))
        self.assertEqual(len(exp["content_sha256"]), 64)

        # 2) Import an Alibaba Bermuda status report with embedded JSON spec that PASSES hard bounds -> CONFIRMED
        bermuda_pass_md = """# 状态报告 S1：串联双腔空气射流进入可测区间

## 核心结论
- 结论 1：串联双腔合成射流在破坏半波对称后，可在 1.75mm 蒙皮厚度内输出 0.045 uN 稳态平均推力。
- 结论 2：压电膜低频占空比调制可维持 0.96 的低端连续调幅评分。

## 风险与边界
- 风险：当高频驱动超过 1.8 kHz 时局部温升导致热功耗指数逼近 0.95。

```json
{
  "name": "百慕大推导 · 串联双腔空气射流构型",
  "hypothesis": "半波非对称双腔可突破单腔推力瓶颈并满足毫米级蒙皮厚度",
  "spec": {
    "architecture": "dual_cavity_air_synthetic_jet",
    "metrics": {
      "skin_thickness_mm": 1.75,
      "avg_thrust_uN": 0.045,
      "power_thermal_index": 0.78,
      "low_end_continuity": 0.96
    }
  }
}
```
"""
        prev = self.service.preview_research_exchange_import(
            qid, raw_text=bermuda_pass_md, source_platform="alibaba_bermuda", filename="status_s1.md"
        )
        self.assertEqual(len(prev["parsed"]["extracted_proposals"]), 1)
        self.assertGreaterEqual(len(prev["parsed"]["claims"]), 2)

        imp_ok = self.service.import_research_exchange(
            qid,
            raw_text=bermuda_pass_md,
            source_platform="alibaba_bermuda",
            filename="status_s1.md",
            parent_checkpoint_id=exp["checkpoint"]["checkpoint_id"],
            auto_create_candidate=True,
            auto_verify=True,
        )
        self.assertEqual(len(imp_ok["created_candidates"]), 1)
        self.assertEqual(imp_ok["created_candidates"][0]["verdict"], "GO")
        self.assertEqual(imp_ok["checkpoint"]["verdict_state"], "CONFIRMED")

        # 3) Import a Bermuda proposal that FAILS thickness hard bound -> THEORY_FALSIFIED
        bermuda_fail_md = """# 状态报告 S2：深空脉冲等离子体微推力器
- 结论：真空中脉冲等离子体比冲高，但毫米级封装厚度达 3.4 mm。

```json
{
  "name": "百慕大推导 · 脉冲等离子体微推进",
  "spec": {
    "architecture": "micro_ppt",
    "metrics": {
      "skin_thickness_mm": 3.4,
      "avg_thrust_uN": 0.12,
      "power_thermal_index": 0.90,
      "low_end_continuity": 0.92
    }
  }
}
```
"""
        imp_bad = self.service.import_research_exchange(
            qid,
            raw_text=bermuda_fail_md,
            source_platform="alibaba_bermuda",
            auto_create_candidate=True,
            auto_verify=True,
        )
        self.assertEqual(imp_bad["created_candidates"][0]["verdict"], "NO_EFFECT")
        self.assertEqual(imp_bad["checkpoint"]["verdict_state"], "THEORY_FALSIFIED")

        # 4) Verify Project Hub counters and Quest Detail exchange_checkpoints
        quests = self.service.list_quests()
        q_row = next(item for item in quests if item["quest_id"] == qid)
        self.assertEqual(q_row["go_count"], 1)
        self.assertEqual(q_row["falsified_count"], 1)
        self.assertEqual(q_row["exchange_count"], 3)

        detail = self.service.get_quest_detail(qid)
        self.assertEqual(len(detail["exchange_checkpoints"]), 3)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_exchange_http_endpoints_end_to_end(self) -> None:
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        q = self.service.create_quest(template_id="physics_envelope_inverse")
        qid = q["quest_id"]
        self.service.freeze_quest(qid)

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            n = 0

            def hdr() -> dict[str, str]:
                nonlocal n
                n += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"xch-http-{n}"}

            # 1) Export
            r_exp = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/export",
                json={"target_platform": "alibaba_bermuda_shared", "custom_question": "测试互证导出"},
                headers=hdr(),
            )
            self.assertEqual(r_exp.status_code, 200, r_exp.text)
            cp_out = r_exp.json()["checkpoint"]["checkpoint_id"]
            self.assertIn("phoenix-research-exchange/v1", r_exp.json()["markdown"])

            # 2) Preview import
            raw_doc = "# 百慕大结论\n- 声称单腔构型可稳定达标\n```json\n" + json.dumps(
                {
                    "name": "单腔实验方案",
                    "spec": {
                        "metrics": {
                            "skin_thickness_mm": 1.6,
                            "avg_thrust_uN": 0.04,
                            "power_thermal_index": 0.75,
                            "low_end_continuity": 0.97,
                        }
                    },
                },
                ensure_ascii=False,
            ) + "\n```"
            r_prev = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/preview-import",
                json={"raw_text": raw_doc, "source_platform": "alibaba_bermuda"},
                headers=hdr(),
            )
            self.assertEqual(r_prev.status_code, 200, r_prev.text)
            self.assertEqual(len(r_prev.json()["parsed"]["extracted_proposals"]), 1)

            # 3) Import + Auto verify
            r_imp = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/import",
                json={
                    "raw_text": raw_doc,
                    "source_platform": "alibaba_bermuda",
                    "parent_checkpoint_id": cp_out,
                    "auto_create_candidate": True,
                    "auto_verify": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_imp.status_code, 200, r_imp.text)
            cp_in = r_imp.json()["checkpoint"]["checkpoint_id"]
            self.assertEqual(r_imp.json()["checkpoint"]["verdict_state"], "CONFIRMED")

            # 4) Update 4-state verdict
            r_upd = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/{cp_in}/verdict",
                json={"verdict_state": "DEFINITION_DRIFT", "note": "人工复核发现功耗口径定义不一致"},
                headers=hdr(),
            )
            self.assertEqual(r_upd.status_code, 200, r_upd.text)
            self.assertEqual(r_upd.json()["checkpoint"]["verdict_state"], "DEFINITION_DRIFT")

            # 5) Ledger GET
            r_list = client.get(f"/api/collaboration/studio/quests/{qid}/exchange")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            self.assertEqual(len(r_list.json()["checkpoints"]), 2)

            # 6) Project -> Multi-Stage Evolution grouping & Panoramic Overview
            s2 = self.service.create_quest(
                template_id="physics_envelope_inverse",
                title="阶段 2：毫米级蒙皮热功耗与微力联合校验",
                project_id=q["project_id"],
                stage_milestone="引入热耗散硬边界与双腔占空比优化",
            )
            self.assertEqual(s2["stage_index"], 2)
            self.assertEqual(s2["project_id"], q["project_id"])
            projs = self.service.list_projects()
            p_match = next(p for p in projs if p["project_id"] == q["project_id"])
            self.assertEqual(p_match["stage_count"], 2)
            self.assertEqual([s["stage_index"] for s in p_match["stages"]], [1, 2])
            det = self.service.get_quest_detail(s2["quest_id"])
            self.assertEqual(det["project_overview"]["stage_count"], 2)
            self.assertGreaterEqual(len(det["project_overview"]["hard_constraints"]), 1)

            # 7) Falsified node reactivation guard: requires reopen_condition, preserves red parent, spawns GO child
            imp_fail = self.service.import_research_exchange(
                qid,
                raw_text='```json\n{"name":"旧厚蒙皮方案","spec":{"metrics":{"skin_thickness_mm":3.4,"avg_thrust_uN":0.06,"power_thermal_index":0.8,"low_end_continuity":0.95}}}\n```',
                auto_create_candidate=True,
                auto_verify=True,
            )
            bad_cid = imp_fail["created_candidates"][0]["candidate_id"]
            self.assertEqual(imp_fail["created_candidates"][0]["verdict"], "NO_EFFECT")

            # Without reopen_condition -> 422 rejected
            r_no_reopen = client.post(
                f"/api/collaboration/studio/quests/{qid}/candidates/{bad_cid}/fork",
                json={"name": "无理由硬重开", "spec_patch": {"metrics": {"skin_thickness_mm": 1.7}}},
                headers=hdr(),
            )
            self.assertEqual(r_no_reopen.status_code, 422)

            # With explicit reopen_condition + improved spec -> GO reopened child while parent stays NO_EFFECT
            r_reopen = client.post(
                f"/api/collaboration/studio/quests/{qid}/candidates/{bad_cid}/fork",
                json={
                    "name": "薄膜 MEMS 微腔重激活方案",
                    "reopen_condition": "改用薄膜 MEMS 微腔工艺将蒙皮厚度压降至 1.70 mm",
                    "spec_patch": {"metrics": {"skin_thickness_mm": 1.70}},
                    "auto_verify": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_reopen.status_code, 200, r_reopen.text)
            body = r_reopen.json()
            self.assertTrue(body["reopened_from_falsified"])
            self.assertEqual(body["candidate"]["verdict"], "GO")
            self.assertEqual(body["candidate"]["provenance"]["parent_candidate_id"], bad_cid)
            self.assertTrue(body["candidate"]["provenance"]["reopened_from_falsified"])
            # Original parent must remain untouched NO_EFFECT
            det_q1 = self.service.get_quest_detail(qid)
            parent_after = next(c for c in det_q1["candidates"] if c["candidate_id"] == bad_cid)
            self.assertEqual(parent_after["verdict"], "NO_EFFECT")

            # 8) Dual-Anchor Origin fields + manual trunk branch creation + trunk/round inheritance
            r_create = client.post(
                "/api/collaboration/studio/quests",
                json={
                    "template_id": "physics_envelope_inverse",
                    "title": "射流蒙皮双端生长测试项目",
                    "origin_platform": "alibaba_bermuda",
                    "origin_title": "百慕大出发点 · N1/N2/N3 初始命题",
                    "origin_summary": "从百慕大前两日推导出发，向 Phoenix 毫米级工程红线生长。",
                },
                headers=hdr(),
            )
            self.assertEqual(r_create.status_code, 200, r_create.text)
            q_new = r_create.json()["quest"]
            self.assertEqual(q_new["origin_platform"], "alibaba_bermuda")
            self.assertIn("百慕大出发点", q_new["origin_title"])

            # Sprout a withered branch & a living branch on distinct trunks from Origin
            r_wither = client.post(
                f"/api/collaboration/studio/quests/{q_new['quest_id']}/candidates/manual",
                json={
                    "name": "无行程约束理想失谐分支",
                    "trunk_label": "空气射流·频段机制",
                    "round_index": 1,
                    "hypothesis": "解读A下无行程约束时失谐不降力，机制(a)证伪",
                    "verdict_hint": "NO_EFFECT",
                    "auto_verify": False,
                },
                headers=hdr(),
            )
            self.assertEqual(r_wither.status_code, 200, r_wither.text)
            w_cand = r_wither.json()["candidate"]
            self.assertEqual(w_cand["verdict"], "NO_EFFECT")
            self.assertEqual(w_cand["provenance"]["trunk_label"], "空气射流·频段机制")
            self.assertEqual(w_cand["provenance"]["round_index"], 1)

            # Reopen the withered branch -> inherits trunk_label and increments round_index to 2
            r_sprout = client.post(
                f"/api/collaboration/studio/quests/{q_new['quest_id']}/candidates/{w_cand['candidate_id']}/fork",
                json={
                    "name": "#7 行程约束复活双腔主干",
                    "reopen_condition": "引入现实驱动器行程上限 Q_0 <= chi * V_1 * omega",
                    "spec": {
                        "metrics": {
                            "skin_thickness_mm": 1.75,
                            "avg_thrust_uN": 0.08,
                            "power_thermal_index": 0.72,
                            "low_end_continuity": 0.96,
                        }
                    },
                    "auto_verify": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_sprout.status_code, 200, r_sprout.text)
            sp = r_sprout.json()["candidate"]
            self.assertEqual(sp["verdict"], "GO")
            self.assertEqual(sp["provenance"]["trunk_label"], "空气射流·频段机制")
            self.assertEqual(sp["provenance"]["round_index"], 2)

            # 9) Bermuda multi-consensus slot upload + Token-saving short steering prompt + strict domain isolation
            r_cons = client.post(
                f"/api/collaboration/studio/quests/{q_new['quest_id']}/exchange/upload-import",
                json={
                    "source_platform": "alibaba_bermuda",
                    "day_number": 2,
                    "consensus_items": [
                        {
                            "tag": "#5",
                            "trunk_label": "空气射流·双腔与行程",
                            "round_index": 1,
                            "status_hint": "auto",
                            "text": "恒Cd孔口分级降幅提效 dead_end：中间颈必引入额外耗散，永不使双腔效率超单腔。",
                        },
                        {
                            "tag": "#7",
                            "trunk_label": "空气射流·双腔与行程",
                            "round_index": 2,
                            "status_hint": "REOPEN",
                            "reopen_condition": "加入行程上限 Q_0 <= chi * V_1 * omega",
                            "text": "行程约束复活双腔低频模：$$P_{max} = \\frac{1}{2} A \\rho c^3$$\n关键假设\n理想无耗散极限\n卡点：需核查绝对推力",
                        },
                    ],
                    "auto_create_candidate": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_cons.status_code, 200, r_cons.text)
            c_nodes = r_cons.json()["consensus_candidates"]
            self.assertEqual(len(c_nodes), 2)
            self.assertEqual(c_nodes[0]["verdict"], "NO_EFFECT")
            self.assertEqual(c_nodes[1]["verdict"], "GO")
            self.assertTrue(c_nodes[1]["provenance"]["reopened_from_falsified"])

            r_steer = client.post(
                f"/api/collaboration/studio/quests/{q_new['quest_id']}/exchange/export",
                json={
                    "target_platform": "alibaba_bermuda_shared",
                    "stop_directives": "暂停 N2.s12-s14 无行程理想平局证明",
                    "custom_question": "将 #7 代回真实 2.0 mm 蒙皮厚度与黏性阻尼求绝对推力。",
                    "day_number": 2,
                },
                headers=hdr(),
            )
            self.assertEqual(r_steer.status_code, 200, r_steer.text)
            steer_body = r_steer.json()
            self.assertIn("STOP 剪枝令", steer_body["bermuda_short_prompt"])
            self.assertIn("暂停 N2.s12-s14", steer_body["bermuda_short_prompt"])
            # Strict domain isolation: zero quant baseline or 6+1 gate leak in physics export!
            self.assertNotIn("BLOCKED_BY_LIVE_BASELINE", steer_body["markdown"])
            self.assertNotIn("STRAT-TREND", steer_body["markdown"])
            self.assertEqual(steer_body["json_packet"]["active_baselines"], [])

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_research_diary_http_endpoints_isolated_temp_root(self) -> None:
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        # Use an isolated temporary source_root so unit tests NEVER touch repo docs/research_diaries/
        temp_root = Path(self.tmp.name) / "isolated_repo"
        temp_root.mkdir(parents=True, exist_ok=True)
        diary_service = StudioService(self.store, temp_root)

        q = diary_service.create_quest(
            template_id="physics_envelope_inverse",
            title="分布式射流蒙皮日记隔离测试",
        )
        qid = q["quest_id"]
        diary_service.create_manual_candidate(
            qid,
            name="M2 多级逐级放大样机",
            trunk_label="M2·多级主攻",
            round_index=1,
            hypothesis="利用 N>=3 级逐级放大腔与涵道分流提升推力密度",
            spec={
                "metrics": {
                    "skin_thickness_mm": 1.7,
                    "avg_thrust_uN": 0.08,
                    "power_thermal_index": 0.68,
                    "low_end_continuity": 0.96,
                }
            },
            auto_verify=True,
        )

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: diary_service
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            seq = [0]

            def hdr() -> dict[str, str]:
                seq[0] += 1
                return {
                    "X-Phoenix-CSRF": csrf,
                    "Idempotency-Key": f"diary-test-{seq[0]}",
                }

            # 1) Initial GET returns template before file exists, routed to jet-skin filename inside temp_root
            r_get0 = client.get(f"/api/collaboration/studio/quests/{qid}/diary")
            self.assertEqual(r_get0.status_code, 200, r_get0.text)
            d0 = r_get0.json()
            self.assertFalse(d0["exists"])
            self.assertEqual(d0["filename"], "分布式射流蒙皮研发日记.md")
            self.assertEqual(d0["stats"]["recorded_days"], 0)
            self.assertTrue(any(s["is_placeholder"] for s in d0["sections"]))

            # 2) Preview auto-draft (persist=False) populates live canvas fields without writing file
            r_draft = client.post(
                f"/api/collaboration/studio/quests/{qid}/diary/append",
                json={"auto_draft": True, "persist": False},
                headers=hdr(),
            )
            self.assertEqual(r_draft.status_code, 200, r_draft.text)
            dr = r_draft.json()["draft"]
            self.assertIn("画布现状", dr["we_done"])
            self.assertIn("M2 多级逐级放大样机", dr["data_and_math"])
            self.assertFalse((temp_root / "docs" / "research_diaries" / "分布式射流蒙皮研发日记.md").exists())

            # 3) Append & persist writes file cleanly before placeholder without duplicate '---'
            r_app = client.post(
                f"/api/collaboration/studio/quests/{qid}/diary/append",
                json={
                    "day_label": "Day 1｜2026-12-07",
                    "title": "隔离测试首日进展",
                    "bermuda_done": "- 完成符号建模与边界推导",
                    "we_done": "- 锁定 15mm 厚度包络并建立 M2 主干",
                    "data_and_math": "- 动量推力：$$F = \\sqrt{2\\dot{m}P}$$",
                    "ideas_and_conclusions": "- 确认封闭无源不放大稳态功率",
                    "next_targets": "- 求解最优级数 $N^*$",
                    "auto_draft": False,
                    "persist": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_app.status_code, 200, r_app.text)
            d1 = r_app.json()["diary"]
            self.assertTrue(d1["exists"])
            self.assertEqual(d1["stats"]["recorded_days"], 1)
            self.assertGreaterEqual(d1["stats"]["equation_blocks"], 2)
            self.assertNotIn("---\n\n---", d1["markdown"])
            self.assertLess(d1["markdown"].index("隔离测试首日进展"), d1["markdown"].index("待更新"))

            # 4) Full PUT save updates disk and recalculates sections
            edited_md = d1["markdown"] + "\n## Day 2｜2026-12-08：补充测试\n- 新增公式 $\\eta = P_k / P_{\\text{in}}$。\n"
            r_put = client.put(
                f"/api/collaboration/studio/quests/{qid}/diary",
                json={"markdown": edited_md},
                headers=hdr(),
            )
            self.assertEqual(r_put.status_code, 200, r_put.text)
            d2 = r_put.json()
            self.assertEqual(d2["stats"]["recorded_days"], 2)
            self.assertIn("补充测试", d2["markdown"])


if __name__ == "__main__":
    unittest.main()
