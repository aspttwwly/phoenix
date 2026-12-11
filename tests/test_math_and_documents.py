"""Comprehensive unit & HTTP integration tests for SymPy math understanding, 6-format document codec, and Daily Relay Cycles."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration.document_codec import decode_document, encode_exchange_document
from collaboration.math_engine import (
    analyze_equation,
    audit_equations_against_contract,
    extract_latex_equations,
    latex_to_omml_element,
    omml_element_to_latex,
)
from collaboration.store import CollaborationStore
from collaboration.studio_service import StudioService

REPO_ROOT = Path(__file__).resolve().parents[1]


class MathEngineComprehensionTests(unittest.TestCase):
    def test_sympy_parses_complex_fluid_mechanics_latex_and_omml_roundtrip(self) -> None:
        text = r"""
        零净质量射流平均推力满足：
        $$F = \frac{1}{2}\rho A U_0^2 C_f$$
        且波形常数普遍上界为 $C_{\max} \le 0.9504$，功率标度律 $P_k = \sqrt{\rho A} \cdot U_0^3$。
        """
        eqs = extract_latex_equations(text)
        self.assertEqual(len(eqs), 3)
        self.assertTrue(all(e["parse_ok"] for e in eqs), eqs)
        self.assertEqual(eqs[0]["variables"], ["A", "C_f", "F", "U_0", "rho"])
        self.assertEqual(eqs[1]["relation"], "<=")

        # Native Word OMML round-trip
        om = latex_to_omml_element(r"F = \frac{1}{2}\rho A U_0^2 C_f")
        rt = omml_element_to_latex(om)
        self.assertIn(r"\frac", rt)
        self.assertIn(r"\rho", rt)

    def test_boundary_audit_verifies_valid_inequality_catches_counterexample_and_symbol_drift(self) -> None:
        contract = {
            "verifier_config": {
                "constraints": [
                    {"metric": "h", "op": "<=", "limit": 2.0},
                    {"metric": "c_f", "op": "between", "low": 0.1, "high": 0.95},
                ]
            }
        }
        day1_eqs = [analyze_equation(r"P_{in} = \frac{1}{2}\rho A U_0^3")]
        day2_eqs = [
            analyze_equation(r"P_{in} = V \cdot I"),       # Symbol drift on P_in!
            analyze_equation(r"h + c_f \le 4.0"),          # Holds on h in [0,2], c_f in [0.1,0.95]
            analyze_equation(r"h \le 1.2"),                # Violated when h in (1.2, 2.0] -> counterexample!
        ]
        audit = audit_equations_against_contract(day2_eqs, contract=contract, prev_equations=day1_eqs)
        self.assertEqual(len(audit["drift_alerts"]), 1)
        self.assertEqual(audit["drift_alerts"][0]["symbol"], "P_in")
        self.assertEqual(audit["equations"][0]["verification"]["status"], "DEFINITION_SYMBOL_DRIFT")
        self.assertEqual(audit["equations"][1]["verification"]["status"], "VERIFIED_ON_BOUNDS")
        self.assertEqual(audit["equations"][2]["verification"]["status"], "COUNTEREXAMPLE_FOUND")
        self.assertGreaterEqual(len(audit["counterexamples"]), 1)


class SixFormatDocumentCodecAndDailyRelayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = CollaborationStore(Path(self.tmp.name) / "daily_relay.sqlite3")
        self.service = StudioService(self.store, REPO_ROOT)

    def test_all_six_formats_encode_and_roundtrip_decode_with_equations(self) -> None:
        q = self.service.create_quest(template_id="physics_envelope_inverse")
        qid = q["quest_id"]
        self.service.freeze_quest(qid)

        # Seed Day 1 inbound with math equations + valid spec
        day1_md = r"""# 状态报告 S1：串联双腔空气射流推导
- 结论 1：稳态平均推力满足 $$F = \frac{1}{2}\rho A U_0^2 C_f$$ 且波形常数 $C_{\max} \le 0.9504$。
- 结论 2：输入功率暂按流体动能口径 $P_{in} = \frac{1}{2}\rho A U_0^3$ 建模。

