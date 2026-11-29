"""Unit & HTTP API tests for TypeSafe AI JEV (System One) direct integration."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import unittest
from unittest.mock import patch

from collaboration.domain import CollaborationError
from runners import jev_client


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self, limit: int = -1) -> bytes:
        return self._raw if limit < 0 else self._raw[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FakeOpener:
    def __init__(self, payload: dict, status: int = 200):
        self.payload = payload
        self.status = status
        self.captured_requests = []

    def open(self, request, timeout=None):
        self.captured_requests.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "headers": dict(request.header_items()),
                "body": json.loads(request.data.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return _FakeResponse(self.payload, status=self.status)


class JevClientUnitTests(unittest.TestCase):
    def test_mask_secret_never_exposes_plaintext(self):
        secret = "ts_live_9876543210abcdef"
        masked = jev_client.mask_secret(secret)
        self.assertNotIn("9876543210", masked)
        self.assertTrue(masked.startswith("ts_"))
        self.assertTrue(masked.endswith("cdef"))
        self.assertEqual(jev_client.mask_secret(""), "")

    def test_validate_questions_enforces_systemone_primitives(self):
        valid = jev_client.validate_jev_questions(
            {
                "domain_route": {
                    "type": "choice",
                    "instructions": "Select domain",
                    "criteria": {"strategy": "Trading", "network": "Topology"},
                },
                "novelty": {
                    "type": "score",
                    "instructions": "Score novelty 0-2",
                    "criteria": {"0": "Duplicate", "1": "Incremental", "2": "Novel"},
                },
                "is_contradictory": {
                    "type": "noul",
                    "instructions": "Does the spec contradict the prose?",
                },
            }
        )
        self.assertEqual(set(valid), {"domain_route", "novelty", "is_contradictory"})
        self.assertEqual(valid["novelty"]["criteria"], ["Duplicate", "Incremental", "Novel"])

        with self.assertRaises(CollaborationError):
            jev_client.validate_jev_questions({})
        with self.assertRaises(CollaborationError):
            jev_client.validate_jev_questions(
                {"bad": {"type": "choice", "instructions": "Pick one"}}  # missing criteria
            )
        with self.assertRaises(CollaborationError):
            jev_client.validate_jev_questions(
                {"bad": {"type": "chat", "instructions": "Not a System One primitive"}}
            )

    def test_evaluate_jev_sends_official_payload_and_normalizes_answers(self):
        fake_key = "ts_test_secret_key_123456"
        opener = _FakeOpener(
            {
                "model": "jev-1.14.0",
                "answers": {
                    "is_contradictory": {"type": "noul", "noul": 0.12},
                    "route": {
                        "type": "choice",
                        "choice": "strategy",
                        "confidence": 0.91,
                        "probabilities": {"strategy": 0.94, "network": 0.06},
                    },
                },
                "usage": {"input_tokens": 88, "output_tokens": 0},
            }
        )
        with (
            patch.dict(os.environ, {jev_client.JEV_ENV_VAR: fake_key}, clear=False),
            patch.object(jev_client, "_read_windows_user_env", return_value=None),
        ):
            res = jev_client.evaluate_jev(
                state="Test oscillation candidate state",
                questions={
                    "is_contradictory": {"type": "noul", "instructions": "Contradictory?"},
                    "route": {
                        "type": "choice",
                        "instructions": "Which track?",
                        "criteria": {"strategy": "Strategy", "network": "Network"},
                    },
                },
                model="jev-latest",
                opener=opener,
            )

        self.assertEqual(len(opener.captured_requests), 1)
        sent = opener.captured_requests[0]
        self.assertEqual(sent["url"], "https://api.typesafe.ai/v1/systemone")
        self.assertEqual(sent["method"], "POST")
        self.assertEqual(sent["headers"]["Authorization"], f"Bearer {fake_key}")
        self.assertEqual(sent["body"]["model"], "jev-latest")
        self.assertEqual(res["actual_model"], "jev-1.14.0")
        self.assertAlmostEqual(res["answers"]["is_contradictory"]["noul"], 0.12)
        self.assertEqual(res["answers"]["route"]["choice"], "strategy")
        self.assertNotIn(fake_key, json.dumps(res, ensure_ascii=False))

    def test_evaluate_jev_rejects_missing_key_cleanly(self):
        with (
            patch.dict(os.environ, {jev_client.JEV_ENV_VAR: ""}, clear=False),
            patch.object(jev_client, "_read_windows_user_env", return_value=None),
        ):
            with self.assertRaises(CollaborationError) as ctx:
                jev_client.evaluate_jev(
                    state="Some state",
                    questions={"q1": {"type": "noul", "instructions": "Yes or no?"}},
                )
            self.assertEqual(ctx.exception.code, "jev_key_missing")


@unittest.skipUnless(importlib.util.find_spec("fastapi"), "fastapi not installed in active python")
class JevHttpApiTests(unittest.TestCase):
    def test_jev_http_routes_require_csrf_and_never_echo_plaintext_key(self):
        from fastapi.testclient import TestClient

        from web.api.app import app

        secret = "ts_http_test_secret_998877"
        opener = _FakeOpener(
            {
                "model": "jev-latest",
                "answers": {"ok": {"type": "noul", "noul": 0.87}},
                "usage": {"input_tokens": 24, "output_tokens": 0},
            }
        )

        with (
            patch.dict(os.environ, {"PHOENIX_API_KEY": "", jev_client.JEV_ENV_VAR: ""}, clear=False),
            patch.object(jev_client, "_read_windows_user_env", return_value=None),
            patch.object(jev_client, "_broadcast_windows_env_change", return_value=None),
            patch.object(jev_client.urllib.request, "build_opener", return_value=opener),
        ):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            status_r = client.get("/api/collaboration/studio/jev/status")
            self.assertEqual(status_r.status_code, 200)
            self.assertFalse(status_r.json()["jev"]["configured"])

            # Writing key without CSRF must be rejected
            no_csrf = client.post(
                "/api/collaboration/studio/jev/key",
                json={"api_key": secret, "persist_windows_env": False},
            )
            self.assertIn(no_csrf.status_code, {403, 422})

            # Acquire CSRF token via session endpoint
            sess = client.get("/api/collaboration/session")
            self.assertEqual(sess.status_code, 200)
            csrf = sess.json()["csrf_token"]

            # Save key (process-only during test so we never mutate real HKCU registry)
            saved = client.post(
                "/api/collaboration/studio/jev/key",
                json={"api_key": secret, "persist_windows_env": False},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "jev-test-save-1"},
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            saved_body = saved.json()["jev"]
            self.assertTrue(saved_body["configured"])
            self.assertNotIn(secret, saved.text)
            self.assertTrue(saved_body["masked_key"].endswith("8877"))

            # Evaluate via HTTP route
            ev = client.post(
                "/api/collaboration/studio/jev/evaluate",
                json={
                    "model": "jev-latest",
                    "state": "Hypothesis matches spec.",
                    "questions": {"ok": {"type": "noul", "instructions": "Consistent?"}},
                },
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "jev-test-eval-1"},
            )
            self.assertEqual(ev.status_code, 200, ev.text)
            self.assertAlmostEqual(ev.json()["result"]["answers"]["ok"]["noul"], 0.87)
            self.assertNotIn(secret, ev.text)

            # Clear key
            cleared = client.post(
                "/api/collaboration/studio/jev/key",
                json={"clear": True, "persist_windows_env": False},
                headers={"X-Phoenix-CSRF": csrf, "Idempotency-Key": "jev-test-clear-1"},
            )
            self.assertEqual(cleared.status_code, 200, cleared.text)
            self.assertFalse(cleared.json()["jev"]["configured"])

    def test_studio_service_auto_annotates_imported_candidate_with_jev_sentinel(self):
        import tempfile
        from pathlib import Path

        from collaboration.engineering_store import EngineeringStore
        from collaboration.studio_service import StudioService

        repo_root = Path(__file__).resolve().parents[1]
        opener = _FakeOpener(
            {
                "model": "jev-1.14.0",
                "answers": {
                    "numeric_mismatch": {"type": "noul", "noul": 0.06},
                    "unimplemented_rule": {"type": "noul", "noul": 0.14},
                    "repeats_known_failure": {"type": "noul", "noul": 0.08},
                    "falsifiability_quality": {"type": "score", "score": 1.92, "confidence": 0.94},
                },
                "usage": {"input_tokens": 112, "output_tokens": 0},
            }
        )
        with (
            tempfile.TemporaryDirectory(dir=repo_root / ".model_committee_backups") as tmpdir,
            patch.dict(
                os.environ,
                {jev_client.JEV_ENV_VAR: "ts_mock_sentinel_key_1234", "PHOENIX_DISABLE_JEV_SENTINEL": ""},
                clear=False,
            ),
            patch.object(jev_client, "_read_windows_user_env", return_value=None),
            patch.object(jev_client.urllib.request, "build_opener", return_value=opener),
        ):
            svc = StudioService(EngineeringStore(Path(tmpdir)), repo_root)
            quest = svc.create_quest(template_id="math_method")
            imported = svc.import_proposals(
                quest["quest_id"],
                raw_text=json.dumps(
                    {
                        "hypotheses": [
                            {
                                "name": "对数切线上界",
                                "cross_domain_lens": "凸分析",
                                "hypothesis": "对 x >= 0 有 log(1+x) <= x",
                                "mechanism": "直接扫描 [0, 5] 区间验证 log(1+x) <= x",
                                "failure_conditions": "任一点出现 log(1+x) > x",
                                "spec": {"lhs": "log(1+x)", "rhs": "x", "relation": "<=", "variables": {"x": [0.0, 5.0]}},
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            )
            cand = imported["candidates"][0]
            sent = cand["jev_sentinel"]
            self.assertEqual(sent["status"], "ok")
            self.assertEqual(sent["verdict_tag"], "PASS")
            self.assertAlmostEqual(sent["contradiction_risk"], 0.14)
            self.assertAlmostEqual(sent["repeat_failure_risk"], 0.08)
            self.assertAlmostEqual(sent["falsifiability_score"], 1.92)
            self.assertEqual(sent["sentinel_version"], "v2_calibrated")
            self.assertEqual(sent["parts"], {"numeric_mismatch": 0.06, "unimplemented_rule": 0.14})

    def test_sentinel_v2_request_and_deterministic_checks(self):
        from collaboration import jev_sentinel as js

        quest = {"domain": "strategy", "template_id": "osc_inverse_design", "spec_schema_hint": {"entry_scale": "float"}, "hard_constraints": ["保留两段止盈"]}
        item = {"name": "x", "hypothesis": "h", "mechanism": "m", "spec": {"entry_scale": 0.9, "two_stage_tp": False, "magic_field": 1}}
        state, questions = js.build_request(quest, item, [{"kind": "failure", "title": "t", "summary": "s"}])
        self.assertEqual(set(questions), {"numeric_mismatch", "unimplemented_rule", "repeats_known_failure", "falsifiability_quality"})
        self.assertIn("PLATFORM DEFAULTS", state)
        self.assertIn("cooldown_days", state)  # stale quest hint is merged with the current template glossary
        det = js.deterministic_checks(quest, item)
        self.assertEqual(det["unknown_fields"], ["magic_field"])
        self.assertTrue(det["hard_constraint_breaches"])
        low = {"numeric_mismatch": {"noul": 0.1}, "unimplemented_rule": {"noul": 0.1}, "repeats_known_failure": {"noul": 0.1}}
        scored = js.score_answers(low, deterministic=det)
        self.assertEqual(scored["verdict_tag"], "WARN_BOTH")
        self.assertEqual(js.score_answers(low)["verdict_tag"], "PASS")
        legacy_state, legacy_q = js.build_request(quest, item, [], version="v1")
        self.assertIn("spec_contradicts_prose", legacy_q)

    def test_sentinel_v2_dispatches_platform_defaults_by_verifier_id(self):
        from collaboration import jev_sentinel as js

        right_quest = {
            "domain": "strategy",
            "verifier_id": "right_trend_v1",
            "template_id": "right_trend_breakout",
            "spec_schema_hint": {"entry_mode": "str", "breakout_window": "int"},
            "hard_constraints": ["严禁前视偏差"],
        }
        item = {
            "name": "55日突破测试",
            "hypothesis": "海龟突破",
            "mechanism": "breakout_window=55",
            "spec": {"entry_mode": "breakout", "breakout_window": 55},
        }
        state, _ = js.build_request(right_quest, item, [])
        self.assertIn("right_trend_v1", state)
        self.assertNotIn("e2a2b1c", state)
        self.assertNotIn("two_stage_tp", state)

    def test_sentinel_enforces_monthly_wfo_protocol_and_allows_explicit_control(self):
        from collaboration import jev_sentinel as js

        wfo_quest = {
            "domain": "strategy",
            "verifier_id": "walk_forward_v1",
            "template_id": "wfo_monthly_adaptive",
            "hard_constraints": ["严格逐月滚动前向寻优"],
        }
        # Non-control static candidate must be flagged by deterministic protocol check
        bad_static = {
            "name": "统一参数全池回测",
            "hypothesis": "用一套固定参数直接跑六年",
            "mechanism": "pool_mode=static_all, opt_mode=static",
            "spec": {"pool_mode": "static_all", "opt_mode": "static", "idle_etf_511260": False},
        }
        det_bad = js.deterministic_checks(wfo_quest, bad_static)
        self.assertTrue(det_bad["hard_constraint_breaches"])
        self.assertIn("月度滚动前向寻优协议", det_bad["hard_constraint_breaches"][0])
        low = {"numeric_mismatch": {"noul": 0.05}, "unimplemented_rule": {"noul": 0.05}, "repeats_known_failure": {"noul": 0.05}}
        self.assertEqual(js.score_answers(low, deterministic=det_bad)["verdict_tag"], "WARN_REPEAT")

        # Explicit WFO-0 control baseline is permitted
        ctrl = {
            "name": "WFO-0 静态对照基线",
            "hypothesis": "建立静态对照基线衡量月度寻优增量",
            "mechanism": "pool_mode=static_all, opt_mode=static",
            "spec": {"pool_mode": "static_all", "opt_mode": "static", "idle_etf_511260": False},
        }
        self.assertEqual(js.deterministic_checks(wfo_quest, ctrl)["hard_constraint_breaches"], [])

        # Monthly rolling shrunk candidate with cooldown_days passes cleanly (no unknown_fields false positive)
        good_wfo = {
            "name": "WFO-3 逐股贝叶斯收缩",
            "hypothesis": "月末滑动窗重寻优+收缩后用于次月交易",
            "mechanism": "pool_mode=monthly_balanced, opt_mode=per_stock_shrunk, cooldown_days=5",
            "spec": {"pool_mode": "monthly_balanced", "opt_mode": "per_stock_shrunk", "shrinkage": 0.45, "cooldown_days": 5, "idle_etf_511260": True},
        }
        det_good = js.deterministic_checks(wfo_quest, good_wfo)
        self.assertEqual(det_good["unknown_fields"], [])
        self.assertEqual(det_good["hard_constraint_breaches"], [])

        # Empty spec {} on walk_forward_v1 must be intercepted
        empty_wfo = {"name": "空spec提案", "hypothesis": "漏写spec", "mechanism": "m", "spec": {}}
        det_empty = js.deterministic_checks(wfo_quest, empty_wfo)
        self.assertTrue(det_empty["hard_constraint_breaches"])
        self.assertIn("空对象", det_empty["hard_constraint_breaches"][0])

        state, _ = js.build_request(wfo_quest, good_wfo, [])
        self.assertIn("PERMANENT PLATFORM STRATEGY PROTOCOL", state)
        self.assertIn("12/18/24-month", state)
        self.assertIn("3-month", state)
        self.assertIn("10 / 20 / 60 / 90", state)
        self.assertIn("'sharpe' (DEFAULT", state)
        self.assertIn("cooldown_days", state)


if __name__ == "__main__":
    unittest.main()
