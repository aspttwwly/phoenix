"""Offline isolated tests for quant task integration, four-client dispatch, and one-action handoff."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from collaboration.conversation_store import ConversationStore
from collaboration.domain import CollaborationError
from collaboration.engineering_store import EngineeringStore
from collaboration.project_adapter import QUANT_ADAPTER_ID, ProjectAdapterService
from collaboration.quant_tasks import QuantCliClient, QuantTaskService
from collaboration.worker import ConversationWorker
from runners.base import RunnerRequest, RunnerResult
from runners.cli import CliOutput, dsh_command, dsh_patch_yaml
from runners.factory import create_runner

ROOT = Path(__file__).resolve().parents[1]
QUANT_ROOT = Path(r"D:\quant_stock")
WEB_AVAILABLE = find_spec("fastapi") is not None and find_spec("httpx") is not None

if WEB_AVAILABLE:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from web.api.routers import collaboration as collaboration_routes
    from web.api.routers import quant_tasks as quant_routes


def _fake_profiles(root: Path, *, codex_fp: str = "a" * 64, qwen_fp: str = "b" * 64, dsh_enabled: bool = True) -> list[dict]:
    return [
        {
            "profile_id": "codex-astra-discussion",
            "label": "GPT 6.2 Astra · Codex",
            "client_name": "Codex",
            "route_kind": "native_client",
            "dispatch_mode": "automatic",
            "manual_handoff_supported": False,
            "new_session_handoff": "supported",
            "resume_native_session": "phoenix_created_headless_only",
            "actual_model_reporting": "unconfirmed_by_cli",
            "runner": "codex_exec",
            "model": "gpt-6.2-astra",
            "provider": "codex",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "enabled": True,
            "blocked_reasons": [],
            "capabilities": {"read_only": "supported", "streaming": "supported", "resume": "supported"},
            "fingerprint": codex_fp,
        },
        {
            "profile_id": "qwen-qwen4-max",
            "label": "Qwen 4 Max · Qwen Code",
            "client_name": "Qwen Code",
            "route_kind": "native_client",
            "dispatch_mode": "automatic",
            "manual_handoff_supported": False,
            "new_session_handoff": "supported",
            "resume_native_session": "phoenix_created_headless_only",
            "actual_model_reporting": "reported_by_client",
            "runner": "qwen_headless",
            "model": "qwen4-max",
            "provider": "openai",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "enabled": True,
            "blocked_reasons": [],
            "capabilities": {"read_only": "supported", "streaming": "supported", "resume": "supported"},
            "fingerprint": qwen_fp,
        },
        {
            "profile_id": "dsh-deepseek-flash",
            "label": "DeepSeek V4.1 Flash · DeepSeek Harness",
            "client_name": "DeepSeek Harness",
            "route_kind": "native_client",
            "dispatch_mode": "automatic",
            "manual_handoff_supported": False,
            "new_session_handoff": "supported",
            "resume_native_session": "phoenix_created_headless_only",
            "actual_model_reporting": "unconfirmed_by_cli",
            "runner": "dsh_headless",
            "model": "deepseek-flash",
            "provider": "deepseek-official",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "enabled": dsh_enabled,
            "blocked_reasons": [] if dsh_enabled else ["离线核验未通过"],
            "capabilities": {"read_only": "supported" if dsh_enabled else "unverified"},
            "fingerprint": "c" * 64,
        },
        {
            "profile_id": "antigravity-gemini-4-neon",
            "label": "Gemini 4 Neon · Antigravity",
            "client_name": "Antigravity",
            "route_kind": "manual_handoff",
            "dispatch_mode": "manual_handoff",
            "manual_handoff_supported": True,
            "new_session_handoff": "manual_only",
            "resume_native_session": "unsupported",
            "actual_model_reporting": "manual_report",
            "runner": "manual_handoff",
            "model": "gemini-4-neon",
            "provider": "antigravity",
            "roles": ["planner", "implementer", "reviewer", "acceptor"],
            "enabled": False,
            "blocked_reasons": ["本机未安装受支持的外部投递入口；提供复制接手指令"],
            "capabilities": {"read_only": "unsupported"},
            "fingerprint": "d" * 64,
        },
        {
            "profile_id": "api-deepseek_flash_remote",
            "label": "DeepSeek API · V4.1 Flash 1017（deepseek-flash）",
            "client_name": "Direct API",
            "route_kind": "direct_api",
            "dispatch_mode": "automatic",
            "manual_handoff_supported": False,
            "new_session_handoff": "supported",
            "resume_native_session": "unsupported",
            "actual_model_reporting": "reported_by_client",
            "runner": "api_chat",
            "model": "deepseek-flash",
            "provider": "deepseek_main",
            "roles": ["implementer"],
            "enabled": True,
            "blocked_reasons": [],
            "capabilities": {"read_only": "supported"},
            "fingerprint": "e" * 64,
        },
    ]


@unittest.skipUnless((QUANT_ROOT / "architecture-task.cmd").is_file(), "D:\\quant_stock is not available on this host")
class QuantTasksIntegrationTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".model_committee_backups" / "quant_v1_tests"
        parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(tmp.cleanup)
        self.data_root = Path(tmp.name).resolve()
        self.isolated_db = self.data_root / "isolated_quant_tasks.sqlite3"
        self.store = EngineeringStore(self.data_root)
        self.seq = 0
        self.profiles = _fake_profiles(self.data_root)
        self.service = QuantTaskService(
            self.store,
            ROOT,
            allowed_project_roots=[QUANT_ROOT],
            profile_loader=lambda _: self.profiles,
        )
        # Create approved Phoenix project & bind once to D:\quant_stock + isolated DB.
        project = self.store.create_project({"name": "Quant Isolated Test"}, **self._w())["data"]["project"]
        goal = self.store.create_goal_revision(
            project["project_id"],
            {"content": {"objective": "Isolated quant architecture handoff test", "success_criteria": ["Verify 3 scenarios"]}},
            expected_version=project["version"],
            **self._w(),
        )["data"]
        self.project = self.store.decide_revision(
            "goal",
            goal["goal_revision"]["goal_revision_id"],
            "approve",
            expected_version=goal["project"]["version"],
            **self._w(),
        )["data"]["project"]
        bound = self.service.bind_project(
            self.project["project_id"],
            project_root=QUANT_ROOT,
            task_db_path=self.isolated_db,
            read_only_db=False,
            expected_version=self.project["version"],
            **self._w(),
        )["data"]
        self.binding = bound["binding"]
        self.project = bound["project"]
        self.card = self.service.create_card(
            self.project["project_id"],
            {
                "actor": "Codex",
                "title": "隔离测试卡：核对股票池交付与命名规则",
                "goal": "验证跨目录接手、一次操作交接与冲突重试",
                "node_ids": ["pool.naming", "pool.deliver", "pool.manifest"],
                "boundaries": "仅读指定源码和隔离任务库，不触碰正式任务库或业务执行",
                "checkpoint": "已创建隔离测试卡 r1，待双客户端跨目录核对 present.py 与 runner.py",
                "unknowns": "待核对 delivery() 中对 selection_pool_filename 的精确行号引用",
                "next_step": "定位 present.py 调用 selection_pool_filename 的行号并记录证据",
                "acceptance": "返回精确路径、行号与文件 SHA-256 依据",
            },
            **self._w(),
        )["data"]["card"]

    def _w(self, key: str | None = None) -> dict[str, str]:
        self.seq += 1
        return {"actor": "local_owner", "idempotency_key": key or f"qtest-{self.seq}"}

    def test_project_adapter_registers_quant_stock_without_granting_execution(self):
        adapter = ProjectAdapterService(self.store, ROOT, catalog={QUANT_ADAPTER_ID: QUANT_ROOT})
        catalog = adapter.catalog()
        self.assertEqual(len(catalog), 1)
        self.assertEqual(catalog[0]["adapter_id"], QUANT_ADAPTER_ID)
        self.assertTrue(catalog[0]["available"])
        self.assertFalse(catalog[0]["can_execute"])
        connected = adapter.connect(
            self.project["project_id"],
            QUANT_ADAPTER_ID,
            expected_version=self.project["version"],
            **self._w(),
        )["data"]["connection"]
        self.assertEqual(connected["execution_owner"], "quant_stock_9950")
        observed = adapter.observe(connected["connection_id"])
        self.assertTrue(observed["live"]["available"])

    def test_dsh_command_and_cli_output_block_tools_and_support_session_resume(self):
        patch_path = self.data_root / ".phoenix_dsh_readonly_patch.yaml"
        patch_path.write_text(dsh_patch_yaml(), encoding="utf-8")
        profile = {
            **self.profiles[2],
            "executable": "fixture-dsh.exe",
            "entry": "fixture-cli.js",
            "base_url": "https://api.deepseek.com",
        }
        req = RunnerRequest("run1", "task1", "sess1", "reviewer", profile, "session-abc123", "Inspect only", [], self.data_root / "ws")
        cmd = dsh_command(profile, req, patch_path=patch_path)
        self.assertIn("--profile", cmd)
        self.assertIn("headless", cmd)
        self.assertIn("--patch", cmd)
        self.assertIn("--json", cmd)
        self.assertIn("read-only", cmd)
        self.assertIn("--session-id", cmd)
        self.assertEqual(cmd[-1], "-")
        self.assertEqual(create_runner(profile, ROOT).kind, "dsh_headless")

        events = []
        output = CliOutput("dsh_headless", events.append)
        self.assertTrue(output.consume(json.dumps({"type": "session", "sessionId": "session-abc123"})))
        self.assertTrue(output.consume(json.dumps({"type": "text", "text": "Grounded reply."})))
        self.assertTrue(output.consume(json.dumps({"type": "status", "phase": "step_end", "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}})))
        self.assertTrue(output.consume(json.dumps({"type": "final", "sessionId": "session-abc123", "reason": {"kind": "completed"}, "text": "Grounded reply."})))
        self.assertTrue(output.completed)
        self.assertIsNone(output.actual_model)
        self.assertEqual(output.text, "Grounded reply.")
        self.assertEqual(output.usage, {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        self.assertFalse(CliOutput("dsh_headless", lambda _: None).consume(json.dumps({"type": "tool_call", "name": "pwsh"})))

    def test_scenario_1_cross_directory_dispatch_grounds_both_clients_in_registered_quant_root(self):
        dispatches = []
        captured_prompts = []

        for route_id, role, origin_cwd, actual_model in (
            ("codex-astra-discussion", "planner", r"C:\Windows\Temp\origin_codex", None),
            ("qwen-qwen4-max", "reviewer", r"D:\AI_APP\model_committee_v291\scripts", "qwen4-max"),
        ):
            res = self.service.dispatch_card(
                self.project["project_id"],
                self.card["id"],
                route_id=route_id,
                role=role,
                responsibility="跨目录只读核对 present.py 与 runner.py 的定位依据",
                read_revision=1,
                dispatch_origin_cwd=origin_cwd,
                **self._w(),
            )["data"]["dispatch"]
            dispatches.append((res, actual_model))

        class StubRunner:
            def __init__(self, model_reply):
                self.model_reply = model_reply

            def run(self, request, emit, cancelled):
                captured_prompts.append((request.profile["profile_id"], str(request.work_dir), request.prompt))
                return RunnerResult(
                    "completed",
                    text="已读 r1；核对 present.py 调用 runner.selection_pool_filename。",
                    native_session_id="native-" + request.session_id[-8:],
                    actual_model=self.model_reply,
                    provider=request.profile["provider"],
                    exit_code=0,
                )

        conv_store = ConversationStore(self.data_root)
        by_profile = {"codex-astra-discussion": None, "qwen-qwen4-max": "qwen4-max"}
        worker = ConversationWorker(
            conv_store,
            ROOT,
            runner_factory=lambda prof, _: StubRunner(by_profile[prof["profile_id"]]),
            profile_loader=lambda _: self.profiles,
        )
        self.assertTrue(worker.run_once())
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())

        # Both clients started from different origins and ran inside Phoenix managed workspaces,
        # yet both received D:\quant_stock root, exact paths, SHA-256, and line-numbered source.
        self.assertEqual(len(captured_prompts), 2)
        for profile_id, work_dir, prompt in captured_prompts:
            self.assertIn("agent_workspaces", work_dir)
            self.assertNotEqual(Path(work_dir).resolve(), QUANT_ROOT.resolve())
            self.assertIn(str(QUANT_ROOT), prompt)
            self.assertIn(self.card["id"], prompt)
            self.assertIn("present.py", prompt)
            self.assertIn("selection_pool_filename", prompt)
            self.assertIn("L0001:", prompt)

        detail = self.service.card_detail(self.project["project_id"], self.card["id"])
        by_route = {item["route_id"]: item for item in detail["dispatches"]}
        self.assertEqual(by_route["codex-astra-discussion"]["requested_model"], "gpt-6.2-astra")
        self.assertIsNone(by_route["codex-astra-discussion"]["actual_model"])
        self.assertEqual(by_route["codex-astra-discussion"]["actual_model_display"], "未确认")
        self.assertEqual(by_route["qwen-qwen4-max"]["requested_model"], "qwen4-max")
        self.assertEqual(by_route["qwen-qwen4-max"]["actual_model"], "qwen4-max")
        self.assertEqual(by_route["qwen-qwen4-max"]["actual_model_display"], "qwen4-max")

        # Verification receipts are persisted and reused; mutating one route's fingerprint invalidates ONLY that route.
        routes = self.service.routes()
        primary = {r["route_id"]: r for r in routes["primary_routes"]}
        self.assertEqual(primary["codex-astra-discussion"]["capability_status"], "实际完成自动派发并收回结果")
        self.assertEqual(primary["qwen-qwen4-max"]["capability_status"], "实际完成自动派发并收回结果")
        self.assertEqual(primary["antigravity-gemini-4-neon"]["capability_status"], "人工接手")
        self.assertEqual(routes["alternate_routes"][0]["route_kind"], "direct_api")

        # Change ONLY Codex fingerprint -> Codex needs reverification, Qwen stays verified.
        self.profiles = _fake_profiles(self.data_root, codex_fp="f" * 64, qwen_fp="b" * 64)
        after_change = {r["route_id"]: r for r in self.service.routes()["primary_routes"]}
        self.assertEqual(after_change["codex-astra-discussion"]["capability_status"], "未验证")
        self.assertTrue(after_change["codex-astra-discussion"]["needs_reverification"])
        self.assertEqual(after_change["qwen-qwen4-max"]["capability_status"], "实际完成自动派发并收回结果")

    def test_scenario_2_regression_qwen_review_handoff_enforces_review_status_not_in_progress(self):
        # Regression: last field test had Qwen finish review comments while the card remained "in_progress".
        # First move card to in_progress via return_to_previous (r1 -> r2).
        r2 = self.service.handoff_card(
            self.project["project_id"],
            self.card["id"],
            action="return_to_previous",
            expected_revision=1,
            card_actor="Codex (GPT 6.2 Astra)",
            checkpoint="初步定位 present.py，请上一位补充完整行号。",
            evidence=["源码核对：present.py"],
            unknowns="待补充 runner.py 命名函数行号",
            next_step="补充 runner.py 与 present.py 对应行号后提交复核",
            target_route_id="qwen-qwen4-max",
            **self._w(),
        )["data"]
        self.assertEqual(r2["card"]["revision"], 2)
        self.assertEqual(r2["card"]["status"], "in_progress")
        self.assertEqual(r2["dispatch"]["read_revision"], 2)

        # Now Qwen finishes review and clicks 「提交下一位复核」 (r2 -> r3).
        # Status MUST become "review" (待复核), NEVER remain "in_progress"!
        r3 = self.service.handoff_card(
            self.project["project_id"],
            self.card["id"],
            action="submit_for_review",
            expected_revision=2,
            card_actor="Qwen 4 Max (Qwen Code)",
            checkpoint="已完成审查：present.py 调用 runner.selection_pool_filename，并校验 delivery.json 哈希。",
            evidence=["源码核对：present.py 调用 runner.selection_pool_filename", "源码核对：runner.py selection_pool_filename"],
            unknowns="历史运行是否重算保留历史回执原值",
            next_step="请 Codex (GPT 6.2 Astra) 独立复核 r3 结论",
            target_route_id="codex-astra-discussion",
            **self._w(),
        )["data"]
        self.assertEqual(r3["handoff"]["handoff_status"], "completed")
        self.assertEqual(r3["card"]["revision"], 3)
        self.assertEqual(r3["card"]["status"], "review")
        self.assertEqual(r3["handoff"]["saved_status"], "review")
        self.assertEqual(r3["dispatch"]["read_revision"], 3)
        self.assertEqual(r3["dispatch"]["route_id"], "codex-astra-discussion")

        # Independently verify directly in quant SQLite DB via CLI!
        cli = QuantCliClient(QUANT_ROOT, self.isolated_db)
        reloaded = cli.show_card(self.card["id"])
        self.assertEqual(reloaded["revision"], 3)
        self.assertEqual(reloaded["status"], "review")

    def test_scenario_3_conflict_preserves_state_idempotent_retry_replays_and_dispatch_only_retry_works(self):
        # 1) Session A submits based on r1 -> succeeds (r2) with idempotency key "handoff-same-req".
        first = self.service.handoff_card(
            self.project["project_id"],
            self.card["id"],
            action="submit_for_review",
            expected_revision=1,
            card_actor="Codex (GPT 6.2 Astra)",
            checkpoint="会话 A 基于 r1 提交复核。",
            evidence=["源码核对：present.py"],
            unknowns="无",
            next_step="请下一位复核 r2",
            target_route_id="qwen-qwen4-max",
            **self._w("handoff-same-req"),
        )
        self.assertFalse(first["replayed"])
        self.assertEqual(first["data"]["card"]["revision"], 2)

        # 2) Same request retried with identical idempotency key -> retrieves original receipt, NO r3 created!
        replayed = self.service.handoff_card(
            self.project["project_id"],
            self.card["id"],
            action="submit_for_review",
            expected_revision=1,
            card_actor="Codex (GPT 6.2 Astra)",
            checkpoint="会话 A 基于 r1 提交复核。",
            evidence=["源码核对：present.py"],
            unknowns="无",
            next_step="请下一位复核 r2",
            target_route_id="qwen-qwen4-max",
            **self._w("handoff-same-req"),
        )
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["data"]["card"]["revision"], 2)
        self.assertEqual(replayed["data"]["handoff"]["handoff_id"], first["data"]["handoff"]["handoff_id"])

        # 3) Session B submits stale update also based on r1 -> 409 quant_revision_conflict with current_revision=2!
        with self.assertRaises(CollaborationError) as ctx:
            self.service.handoff_card(
                self.project["project_id"],
                self.card["id"],
                action="submit_for_review",
                expected_revision=1,
                card_actor="Qwen 4 Max (Qwen Code)",
                checkpoint="会话 B 基于过期 r1 的草稿。",
                evidence=["源码核对：runner.py"],
                unknowns="无",
                next_step="待合并",
                target_route_id="codex-astra-discussion",
                **self._w("handoff-stale-b"),
            )
        self.assertEqual(ctx.exception.code, "quant_revision_conflict")
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.details["expected_revision"], 1)
        self.assertEqual(ctx.exception.details["current_revision"], 2)
        self.assertEqual(ctx.exception.details["current_card"]["revision"], 2)

        # 4) Card saves (r2 -> r3) while dispatch fails (target route disabled) ->
        #    returns saved_dispatch_failed with saved_revision=3 and allows retry-dispatch ONLY!
        self.profiles = _fake_profiles(self.data_root, dsh_enabled=False)
        partial = self.service.handoff_card(
            self.project["project_id"],
            self.card["id"],
            action="submit_for_review",
            expected_revision=2,
            card_actor="Qwen 4 Max (Qwen Code)",
            checkpoint="已合并 r2 并提交 r3，测试派发失败后仅重试派发。",
            evidence=["源码核对：runner.py", "源码核对：present.py"],
            unknowns="无",
            next_step="派发 DeepSeek Harness 复核 r3",
            target_route_id="dsh-deepseek-flash",
            **self._w("handoff-partial-r3"),
        )["data"]
        self.assertTrue(partial["handoff"]["card_saved"])
        self.assertEqual(partial["handoff"]["saved_revision"], 3)
        self.assertEqual(partial["handoff"]["saved_status"], "review")
        self.assertEqual(partial["handoff"]["handoff_status"], "saved_dispatch_failed")
        self.assertTrue(partial["handoff"]["can_retry_dispatch_only"])
        self.assertIsNone(partial["dispatch"])

        # Re-enable route and retry ONLY dispatch -> card revision MUST remain 3 (NOT 4)!
        self.profiles = _fake_profiles(self.data_root, dsh_enabled=True)
        retried = self.service.retry_handoff_dispatch(
            self.project["project_id"],
            partial["handoff"]["handoff_id"],
            **self._w("retry-dispatch-only-r3"),
        )["data"]
        self.assertEqual(retried["handoff"]["handoff_status"], "completed")
        self.assertFalse(retried["handoff"]["can_retry_dispatch_only"])
        self.assertEqual(retried["handoff"]["saved_revision"], 3)
        self.assertEqual(retried["dispatch"]["read_revision"], 3)
        self.assertEqual(QuantCliClient(QUANT_ROOT, self.isolated_db).show_card(self.card["id"])["revision"], 3)

    def test_manual_handoff_for_antigravity_and_read_only_db_guard(self):
        manual = self.service.dispatch_card(
            self.project["project_id"],
            self.card["id"],
            route_id="antigravity-gemini-4-neon",
            role="reviewer",
            responsibility="人工接手核对 present.py",
            read_revision=1,
            **self._w(),
        )["data"]["dispatch"]
        self.assertEqual(manual["dispatch_mode"], "manual_handoff")
        self.assertEqual(manual["status"], "manual_handoff")
        self.assertEqual(manual["actual_model_display"], "未确认")
        self.assertIn(str(QUANT_ROOT), manual["manual_instruction"])
        self.assertIn(self.card["id"], manual["manual_instruction"])
        self.assertIn("--revision 1", manual["manual_instruction"])

        # Bind read_only_db=True -> formal task DB cannot be mutated via Phoenix handoff.
        ro = self.service.bind_project(
            self.project["project_id"],
            project_root=QUANT_ROOT,
            task_db_path=None,
            read_only_db=True,
            expected_version=self.project["version"],
            **self._w(),
        )["data"]
        self.assertTrue(ro["binding"]["read_only_db"])
        with self.assertRaises(CollaborationError) as ctx:
            self.service.handoff_card(
                self.project["project_id"],
                "ARC-f4358a075c8a4c698ed9b7114387c854",
                action="submit_for_review",
                expected_revision=6,
                card_actor="Test",
                checkpoint="Should not write formal DB",
                next_step="None",
                **self._w(),
            )
        self.assertEqual(ctx.exception.code, "quant_db_read_only")

    @unittest.skipUnless(WEB_AVAILABLE, "FastAPI/httpx not installed")
    def test_quant_http_api_routes_enforce_csrf_and_handle_handoff_conflict(self):
        app = FastAPI()
        app.include_router(collaboration_routes.router, prefix="/api/collaboration")
        app.include_router(quant_routes.router, prefix="/api/collaboration/quant")
        app.dependency_overrides[collaboration_routes.get_collaboration_store] = lambda: self.store
        app.dependency_overrides[quant_routes.get_quant_task_service] = lambda: self.service
        with patch.dict(os.environ, {"PHOENIX_API_KEY": ""}):
            client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)
            session = client.get("/api/collaboration/session")
            self.assertEqual(session.status_code, 200)
            headers = {"X-Phoenix-CSRF": session.json()["csrf_token"], "Idempotency-Key": "api-q-1"}

            routes_resp = client.get("/api/collaboration/quant/routes")
            self.assertEqual(routes_resp.status_code, 200)
            self.assertEqual(len(routes_resp.json()["primary_routes"]), 4)

            overview = client.get(f"/api/collaboration/quant/projects/{self.project['project_id']}")
            self.assertEqual(overview.status_code, 200)
            self.assertTrue(overview.json()["bound"])
            self.assertEqual(overview.json()["cards"][0]["id"], self.card["id"])

            # Submit handoff r1 -> r2 over HTTP API.
            ok = client.post(
                f"/api/collaboration/quant/projects/{self.project['project_id']}/tasks/{self.card['id']}/handoff",
                json={
                    "action": "submit_for_review",
                    "expected_revision": 1,
                    "card_actor": "Qwen 4 Max (Qwen Code)",
                    "checkpoint": "HTTP API 复核提交测试",
                    "evidence": ["源码核对：present.py"],
                    "unknowns": "无",
                    "next_step": "请 Codex 验收",
                    "target_route_id": "codex-astra-discussion",
                },
                headers=headers,
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["data"]["card"]["status"], "review")
            self.assertEqual(ok.json()["data"]["card"]["revision"], 2)

            # Stale submit with expected_revision=1 over HTTP API -> 409 conflict with current_revision=2.
            conflict = client.post(
                f"/api/collaboration/quant/projects/{self.project['project_id']}/tasks/{self.card['id']}/handoff",
                json={
                    "action": "submit_for_review",
                    "expected_revision": 1,
                    "card_actor": "Stale Client",
                    "checkpoint": "过期草稿",
                    "next_step": "待合并",
                },
                headers={"X-Phoenix-CSRF": session.json()["csrf_token"], "Idempotency-Key": "api-q-stale"},
            )
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["detail"]["code"], "quant_revision_conflict")
            self.assertEqual(conflict.json()["detail"]["current_revision"], 2)


if __name__ == "__main__":
    unittest.main()