```json
{
  "name": "Day1 · 串联双腔空气射流",
  "spec": {
    "metrics": {
      "skin_thickness_mm": 1.75,
      "avg_thrust_uN": 0.048,
      "power_thermal_index": 0.76,
      "low_end_continuity": 0.96
    }
  }
}
```
"""
        self.service.import_research_exchange(qid, raw_text=day1_md, day_number=1, source_platform="alibaba_bermuda")
        packet = self.service.export_research_exchange(qid, day_number=1, persist=True)
        self.assertGreaterEqual(len(packet["equations"]), 2)

        magic_checks = {
            "md": lambda b: b.startswith(b"---"),
            "json": lambda b: json.loads(b.decode("utf-8"))["schema"] == "phoenix-research-exchange/v1",
            "docx": lambda b: b.startswith(b"PK\x03\x04"),
            "xlsx": lambda b: b.startswith(b"PK\x03\x04"),
            "pptx": lambda b: b.startswith(b"PK\x03\x04"),
            "pdf": lambda b: b.startswith(b"%PDF"),
        }
        for fmt, check in magic_checks.items():
            enc = encode_exchange_document(packet, fmt)
            self.assertTrue(check(enc["content_bytes"]), f"Magic bytes check failed for {fmt}")
            dec = decode_document(enc["content_bytes"], enc["filename"])
            self.assertGreater(len(dec["raw_text"]), 80, f"Decoded text too short for {fmt}")
            self.assertGreaterEqual(len(dec["equations"]), 1, f"Lost equations on round-trip for {fmt}")

    def test_excel_parameter_sheet_auto_extracts_verifiable_spec_and_formulas(self) -> None:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "JetParams"
        ws.append(["metric", "value", "unit"])
        ws.append(["skin_thickness_mm", 1.68, "mm"])
        ws.append(["avg_thrust_uN", 0.052, "uN"])
        ws.append(["power_thermal_index", 0.72, "idx"])
        ws.append(["low_end_continuity", 0.95, "score"])
        ws.append(["combined_check", "=B2+B4", "formula"])
        buf = io.BytesIO()
        wb.save(buf)

        dec = decode_document(buf.getvalue(), "day2_bermuda_sweep.xlsx")
        self.assertEqual(dec["format"], "xlsx")
        self.assertEqual(len(dec["extra_proposals"]), 1)
        self.assertAlmostEqual(dec["extra_proposals"][0]["spec"]["metrics"]["skin_thickness_mm"], 1.68)
        self.assertGreaterEqual(dec["stats"]["excel_formulas"], 1)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_daily_relay_http_multifile_upload_drift_and_six_format_exports(self) -> None:
        from docx import Document
        from fastapi.testclient import TestClient
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        q = self.service.create_quest(template_id="physics_envelope_inverse")
        qid = q["quest_id"]
        self.service.freeze_quest(qid)

        # Build a real Word (.docx) with native OMML equation for Day 1
        d1 = Document()
        d1.add_heading("Day 1 百慕大推导报告", level=1)
        p1 = d1.add_paragraph("第一天采用流体动能功率口径：")
        p1._p.append(latex_to_omml_element(r"P_{in} = \frac{1}{2}\rho A U_0^3"))
        b1 = io.BytesIO()
        d1.save(b1)

        # Build a Day 2 Word (.docx) where P_in switches to electrical power V*I -> triggers cross-day drift!
        d2 = Document()
        d2.add_heading("Day 2 百慕大进阶推导报告", level=1)
        p2 = d2.add_paragraph("第二天改用电功率口径：")
        p2._p.append(latex_to_omml_element(r"P_{in} = V \cdot I"))
        b2 = io.BytesIO()
        d2.save(b2)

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
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"relay-http-{n}"}

            # 1) Upload Day 1 Word file with OMML equation
            r1 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/upload-import",
                json={
                    "day_number": 1,
                    "source_platform": "alibaba_bermuda",
                    "files": [{"filename": "day1_s1.docx", "content_base64": base64.b64encode(b1.getvalue()).decode("ascii")}],
                },
                headers=hdr(),
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r1.json()["checkpoint"]["day_number"], 1)
            self.assertGreaterEqual(len(r1.json()["checkpoint"]["equations"]), 1)

            # 2) Preview Day 2 Word file -> must catch DEFINITION_SYMBOL_DRIFT on P_in!
            r2_prev = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/upload-preview",
                json={
                    "day_number": 2,
                    "source_platform": "alibaba_bermuda",
                    "files": [{"filename": "day2_s2.docx", "content_base64": base64.b64encode(b2.getvalue()).decode("ascii")}],
                },
                headers=hdr(),
            )
            self.assertEqual(r2_prev.status_code, 200, r2_prev.text)
            drifts = r2_prev.json()["parsed"]["math_audit"]["drift_alerts"]
            self.assertEqual(len(drifts), 1)
            self.assertEqual(drifts[0]["symbol"], "P_in")

            # 3) Import Day 2 -> auto-escalates verdict to DEFINITION_DRIFT!
            r2 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/upload-import",
                json={
                    "day_number": 2,
                    "source_platform": "alibaba_bermuda",
                    "files": [{"filename": "day2_s2.docx", "content_base64": base64.b64encode(b2.getvalue()).decode("ascii")}],
                },
                headers=hdr(),
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(r2.json()["checkpoint"]["verdict_state"], "DEFINITION_DRIFT")

            # 4) Verify Daily Relay summary via GET /exchange
            r_led = client.get(f"/api/collaboration/studio/quests/{qid}/exchange")
            self.assertEqual(r_led.status_code, 200, r_led.text)
            relay = r_led.json()["daily_relay"]
            self.assertEqual(relay["current_day"], 2)
            self.assertEqual(len(relay["days"]), 2)
            self.assertEqual(len(relay["latest_diff"]["drift_alerts"]), 1)

            # 5) Export ALL 6 formats via POST /exchange/export-file
            for fmt in ("md", "json", "docx", "xlsx", "pptx", "pdf"):
                r_exp = client.post(
                    f"/api/collaboration/studio/quests/{qid}/exchange/export-file",
                    json={"format": fmt, "day_number": 2, "persist": False},
                    headers=hdr(),
                )
                self.assertEqual(r_exp.status_code, 200, f"{fmt}: {r_exp.text}")
                body = r_exp.json()
                self.assertTrue(body["filename"].endswith(f".{fmt}"))
                raw = base64.b64decode(body["content_base64"])
                self.assertGreater(len(raw), 50)

            # 6) Standalone Math Audit API
            r_ma = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/math-audit",
                json={"raw_text": r"检验式 $$x^2 + 1 \ge 1$$", "extra_bounds": {"x": [-5.0, 5.0]}},
                headers=hdr(),
            )
            self.assertEqual(r_ma.status_code, 200, r_ma.text)
            self.assertEqual(r_ma.json()["verified_count"], 1)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "optional FastAPI dependency")
    def test_multiformat_bermuda_consensus_split_and_memory_sync(self) -> None:
        from docx import Document
        from fastapi.testclient import TestClient
        from PIL import Image, ImageDraw
        from reportlab.pdfgen import canvas as rl_canvas
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store

        q = self.service.create_quest(template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        # 1) Prepare MD (#1 & #2 Bermuda export format), multi-card HTML (#5 & #7), DOCX (#8), PDF (#9), PNG & JPG
        md1 = (
            "引理\n#1 · N2 · N2.s4 · 12/6 12:24\n"
            "零净质量流射流波形常数普适上界 C_max 与正弦常数 C_sin\n"
            "周期平均反作用力满足 $$F = \\kappa C (\\rho A)^{1/3} P_k^{2/3}$$，C_max ≈ 0.950441。\n"
            "容器运行中\nCPU 2.0 / 32 核\n内存 234.8 MB / 64 GB\n"
        ).encode("utf-8")

        md2 = (
            "查看命题\n\n引理\n#2 · N2 · N2.s3 · 12/6 12:29\n"
            "半波对称下天花板 2^{-1/3}，正弦驱动谐振腔占空比非对称增益不可达\n"
            "正弦驱动+奇对称非线性+周期响应唯一下，出口流半波对称。\n"
            "关键假设\n集总近似（腔线度 << c/f_max）\n零净质量流\n"
        ).encode("utf-8")

        html_multi = (
            "<!doctype html><html><body>"
            "<article><p>否定性结果</p><h3>#5 · N2 · N2.s5 · 12/7 02:46</h3>"
            "<p>恒 Cd 孔口分级降幅永不使串联双腔效率超单腔</p>"
            "<p>中间颈必引入非负耗散 P_mid >= 0，dead_end。</p>"
            "<annotation encoding='application/x-tex'>P_k \\le C_d^2 P</annotation></article>"
            "<article><p>引理</p><h3>#7 · N2 · N2.s8 · 12/7 04:07</h3>"
            "<p>解读A+行程约束 Q0<=chi*V1*omega 复活双腔低频模</p>"
            "<p>显式域内双腔严格优于单腔，验证点增益 246.64x。</p>"
            "<table><tr><th>metric</th><th>value</th></tr><tr><td>gain</td><td>246.64</td></tr></table>"
            "</article></body></html>"
        ).encode("utf-8")

        # Word (.docx)
        doc_buf = io.BytesIO()
        wdoc = Document()
        wdoc.add_paragraph("否定性结果")
        wdoc.add_paragraph("#8 · N2 · N2.s25 · 12/8 05:29")
        wdoc.add_paragraph("恒 Cd 无源 N 级级联死路：总损耗预算固定 <= 16.70%")
        wdoc.add_paragraph("仅首级受驱时每级中间颈均引入正耗散，纯无源多级无法放大时均功率效率。")
        wdoc.save(doc_buf)
        docx_bytes = doc_buf.getvalue()

        # PDF (.pdf)
        pdf_buf = io.BytesIO()
        cv = rl_canvas.Canvas(pdf_buf)
        cv.drawString(40, 780, "#9 · N2 · N2.s23 · 12/8 06:49")
        cv.drawString(40, 755, "RDE passive single-point ring dead_end length factor >= 4x")
        cv.showPage()
        cv.save()
        pdf_bytes = pdf_buf.getvalue()

        # PNG & JPG screenshots
        img = Image.new("RGB", (640, 180), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((24, 30), "#10 - N2 - N2.s22", fill=(0, 0, 0))
        draw.text((24, 72), "Ejector passive entrainment dead_end", fill=(0, 0, 0))
        png_buf = io.BytesIO()
        img.save(png_buf, format="PNG")
        jpg_buf = io.BytesIO()
        img.save(jpg_buf, format="JPEG", quality=92)

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            seq = 0

            def hdr() -> dict[str, str]:
                nonlocal seq
                seq += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"cons-fmt-{seq}"}

            # A) Parse & auto-split across ALL 6 consensus formats (MD, HTML, DOCX, PDF, PNG, JPG)
            r_parse = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/parse-consensus-files",
                json={
                    "day_number": 4,
                    "files": [
                        {"filename": "#1 · N2 · N2.s4 · 126 1224.md", "content_base64": base64.b64encode(md1).decode("ascii")},
                        {"filename": "#2 · N2 · N2.s3 · 126 1229.md", "content_base64": base64.b64encode(md2).decode("ascii")},
                        {"filename": "bermuda_pool_export.html", "content_base64": base64.b64encode(html_multi).decode("ascii")},
                        {"filename": "#8_passive_n_stage.docx", "content_base64": base64.b64encode(docx_bytes).decode("ascii")},
                        {"filename": "#9_rde_ring.pdf", "content_base64": base64.b64encode(pdf_bytes).decode("ascii")},
                        {"filename": "#10_consensus_shot.png", "content_base64": base64.b64encode(png_buf.getvalue()).decode("ascii")},
                        {"filename": "#11_consensus_shot.jpg", "content_base64": base64.b64encode(jpg_buf.getvalue()).decode("ascii")},
                    ],
                },
                headers=hdr(),
            )
            self.assertEqual(r_parse.status_code, 200, r_parse.text)
            parsed = r_parse.json()
            self.assertEqual(parsed["total_files"], 7)
            # 1 (md1) + 1 (md2) + 2 (html_multi split into #5 and #7!) + 1 (docx) + 1 (pdf) + 1 (png) + 1 (jpg) = 8 items
            self.assertEqual(parsed["total_items"], 8)
            items = parsed["items"]
            by_tag = {it["tag"]: it for it in items}
            self.assertIn("#1", by_tag)
            self.assertIn("#2", by_tag)
            self.assertIn("#5", by_tag)
            self.assertIn("#7", by_tag)
            self.assertIn("#8", by_tag)
            self.assertIn("#9", by_tag)
            self.assertEqual(by_tag["#1"]["verdict_hint"], "GO")
            self.assertNotIn("容器运行中", by_tag["#1"]["text"])
            self.assertEqual(by_tag["#2"]["node_ref"], "N2 · N2.s3")
            self.assertGreaterEqual(len(by_tag["#2"]["assumptions"]), 2)
            self.assertEqual(by_tag["#5"]["verdict_hint"], "NO_EFFECT")
            self.assertEqual(by_tag["#5"]["source_format"], "html")
            self.assertEqual(by_tag["#7"]["verdict_hint"], "GO")
            self.assertEqual(by_tag["#8"]["source_format"], "docx")
            self.assertEqual(by_tag["#8"]["verdict_hint"], "NO_EFFECT")
            self.assertEqual(by_tag["#9"]["source_format"], "pdf")
            img_items = [it for it in items if it["source_format"] in {"png", "jpg"}]
            self.assertEqual(len(img_items), 2)
            self.assertEqual(img_items[0]["image_meta"]["width"], 640)

            # B) Import split consensus items -> persists into BOTH Phoenix Consensus Memories & Canvas Candidates
            r_imp = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/upload-import",
                json={
                    "source_platform": "alibaba_bermuda",
                    "day_number": 4,
                    "consensus_items": [
                        {
                            "tag": it["tag"],
                            "title": it["title"],
                            "card_type": it["card_type"],
                            "node_ref": it["node_ref"],
                            "trunk_label": it["trunk_label"],
                            "round_index": it["round_index"],
                            "status_hint": it["status_hint"],
                            "source_filename": it["source_filename"],
                            "source_format": it["source_format"],
                            "text": it["text"],
                        }
                        for it in [by_tag["#1"], by_tag["#2"], by_tag["#5"]]
                    ],
                    "auto_create_candidate": True,
                    "sync_consensus_memories": True,
                },
                headers=hdr(),
            )
            self.assertEqual(r_imp.status_code, 200, r_imp.text)
            imp_body = r_imp.json()
            self.assertEqual(len(imp_body["consensus_candidates"]), 3)
            self.assertEqual(len(imp_body["consensus_memories"]), 3)
            mem_kinds = {m["title"].split()[0]: m["kind"] for m in imp_body["consensus_memories"]}
            self.assertEqual(mem_kinds["#1"], "finding")
            self.assertEqual(mem_kinds["#2"], "finding")
            self.assertEqual(mem_kinds["#5"], "failure")

    def test_exchange_multi_model_ai_redteam_review(self):
        from fastapi.testclient import TestClient
        from collaboration.studio_service import StudioService
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        calls: list[dict] = []

        def fake_invoker(**kwargs):
            calls.append(kwargs)
            rid = kwargs["route_id"]
            if rid == "codex-astra-discussion":
                payload = {
                    "executive_summary": "G.2 海平面 1kPa 引气存在严重内部拥塞陷阱，建议切换 11km 冷外涵道 PR=2.2–3.0。",
                    "consensus_comprehension": [
                        {
                            "tag": "#13",
                            "title": "ZNMF 热流封顶",
                            "meaning": "500 W/m² 下纯 ZNMF 上限仅 8.31 Pa，无法触及 Tier-2。",
                            "trust_level": "verified",
                            "evidence_note": "能量守恒 + P_e ~ C_mu^(3/2)",
                        }
                    ],
                    "redteam_findings": [
                        {
                            "severity": "critical",
                            "title": "1 kPa 低压头导致内部风道 Ma=0.90 拥塞",
                            "detail": "3.72 kg/(s·m²) 在 10mm 蒙皮输运 1m 处流速 310 m/s。",
                            "affected_metric": "internal_duct_mach",
                        }
                    ],
                    "verdict_recommendations": [
                        {"target": "G.2", "recommended_verdict": "FAIL_CLOSED", "reason": "缺 low_end 且内部拥塞"}
                    ],
                    "stop_directives": ["STOP 海平面 1kPa 不可压缩鼓风机建模", "STOP 纯封闭 ZNMF 冲 Tier-2"],
                    "target_question": "TARGET 1: 切换至 11km 冷涵道 PR=2.2–3.0 并校验 Fanno 摩阻；TARGET 2: 证成 low_end >= 0.95。",
                    "suggested_focus_title": "11km 冷涵道引气 × Coanda 先导比例阀",
                }
                return {
                    "receipt_id": "sturun_gpt_1",
                    "route_id": rid,
                    "route_label": "GPT 6.2 Astra · Codex",
                    "requested_model": "gpt-6.2-astra",
                    "actual_model": "gpt-6.2-astra",
                    "actual_model_display": "gpt-6.2-astra",
                    "elapsed_seconds": 4.2,
                    "cost_usd": 0.0,
                    "text": f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```",
                }
            # Fallback Markdown prose response for DeepSeek route
            return {
                "receipt_id": "sturun_ds_2",
                "route_id": rid,
                "route_label": "DeepSeek V4.1 Flash · DeepSeek Harness",
                "requested_model": "deepseek-flash",
                "actual_model": "deepseek-flash",
                "actual_model_display": "deepseek-flash",
                "elapsed_seconds": 2.1,
                "cost_usd": 0.001,
                "text": (
                    "### 总评\n已审阅材料，发现海平面模型越界。\n\n"
                    "### STOP 剪枝令\n- 停止海平面 1kPa 建模\n- 停止无源多级引射\n\n"
                    "### TARGET 明日靶点\n1. 在 11km/Ma0.85 下验证 PR=2.2 可压缩引气。\n2. 补齐 low_end_continuity。"
                ),
            }

        svc = StudioService(self.store, Path(__file__).resolve().parents[1], route_invoker=fake_invoker)
        q = svc.create_quest(title="AI 红队审阅测试", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            seq = 0

            def hdr() -> dict[str, str]:
                nonlocal seq
                seq += 1
                return {"X-Phoenix-CSRF": csrf, "Idempotency-Key": f"ai-rev-{seq}"}

            # 1) Empty context -> 422 Fail-Closed
            r_empty = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={"route_id": "codex-astra-discussion", "day_number": 4, "scope": "both"},
                headers=hdr(),
            )
            self.assertEqual(r_empty.status_code, 422)

            # 2) Automatic JSON review via GPT 6.2 Astra with draft consensus + raw text
            r_gpt = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "codex-astra-discussion",
                    "day_number": 4,
                    "scope": "draft",
                    "raw_text": "G.2 开放引气案：海平面 Δp_b=1 kPa，引气率 3.72 kg/(s·m²)，σ_F=144.2 Pa。",
                    "consensus_items": [
                        {"tag": "#13", "title": "ZNMF 热流上限", "card_type": "否定性结果", "text": "500 W/m² 下纯 ZNMF <= 8.31 Pa。"}
                    ],
                    "extra_instruction": "重点核查内部导气是否拥塞",
                },
                headers=hdr(),
            )
            self.assertEqual(r_gpt.status_code, 200, r_gpt.text)
            body = r_gpt.json()
            self.assertEqual(body["mode"], "automatic_review")
            self.assertEqual(body["parse_mode"], "json")
            self.assertEqual(body["route"]["route_id"], "codex-astra-discussion")
            self.assertEqual(body["review"]["redteam_findings"][0]["severity"], "critical")
            self.assertIn("STOP 海平面 1kPa", body["review"]["stop_directives_text"])
            self.assertIn("PR=2.2", body["review"]["target_question"])
            self.assertIn("重点核查内部导气是否拥塞", calls[-1]["prompt"])

            # 3) Switch route to DeepSeek Flash + test graceful Markdown prose fallback
            r_ds = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "dsh-deepseek-flash",
                    "day_number": 4,
                    "scope": "draft",
                    "raw_text": "Day 4 报告摘要",
                },
                headers=hdr(),
            )
            self.assertEqual(r_ds.status_code, 200, r_ds.text)
            ds_body = r_ds.json()
            self.assertEqual(ds_body["parse_mode"], "markdown_fallback")
            self.assertIn("停止海平面 1kPa 建模", ds_body["review"]["stop_directives_text"])
            self.assertIn("PR=2.2", ds_body["review"]["target_question"])

            # 4) Manual handoff route (Gemini 4 Neon) -> returns copyable prompt packet without calling invoker
            prev_calls = len(calls)
            r_manual = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "antigravity-gemini-4-neon",
                    "day_number": 4,
                    "scope": "draft",
                    "raw_text": "Day 4 报告摘要",
                },
                headers=hdr(),
            )
            self.assertEqual(r_manual.status_code, 200, r_manual.text)
            m_body = r_manual.json()
            self.assertEqual(m_body["mode"], "manual_packet")
            self.assertEqual(len(calls), prev_calls)
            self.assertIn("审核与推进铁律", m_body["manual_prompt"])

    def test_exchange_readiness_radar_manifest_and_zero_truncation(self):
        from fastapi.testclient import TestClient
        from collaboration.studio_service import StudioService
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        svc = StudioService(self.store, Path(__file__).resolve().parents[1])
        q = svc.create_quest(title="Pre-Flight 缺件路径雷达测试", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        # Create an old round-1 candidate + a latest round-6 GO + a round-7 PENDING branch (G.5a)
        c_old = svc.create_manual_candidate(qid, name="旧节点 #7", trunk_label="旧主干", round_index=1, hypothesis="旧基线", auto_verify=False)["candidate"]
        c_new = svc.create_manual_candidate(qid, name="G.3 最新方案", trunk_label="M2主攻", round_index=6, hypothesis="11km 冷涵道比例阀", verdict_hint="GO", auto_verify=False)["candidate"]
        c_pending = svc.create_manual_candidate(qid, name="G.5a 双向吹吸同口换向", trunk_label="M2主攻", round_index=7, hypothesis="待立项同口径 PK 分支", verdict_hint="PENDING", auto_verify=False)["candidate"]

        # Create a long (>600 chars) consensus memory #18 so we verify ZERO 220-char truncation!
        long_marker = "UNIQUE_FULL_BODY_MARKER_8862_NO_TRUNCATION"
        long_body = ("详细推导：" + ("11km 冷涵道 PR=2.5 可压缩计算链。" * 25) + f" {long_marker}")
        svc.create_memory(
            kind="finding",
            domain="physics",
            quest_id=qid,
            title="#18 契约v6终版裁决 G.3 GO",
            summary=long_body,
            tags=["#18"],
        )

        # Build a temporary 1:1 local Bermuda mirror directory
        mirror_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(mirror_tmp.cleanup)
        local_mirror = Path(mirror_tmp.name) / "BermudaMirror"
        (local_mirror / "共识池").mkdir(parents=True)
        (local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s3").mkdir(parents=True)
        (local_mirror / "共识池" / "#14 · N4 · 统一设计点.md").write_text("#14 local file", encoding="utf-8")
        (local_mirror / "workspace" / "nodes" / "N4" / "stage2_report.md").write_text(
            "# Stage 2 Report\nLOCAL_MIRROR_STAGE2_REPORT_CONTENT_9911", encoding="utf-8"
        )
        (local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s3" / "fanno_model.py").write_text("# fanno", encoding="utf-8")

        # Seed Day 4 inbound checkpoint with a known file content to test SHA-256 duplicate blocking
        old_doc = b"# Legacy Round-2 Report V1\nExactly identical bytes from Day 4."
        svc.import_research_exchange_upload(
            qid,
            files=[{"filename": "V1_20261209.md", "content_base64": base64.b64encode(old_doc).decode("ascii")}],
            day_number=4,
            auto_create_candidate=False,
        )

        manifest_block = json.dumps({
            "schema": "bermuda-handoff-manifest/v1",
            "day": 5,
            "node_id": "N4",
            "top_report_updated": False,
            "new_consensus_ids": ["#18"],
            "depends_on_consensus": ["#14", "#15"],
            "files": [
                {"path": "/workspace/nodes/N4/stage2_report.md", "priority": "required", "change": "new", "role": "Stage 2 总报告"},
                {"path": "/workspace/nodes/N4/phoenix_spec_v6.json", "priority": "required", "change": "new", "role": "契约 v6 Spec"},
                {"path": "/workspace/nodes/N4/agents/N4.s3/fanno_model.py+results.md", "priority": "optional", "change": "new", "role": "Fanno 模型"},
            ],
        }, ensure_ascii=False)

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]
            hdr = {"X-Phoenix-CSRF": csrf, "Idempotency-Key": "readiness-radar-1"}

            res = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/readiness-check",
                json={
                    "day_number": 5,
                    "scope": "both",
                    "candidate_id": c_old["candidate_id"],
                    "raw_text": f"交付清单：\n```json\n{manifest_block}\n```",
                    "files": [{"filename": "V1_20261211.md", "content_base64": base64.b64encode(old_doc).decode("ascii")}],
                    "local_bermuda_dir": str(local_mirror),
                    "include_pending_branches": True,
                    "include_local_workspace_files": True,
                },
                headers=hdr,
            )
            self.assertEqual(res.status_code, 200, res.text)
            data = res.json()

            # 1) Blocked because of duplicate old file + missing #14/#15 consensus!
            self.assertEqual(data["status"], "blocked")
            self.assertTrue(data["manifest_found"])
            self.assertEqual(len(data["duplicate_alerts"]), 1)
            self.assertIn("V1_20261211.md", data["duplicate_alerts"][0]["filename"])

            # 2) Missing consensus distinguishes local_only_not_imported (#14) vs missing_from_bermuda (#15)
            mc_by_tag = {m["tag"]: m["status"] for m in data["missing_consensus"]}
            self.assertEqual(mc_by_tag["#14"], "local_only_not_imported")
            self.assertEqual(mc_by_tag["#15"], "missing_from_bermuda")
            self.assertNotIn("#18", mc_by_tag)

            # 3) Manifest files expand '+' shorthand AND match local 1:1 mirror accurately!
            f_by_rel = {f["rel_path"]: f for f in data["manifest_files"]}
            self.assertEqual(f_by_rel["nodes/N4/stage2_report.md"]["status"], "ready_local")
            self.assertEqual(f_by_rel["nodes/N4/phoenix_spec_v6.json"]["status"], "missing")
            self.assertEqual(f_by_rel["nodes/N4/agents/N4.s3/fanno_model.py"]["status"], "ready_local")
            self.assertEqual(f_by_rel["nodes/N4/agents/N4.s3/results.md"]["status"], "missing")

            # 4) Stale focus detection + PENDING branch auto-injection + ZERO truncation of #18 & local stage2_report!
            self.assertTrue(data["focus_is_stale"])
            self.assertIn(data["recommended_focus"]["candidate_id"], {c_new["candidate_id"], c_pending["candidate_id"]})
            self.assertIn(long_marker, data["preview_prompt"])
            self.assertIn("LOCAL_MIRROR_STAGE2_REPORT_CONTENT_9911", data["preview_prompt"])
            self.assertIn("G.5a 双向吹吸同口换向", data["preview_prompt"])

    def test_exchange_temp_organizer_and_green_radar_rule(self):
        from fastapi.testclient import TestClient
        from collaboration.studio_service import StudioService
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        svc = StudioService(self.store, Path(__file__).resolve().parents[1])
        q = svc.create_quest(title="temp 自动归档与必下绿灯测试", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        # Seed #18 consensus memory & Day 5 inbound checkpoint so consensus chain is clean
        svc.create_memory(
            kind="finding",
            domain="physics",
            quest_id=qid,
            title="#18 Stage 2 G.3 裁决",
            summary="引用 /workspace/nodes/N4/stage2_report.md 与 /workspace/nodes/N4/phoenix_spec_v6.json。",
            tags=["#18"],
        )
        svc.import_research_exchange_upload(
            qid,
            raw_text="Day 5 摘要：引用 #18 与 /workspace/nodes/N4/stage2_report.md、/workspace/nodes/N4/phoenix_spec_v6.json。",
            day_number=5,
            auto_create_candidate=False,
        )

        mirror_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(mirror_tmp.cleanup)
        local_mirror = Path(mirror_tmp.name) / "BermudaMirror"
        temp_dir = local_mirror / "temp"
        temp_dir.mkdir(parents=True)

        # Before organizing: required files missing -> MUST NOT be green (status == warning)
        rd_before = svc.inspect_research_exchange_readiness(qid, day_number=5, local_bermuda_dir=str(local_mirror))
        self.assertEqual(rd_before["status"], "warning")
        self.assertEqual(rd_before["required_ready_count"], 0)
        self.assertEqual(rd_before["required_total_count"], 2)

        # Drop mixed Bermuda downloads into temp/ (including manifest, #19, S8, browser dup suffix, agent prefix, fingerprinted results.md, ambiguous results (2).md)
        manifest_payload = {
            "schema": "bermuda-handoff-manifest/v1",
            "day": 6,
            "node_id": "N4",
            "top_report_updated": False,
            "new_consensus_ids": ["#18"],
            "depends_on_consensus": [],
            "files": [
                {"path": "/workspace/nodes/N4/stage2_report.md", "priority": "required", "change": "new", "role": "Stage 2 总报告"},
                {"path": "/workspace/nodes/N4/phoenix_spec_v6.json", "priority": "required", "change": "new", "role": "契约 v6 Spec"},
                {"path": "/workspace/nodes/N4/agents/N4.s3/results.md", "priority": "optional", "change": "new", "role": "Fanno 摩擦"},
                {"path": "/workspace/nodes/N4/agents/N4.s4/results.md", "priority": "optional", "change": "new", "role": "承压屈曲"},
                {"path": "/workspace/nodes/N4/agents/N4.s7/results.md", "priority": "optional", "change": "new", "role": "Coanda 迟滞"},
                {"path": "/workspace/nodes/N2/agents/N2.s20/cmu.md", "priority": "optional", "change": "existing", "role": "动量系数"},
            ],
        }
        (temp_dir / "handoff_manifest_day6.json").write_text(json.dumps(manifest_payload, ensure_ascii=False), encoding="utf-8")
        (temp_dir / "#19 · N4 · N4.s13 · 1212 0900.md").write_text("#19 共识卡正文", encoding="utf-8")
        (temp_dir / "状态 S8.md").write_text("状态 S8 进展报告", encoding="utf-8")
        (temp_dir / "stage2_report.md").write_text("# Stage 2 Full Report\nG.3 GO", encoding="utf-8")
        (temp_dir / "phoenix_spec_v6 (1).json").write_text('{"skin_thickness_mm": 12.0}', encoding="utf-8")
        (temp_dir / "N4.s3__results.md").write_text("# Fanno results from prefix", encoding="utf-8")
        (temp_dir / "results.md").write_text("# N4.s7 Forster & Polonsky Coanda 迟滞分析\nhysteresis margin", encoding="utf-8")
        (temp_dir / "results (2).md").write_text("# Generic notes without identifiable keywords", encoding="utf-8")

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]

            r1 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/organize-temp",
                json={"day_number": 5, "local_bermuda_dir": str(local_mirror)},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-1"},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            body = r1.json()

            # Verify Pass 1 & Pass 2 routed files accurately
            self.assertTrue((local_mirror / "manifests" / "handoff_manifest_day6.json").is_file())
            self.assertTrue((local_mirror / "共识池" / "#19 · N4 · N4.s13 · 1212 0900.md").is_file())
            self.assertTrue((local_mirror / "状态 S8.md").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "stage2_report.md").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "phoenix_spec_v6.json").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s3" / "results.md").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s7" / "results.md").is_file())

            # Generic duplicate results (2).md MUST stay safely in temp/ as unresolved
            self.assertEqual(len(body["unresolved"]), 1)
            self.assertEqual(body["unresolved"][0]["filename"], "results (2).md")
            self.assertTrue((temp_dir / "results (2).md").is_file())

            # Because #19 was newly archived into local 共识池/ and not yet imported to Phoenix, radar flags it accurately
            rd_mid = body["readiness"]
            self.assertEqual(rd_mid["required_ready_count"], 2)
            self.assertEqual(rd_mid["required_total_count"], 2)
            self.assertLess(rd_mid["optional_ready_count"], rd_mid["optional_total_count"])
            self.assertTrue(any(m["tag"] == "#19" and m["status"] == "local_only_not_imported" for m in rd_mid["missing_consensus"]))

            # Once #19 is imported into Phoenix memories, EVEN WITH optional files STILL missing (2/4), radar MUST BE GREEN ('ready')!
            svc.create_memory(
                kind="finding",
                domain="physics",
                quest_id=qid,
                title="#19 新增共识条目",
                summary="#19 共识卡正文",
                tags=["#19"],
            )
            rd_green = svc.inspect_research_exchange_readiness(qid, day_number=5, local_bermuda_dir=str(local_mirror))
            self.assertEqual(rd_green["status"], "ready")
            self.assertEqual(rd_green["required_ready_count"], 2)
            self.assertEqual(rd_green["required_total_count"], 2)
            self.assertLess(rd_green["optional_ready_count"], rd_green["optional_total_count"])

            # Manual assignment resolves the ambiguous file cleanly and keeps radar GREEN!
            r2 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/organize-temp",
                json={
                    "day_number": 5,
                    "local_bermuda_dir": str(local_mirror),
                    "manual_assignments": {"results (2).md": "nodes/N4/agents/N4.s4/results.md"},
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-2"},
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            body2 = r2.json()
            self.assertEqual(len(body2["unresolved"]), 0)
            self.assertEqual(body2["readiness"]["temp_file_count"], 0)
            self.assertEqual(body2["readiness"]["status"], "ready")
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s4" / "results.md").is_file())

            # Identical SHA copy dropped into temp/ -> deduped cleanly
            (temp_dir / "stage2_report.md").write_text("# Stage 2 Full Report\nG.3 GO", encoding="utf-8")
            r3 = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/organize-temp",
                json={"day_number": 5, "local_bermuda_dir": str(local_mirror)},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-3"},
            )
            self.assertEqual(r3.status_code, 200, r3.text)
            self.assertEqual(len(r3.json()["deduped"]), 1)
            self.assertFalse((temp_dir / "stage2_report.md").exists())

            # Nested Bermuda agent/node folders + __pycache__/.jobs cache filtering + dry_run preview -> confirm distribute!
            (temp_dir / "N2" / "agents" / "N2.s20").mkdir(parents=True)
            (temp_dir / "N2" / "agents" / "N2.s20" / "cmu.md").write_text("# C_mu derivation", encoding="utf-8")
            (temp_dir / "N4.s10" / "__pycache__").mkdir(parents=True)
            (temp_dir / "N4.s10" / ".jobs" / "job_1").mkdir(parents=True)
            (temp_dir / "N4.s10" / "design_A.md").write_text("# Design A Coanda", encoding="utf-8")
            (temp_dir / "N4.s10" / "__pycache__" / "valve.cpython-311.pyc").write_bytes(b"\x00\x01pyc")
            (temp_dir / "N4.s10" / "__pycache__" / "valve.march.nbc").write_bytes(b"\x00\x02nbc")
            (temp_dir / "N4.s10" / ".jobs" / "job_1" / "command").write_text("python run.py", encoding="utf-8")
            (temp_dir / "N4.s12").mkdir(parents=True)
            (temp_dir / "N4.s12" / "phoenix_spec_v6.json").write_text('{"source": "N4.s12_build"}', encoding="utf-8")

            # Step 1: dry_run=True preview -> does NOT move files, ignores 3 cache files, projects optional ready!
            r4_dry = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/organize-temp",
                json={"day_number": 5, "local_bermuda_dir": str(local_mirror), "dry_run": True},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-4-dry"},
            )
            self.assertEqual(r4_dry.status_code, 200, r4_dry.text)
            d4 = r4_dry.json()
            self.assertTrue(d4["dry_run"])
            self.assertEqual(d4["processed_count"], 3)
            self.assertEqual(len(d4["unresolved"]), 0)
            self.assertEqual(d4["ignored_cache_count"], 3)
            self.assertEqual(d4["projected_readiness"]["status"], "ready")
            self.assertEqual(d4["projected_readiness"]["optional_ready_count"], d4["projected_readiness"]["optional_total_count"])
            # Ensure dry_run did NOT move files yet
            self.assertTrue((temp_dir / "N4.s10" / "design_A.md").is_file())
            self.assertFalse((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s10" / "design_A.md").exists())

            # Step 2: confirm distribute (dry_run=False) -> moves all 3 cleanly, preserves nodes/N4/phoenix_spec_v6.json untouched, cleans caches!
            r4_go = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/organize-temp",
                json={"day_number": 5, "local_bermuda_dir": str(local_mirror), "dry_run": False},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-4-go"},
            )
            self.assertEqual(r4_go.status_code, 200, r4_go.text)
            g4 = r4_go.json()
            self.assertFalse(g4["dry_run"])
            self.assertEqual(g4["processed_count"], 3)
            self.assertEqual(len(g4["unresolved"]), 0)
            self.assertEqual(g4["readiness"]["temp_file_count"], 0)
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N2" / "agents" / "N2.s20" / "cmu.md").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s10" / "design_A.md").is_file())
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s12" / "phoenix_spec_v6.json").is_file())
            # Crucial anti-collision assertion: N4/phoenix_spec_v6.json MUST remain untouched!
            self.assertEqual(
                (local_mirror / "workspace" / "nodes" / "N4" / "phoenix_spec_v6.json").read_text(encoding="utf-8"),
                '{"skin_thickness_mm": 12.0}',
            )
            # Caches cleaned from temp/
            self.assertFalse((temp_dir / "N4.s10").exists())
            self.assertEqual(list(temp_dir.iterdir()), [])

            # Deep multi-level nesting inside temp/ + pointing local_bermuda_dir mistakenly to temp/ + auto-flush before AI review!
            deep_dir = temp_dir / "Day6导出包" / "子文件夹A" / "N4.s11"
            deep_dir.mkdir(parents=True)
            (deep_dir / "design_B.md").write_text("# Deep nested design B", encoding="utf-8")
            (deep_dir / "__pycache__").mkdir(parents=True)
            (deep_dir / "__pycache__" / "junk.cpython-311.pyc").write_bytes(b"pyc")

            # Passing local_bermuda_dir=str(temp_dir) MUST auto-normalize back to local_mirror and detect staged files!
            r5_rd = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/readiness-check",
                json={"day_number": 5, "local_bermuda_dir": str(temp_dir)},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-5-rd"},
            )
            self.assertEqual(r5_rd.status_code, 200, r5_rd.text)
            rd5 = r5_rd.json()
            self.assertEqual(Path(rd5["local_bermuda_dir"]).resolve(), local_mirror.resolve())
            self.assertEqual(rd5["temp_file_count"], 1)

            # Submitting to AI model MUST automatically distribute all files out of temp/ and leave temp/ 100% EMPTY!
            r5_ai = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={
                    "route_id": "antigravity-gemini-4-neon",
                    "day_number": 5,
                    "scope": "both",
                    "local_bermuda_dir": str(temp_dir),
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "org-temp-5-ai"},
            )
            self.assertEqual(r5_ai.status_code, 200, r5_ai.text)
            ai5 = r5_ai.json()
            self.assertEqual(ai5["auto_temp_organize"]["processed_count"], 1)
            self.assertEqual(ai5["auto_temp_organize"]["temp_file_count_after"], 0)
            self.assertTrue((local_mirror / "workspace" / "nodes" / "N4" / "agents" / "N4.s11" / "design_B.md").is_file())
            self.assertEqual(list(temp_dir.iterdir()), [])

    def test_per_model_reasoning_effort_capabilities_and_strict_passthrough(self):
        from fastapi.testclient import TestClient
        from runners.cli import codex_command, dsh_patch_yaml, qwen_isolated_settings
        from runners.base import RunnerRequest
        from collaboration.studio_service import StudioService
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        # 1) Direct runner command/settings verification across models
        codex_prof = {"profile_id": "codex-astra-discussion", "runner": "codex_exec", "model": "gpt-6.2-astra", "executable": "codex.exe"}
        for lvl in ("low", "medium", "high", "xhigh", "ultra"):
            req = RunnerRequest(
                run_id="r1", task_id="t1", session_id="s1", role="reviewer",
                profile=codex_prof, native_session_id=None, prompt="hi",
                messages=[{"role": "user", "content": "hi"}], work_dir=Path(self.tmp.name),
                reasoning_effort=lvl,
            )
            self.assertIn(f'model_reasoning_effort="{lvl}"', codex_command(codex_prof, req))

        self.assertIn("reasoningEffort: low", dsh_patch_yaml("low", model="deepseek-flash"))
        self.assertIn("reasoningEffort: high", dsh_patch_yaml("high", model="deepseek-flash"))
        self.assertIn("reasoningEffort: max", dsh_patch_yaml("max", model="deepseek-flash"))
        self.assertIn("reasoningEffort: max", dsh_patch_yaml("xhigh", model="deepseek-flash"))
        with self.assertRaises(ValueError):
            dsh_patch_yaml("ultra", model="deepseek-flash")
        with self.assertRaises(ValueError):
            dsh_patch_yaml("medium", model="deepseek-flash")

        qwen_prof = {"model": "qwen4-max", "protocol": "openai", "base_url": "https://example.test/v1", "reasoning_efforts": ["low", "high", "xhigh"]}
        self.assertEqual(qwen_isolated_settings(qwen_prof, "high")["model"]["reasoningEffort"], "high")
        with self.assertRaises(ValueError):
            qwen_isolated_settings(qwen_prof, "ultra")

        # 2) Studio bootstrap & /exchange/ai-review Plan-A capability contract
        calls: list[dict] = []

        def fake_invoker(**kwargs):
            calls.append(kwargs)
            return {
                "receipt_id": f"sturun_{len(calls)}",
                "route_id": kwargs["route_id"],
                "route_label": kwargs["route_id"],
                "requested_model": "mock-model",
                "actual_model": "mock-model",
                "actual_model_display": "mock-model",
                "elapsed_seconds": 1.2,
                "cost_usd": 0.0,
                "text": '{"executive_summary":"ok","consensus_comprehension":[],"redteam_findings":[],"verdict_recommendations":[],"stop_directives":[],"target_question":"next"}',
            }

        svc = StudioService(self.store, Path(__file__).resolve().parents[1], route_invoker=fake_invoker)
        q = svc.create_quest(title="推理力度分模型能力测试", domain="physics", template_id="physics_envelope_inverse")
        qid = q["quest_id"]

        routes = svc.routes()
        by_id = {r["route_id"]: r for r in [*routes["primary_routes"], *routes["alternate_routes"]]}
        astra_lvls = [o["value"] for o in by_id["codex-astra-discussion"]["reasoning_capabilities"]["options"]]
        qwen_lvls = [o["value"] for o in by_id["qwen-qwen4-max"]["reasoning_capabilities"]["options"]]
        ds_lvls = [o["value"] for o in by_id["dsh-deepseek-flash"]["reasoning_capabilities"]["options"]]
        self.assertEqual(astra_lvls, ["low", "medium", "high", "xhigh", "ultra"])
        self.assertEqual(qwen_lvls, ["low", "high", "xhigh"])
        self.assertEqual(ds_lvls, ["low", "high", "max"])
        self.assertEqual(by_id["antigravity-gemini-4-neon"]["reasoning_capabilities"]["mode"], "prompt_guidance")

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]

            # Astra accepts 'ultra' and forwards it + records in receipt
            r_ultra = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={"route_id": "codex-astra-discussion", "day_number": 5, "scope": "draft", "raw_text": "Day 5 测试", "reasoning_effort": "ultra"},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "eff-ultra-1"},
            )
            self.assertEqual(r_ultra.status_code, 200, r_ultra.text)
            self.assertEqual(calls[-1]["reasoning_effort"], "ultra")
            self.assertEqual(r_ultra.json()["route"]["reasoning_effort"], "ultra")
            self.assertEqual(r_ultra.json()["route"]["reasoning_effort_label"], "Ultra")

            # DeepSeek accepts 'high' natively
            r_dsh = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={"route_id": "dsh-deepseek-flash", "day_number": 5, "scope": "draft", "raw_text": "Day 5 测试", "reasoning_effort": "high"},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "eff-dsh-high-1"},
            )
            self.assertEqual(r_dsh.status_code, 200, r_dsh.text)
            self.assertEqual(calls[-1]["reasoning_effort"], "high")
            self.assertEqual(r_dsh.json()["route"]["reasoning_effort_label"], "High")

            # DeepSeek strictly rejects unsupported 'ultra' with HTTP 422!
            r_bad = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={"route_id": "dsh-deepseek-flash", "day_number": 5, "scope": "draft", "raw_text": "Day 5 测试", "reasoning_effort": "ultra"},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "eff-dsh-bad-1"},
            )
            self.assertEqual(r_bad.status_code, 422)

            # Gemini manual handoff injects depth guidance into manual_prompt
            r_gem = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/ai-review",
                json={"route_id": "antigravity-gemini-4-neon", "day_number": 5, "scope": "draft", "raw_text": "Day 5 测试", "reasoning_effort": "medium"},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "eff-gem-med-1"},
            )
            self.assertEqual(r_gem.status_code, 200, r_gem.text)
            self.assertIn("[推理力度指引：Med（中）]", r_gem.json()["manual_prompt"])

    def test_civil_aero_sanitizer_and_local_evidence_bundle_zip(self):
        import zipfile
        from fastapi.testclient import TestClient
        from collaboration.research_exchange import sanitize_civil_aero_terminology
        from collaboration.studio_service import StudioService
        from web.api.app import app
        from web.api.routers.collaboration import get_collaboration_store
        from web.api.routers.studio import get_studio_service

        # 1) Direct sanitizer checks
        dirty = "面向无垂尾隐身构型与中型战斗机降雷达反射（RCS），测试军用风扇与 stealth 蒙皮。"
        clean = sanitize_civil_aero_terminology(dirty)
        for forbidden in ("隐身", "战斗机", "战机", "雷达", "RCS", "军用", "stealth"):
            self.assertNotIn(forbidden, clean)
        self.assertIn("无垂尾低阻气动构型", clean)
        self.assertIn("高涵道比涡扇发动机", clean)

        # 2) Full local bundle export (MD + TXT + JSON + CSV + NASA MERRA-2 CSV + ZIP)
        svc = StudioService(self.store, Path(__file__).resolve().parents[1])
        q = svc.create_quest(
            title="分布式射流蒙皮气动研究",
            domain="physics",
            template_id="physics_envelope_inverse",
            objective="面向无垂尾隐身战机降 RCS 的蒙皮测试",
        )
        qid = q["quest_id"]
        svc.create_manual_candidate(
            qid,
            name="G.3 比例分流阀",
            trunk_label="M2主攻",
            round_index=5,
            hypothesis="11km 冷外涵道引气低阻控制面",
            verdict_hint="GO",
            auto_verify=False,
        )
        svc.create_memory(
            kind="finding",
            domain="physics",
            quest_id=qid,
            title="#18 Stage 2 裁决",
            summary="适配隐身蒙皮与军用风扇的早期文本应被自动净化。",
            tags=["#18"],
        )

        proj_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(proj_tmp.cleanup)
        proj_root = Path(proj_tmp.name)
        local_bermuda = proj_root / "Bermuda"
        local_bermuda.mkdir(parents=True)
        (proj_root / "Data").mkdir(parents=True)
        (proj_root / "Data" / "atmosphere_envelope_merra2.csv").write_text(
            "pressure_hPa,alt_mean_km,T_mean_K,rho_mean_kg_m3\n226.32,11.21,224.40,0.3513\n",
            encoding="utf-8-sig",
        )

        app.dependency_overrides[get_collaboration_store] = lambda: self.store
        app.dependency_overrides[get_studio_service] = lambda: svc
        self.addCleanup(lambda: app.dependency_overrides.pop(get_collaboration_store, None))
        self.addCleanup(lambda: app.dependency_overrides.pop(get_studio_service, None))

        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            csrf = client.get("/api/collaboration/session").json()["csrf_token"]

            r = client.post(
                f"/api/collaboration/studio/quests/{qid}/exchange/export-bundle",
                json={
                    "day_number": 5,
                    "stop_directives": "STOP 军用隐身构型冗余探索",
                    "custom_question": "TARGET 1: 无垂尾民用固定翼飞机 G.5a/G.5b 气动控制 PK。",
                    "local_bermuda_dir": str(local_bermuda),
                    "include_atmosphere_csv": True,
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "bundle-exp-1"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertTrue(body["atmosphere_csv_included"])
            out_dir = Path(body["local_bundle_dir"])
            self.assertEqual(out_dir.resolve(), (proj_root / "Phoenix_to_Bermuda" / "Day_6").resolve())
            names = {f["filename"] for f in body["bundle_files"]}
            self.assertIn("phoenix_day6_bermuda_steering.md", names)
            self.assertIn("phoenix_day6_bermuda_chat.txt", names)
            self.assertIn("phoenix_candidates_metrics.csv", names)
            self.assertIn("phoenix_consensus_and_pitfalls.csv", names)
            self.assertIn("atmosphere_envelope_merra2.csv", names)
            self.assertTrue(any(n.endswith("_and_baselines.json") for n in names))

            # Verify dated + 6-char alphanumeric ZIP filename AND explicit mention inside prompt, MD, and JSON!
            zip_fn = body["zip_filename"]
            self.assertRegex(zip_fn, r"^phoenix_day6_\d{8}_[0-9a-z]{6}\.zip$")
            self.assertTrue(Path(body["zip_local_path"]).is_file())
            self.assertEqual(Path(body["zip_local_path"]).name, zip_fn)
            self.assertIn(f"shared/{zip_fn}", body["bermuda_short_prompt"])
            self.assertIn(f"shared/{zip_fn}", body["markdown"])

            # Verify every written disk file exists AND has ZERO forbidden stealth/military words!
            for f in body["bundle_files"]:
                fp = Path(f["local_path"])
                self.assertTrue(fp.is_file())
                txt = fp.read_text(encoding="utf-8-sig")
                for forbidden in ("隐身", "战斗机", "战机", "雷达", "RCS", "军用", "stealth"):
                    self.assertNotIn(forbidden, txt, f"Found {forbidden} in {fp.name}")
                if fp.name.endswith("_bermuda_chat.txt") or fp.name.endswith("_bermuda_steering.md") or fp.name.endswith("_and_baselines.json"):
                    self.assertIn(zip_fn, txt)

            # Verify ZIP archive contains all 6 files cleanly
            zbytes = base64.b64decode(body["zip_base64"])
            with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
                self.assertEqual(set(zf.namelist()), names)


if __name__ == "__main__":
    unittest.main()
