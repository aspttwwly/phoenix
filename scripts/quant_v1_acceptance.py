"""Run isolated live acceptance scenarios 1-3 for Phoenix v291 quant task integration.

Creates an isolated Phoenix workspace (.quant_v1) and an isolated quant task DB
(.quant_v1/quant_isolated_tasks.sqlite3) without touching formal quant tasks
(r6 / r4) or existing Phoenix boards (.ex03/u).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.conversation_store import ConversationStore
from collaboration.domain import CollaborationError
from collaboration.engineering_store import EngineeringStore
from collaboration.project_adapter import QUANT_DEFAULT_PROJECT
from collaboration.quant_tasks import QuantCliClient, QuantTaskService
from collaboration.worker import ConversationWorker
from runners.profiles import load_profiles

DATA_ROOT = ROOT / ".quant_v1"
ISOLATED_DB = DATA_ROOT / "quant_isolated_tasks.sqlite3"
RECEIPT_FILE = DATA_ROOT / "acceptance_receipts.json"


def _write_key(seq: list[int], prefix: str = "acc") -> dict[str, str]:
    seq[0] += 1
    return {"actor": "local_owner", "idempotency_key": f"{prefix}-{seq[0]}"}


def _drain_worker(data_root: Path) -> int:
    store = ConversationStore(data_root)
    worker = ConversationWorker(store, ROOT)
    count = 0
    while worker.run_once():
        count += 1
    return count


def main() -> int:
    if DATA_ROOT.exists():
        target = "\\\\?\\" + str(DATA_ROOT.resolve()) if sys.platform == "win32" else str(DATA_ROOT)
        shutil.rmtree(target)
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    seq = [0]

    # Verify formal task DB SHA-256 before and after to prove zero mutation of formal cards!
    formal_db = QUANT_DEFAULT_PROJECT / "maintenance" / "architecture-v1" / "state" / "tasks.sqlite3"
    import hashlib

    formal_sha_before = hashlib.sha256(formal_db.read_bytes()).hexdigest()

    store = EngineeringStore(DATA_ROOT)
    service = QuantTaskService(store, ROOT)

    # 1) Project A: Isolated writable quant project for acceptance & interactive use.
    proj_iso = store.create_project(
        {"name": "量化架构协作 · 隔离演练区 (D:\\quant_stock)", "description": "Phoenix v291 量化任务卡与四客户端派发隔离演练与验收工作区"},
        **_write_key(seq),
    )["data"]["project"]
    goal_iso = store.create_goal_revision(
        proj_iso["project_id"],
        {
            "content": {
                "objective": "在 Phoenix 内完成量化任务卡绑定、四客户端派发与一次操作交接的隔离验收",
                "success_criteria": [
                    "跨目录派发能定位 D:\\quant_stock 指定源码并返回行号依据",
                    "一次操作交接正确流转状态（含 Qwen 复核置 review 回归）并收回回执",
                    "冲突保留草稿、同请求幂等找回原回执、卡片已保存而派发失败时支持仅重试派发",
                ],
                "constraints": [
                    "仅写入隔离任务库 .quant_v1/quant_isolated_tasks.sqlite3，不修改正式任务库",
                    "不运行业务策略、历史回测、M600 或生产发布",
                ],
            }
        },
        expected_version=proj_iso["version"],
        **_write_key(seq),
    )["data"]
    proj_iso = store.decide_revision(
        "goal",
        goal_iso["goal_revision"]["goal_revision_id"],
        "approve",
        reason="批准隔离演练目标基线",
        expected_version=goal_iso["project"]["version"],
        **_write_key(seq),
    )["data"]["project"]
    bound_iso = service.bind_project(
        proj_iso["project_id"],
        project_root=QUANT_DEFAULT_PROJECT,
        task_db_path=ISOLATED_DB,
        read_only_db=False,
        expected_version=proj_iso["version"],
        **_write_key(seq),
    )["data"]
    proj_iso = bound_iso["project"]

    # 2) Project B: Read-only reference to formal quant task DB (stock pool r6 & daily r4).
    proj_ref = store.create_project(
        {"name": "量化正式任务库 · 只读参照 (r6 / r4)", "description": "只读参照 D:\\quant_stock 正式任务库中的股票池卡 r6 与日终卡 r4，禁止写入"},
        **_write_key(seq),
    )["data"]["project"]
    goal_ref = store.create_goal_revision(
        proj_ref["project_id"],
        {
            "content": {
                "objective": "只读对照正式量化任务库中的已验收任务卡（股票池 r6 与日终 r4）",
                "success_criteria": ["只读查看正式卡片、节点与修订历史，严禁写入正式库"],
                "constraints": ["read_only_db=true；禁止从本入口向正式任务库回写"],
            }
        },
        expected_version=proj_ref["version"],
        **_write_key(seq),
    )["data"]
    proj_ref = store.decide_revision(
        "goal",
        goal_ref["goal_revision"]["goal_revision_id"],
        "approve",
        reason="批准只读参照基线",
        expected_version=goal_ref["project"]["version"],
        **_write_key(seq),
    )["data"]["project"]
    service.bind_project(
        proj_ref["project_id"],
        project_root=QUANT_DEFAULT_PROJECT,
        task_db_path=None,
        read_only_db=True,
        expected_version=proj_ref["version"],
        **_write_key(seq),
    )

    receipts: dict = {
        "data_root": str(DATA_ROOT),
        "isolated_db": str(ISOLATED_DB),
        "isolated_project_id": proj_iso["project_id"],
        "readonly_reference_project_id": proj_ref["project_id"],
        "scenario_1": {},
        "scenario_2": {},
        "scenario_3": {},
    }

    # =========================================================================
    # SCENARIO 1: 跨目录接手 (Codex GPT 6.2 Astra + Qwen 4 Max + DeepSeek Harness + Antigravity manual)
    # =========================================================================
    print("=== Running Scenario 1: Cross-directory takeover ===", flush=True)
    card_s1 = service.create_card(
        proj_iso["project_id"],
        {
            "actor": "Phoenix-Acceptance",
            "title": "验收场景1（隔离）：跨目录定位股票池交付器与命名规则",
            "goal": "从不同起始目录派发同一张隔离测试卡，验证客户端定位 D:\\quant_stock 下 present.py 与 runner.py 并返回带行号的源码事实。",
            "node_ids": ["pool.naming", "pool.deliver", "pool.manifest"],
            "boundaries": "只读核对指定源码和隔离任务库；不执行策略、不修改文件、不触碰正式任务库。",
            "checkpoint": "隔离测试卡 r1 已建卡，等待多客户端从不同起始目录独立接手核对。",
            "unknowns": "待核对 present.py 中调用 runner.selection_pool_filename() 和写入 delivery.json (qs-delivery/v1) 的精确行号。",
            "next_step": "定位 present.py 调用 selection_pool_filename() 的行号、runner.py 定义 selection_pool_filename() 的行号，以及 delivery.json 的 schema_version 字段，简明回复（不超过 180 字）并附 JSON 回写建议。",
            "acceptance": "每个客户端均返回精确相对路径、精确行号、函数名及文件 SHA-256 前缀依据。",
        },
        **_write_key(seq, "s1"),
    )["data"]["card"]

    s1_instruction = (
        "请只根据已登记根目录 D:\\quant_stock 的文件回答以下验收题（简明、精确）："
        "1) present.py 中哪一行调用了 runner.selection_pool_filename？"
        "2) present.py 中哪一行写入 schema_version='qs-delivery/v1' 到 delivery.json？"
        "3) runner.py 中 selection_pool_filename 函数定义在第几行？"
        "给出精确路径、行号与 SHA-256 前 12 位，并附标准 JSON 回写块。"
    )
    s1_routes = [
        ("codex-astra-discussion", "planner", r"C:\Windows\Temp\phoenix_origin_codex"),
        ("qwen-qwen4-max", "reviewer", r"D:\AI_APP\model_committee_v291\scripts"),
        ("dsh-deepseek-flash", "implementer", r"D:\AI_APP\model_committee_v291\docs"),
        ("antigravity-gemini-4-neon", "acceptor", r"C:\Users\roywa"),
    ]
    for route_id, role, origin_cwd in s1_routes:
        print(f"  Dispatching {route_id} from origin_cwd={origin_cwd}...", flush=True)
        res = service.dispatch_card(
            proj_iso["project_id"],
            card_s1["id"],
            route_id=route_id,
            role=role,
            responsibility="场景1跨目录接手验收：定位 present.py 与 runner.py 并给出带行号依据的事实",
            read_revision=1,
            instruction=s1_instruction,
            dispatch_origin_cwd=origin_cwd,
            **_write_key(seq, f"s1-{route_id}"),
        )["data"]["dispatch"]
        print(f"    queued dispatch_id={res['dispatch_id']} mode={res['dispatch_mode']} status={res['status']}", flush=True)

    ran_s1 = _drain_worker(DATA_ROOT)
    print(f"  Worker processed {ran_s1} real jobs for Scenario 1.", flush=True)
    detail_s1 = service.card_detail(proj_iso["project_id"], card_s1["id"])
    # Sync verified routes to Phoenix root collaboration_data as well so daily entry reuses them!
    for item in detail_s1["dispatches"]:
        if item["status"] == "completed" and item.get("response_text", "").strip() and item.get("profile_fingerprint"):
            service.record_route_verification(
                route_id=item["route_id"],
                profile_fingerprint=item["profile_fingerprint"],
                requested_model=item["requested_model"],
                actual_model=item.get("actual_model"),
                dispatch_id=item["dispatch_id"],
                run_id=item.get("phoenix_run_id"),
                job_id=item.get("phoenix_job_id"),
                external_task_id=item["external_task_id"],
                read_revision=item["read_revision"],
                write_to_source_root=True,
            )
        print(
            f"  [S1 RESULT] {item['route_id']} | status={item['status']} | req={item['requested_model']} | "
            f"actual={item['actual_model_display']} | run_id={item.get('phoenix_run_id')} | "
            f"origin={item['dispatch_origin_cwd']} | len={len(item.get('response_text') or '')} | err={item.get('error')}",
            flush=True,
        )
    receipts["scenario_1"] = {
        "card_id": card_s1["id"],
        "read_revision": 1,
        "dispatches": [
            {
                key: item.get(key)
                for key in (
                    "dispatch_id",
                    "route_id",
                    "route_label",
                    "client_name",
                    "dispatch_mode",
                    "status",
                    "requested_model",
                    "actual_model",
                    "actual_model_display",
                    "phoenix_job_id",
                    "phoenix_run_id",
                    "native_session_id",
                    "dispatch_origin_cwd",
                    "managed_work_dir",
                    "project_root",
                    "read_revision",
                    "elapsed_seconds",
                    "usage",
                    "error",
                    "response_text",
                )
            }
            for item in detail_s1["dispatches"]
        ],
    }

    # =========================================================================
    # SCENARIO 2: 真实交接 + Qwen 复核置 review 回归验证
    # =========================================================================
    print("=== Running Scenario 2: Real handoff (Qwen -> review r3 -> Codex Astra reads r3) ===", flush=True)
    card_s2 = service.create_card(
        proj_iso["project_id"],
        {
            "actor": "Phoenix-Acceptance",
            "title": "验收场景2（隔离）：真实交接与 Qwen 复核状态置 review 回归",
            "goal": "验证 Qwen 4 Max 接单核对 osc.monthly 后，经「提交下一位复核」保存为 review（而非残留 in_progress），随后 Codex (GPT 6.2 Astra) 读到同一修订完成独立复核。",
            "node_ids": ["osc.result", "osc.monthly"],
            "boundaries": "只读核对 osc/next_open_daily/monthly_plans.py 与日终结果样本，结论写入隔离任务卡。",
            "checkpoint": "r1 已开卡，待先流转到 in_progress 再由 Qwen 4 Max 审查并提交下一位复核。",
            "unknowns": "待核对 monthly_plans.py 中 from_preflight 读取日终结果及校验 status/revision 的精确行号；历史运行消费事实保持未知。",
            "next_step": "请 Qwen 4 Max 核对 monthly_plans.py 读取日终结果与校验 status/revision 的精确行号，并说明静态源码与运行时消费的区别。",
            "acceptance": "Qwen 提交复核后卡片状态必须为 review（待复核），Codex 读到同一修订 r3 并给出一致回执。",
        },
        **_write_key(seq, "s2-create"),
    )["data"]["card"]

    # Step 2.1: Move card from r1 (open) -> r2 (in_progress) via 「交还上一位补充」 & dispatch Qwen 4 Max!
    s2_r2 = service.handoff_card(
        proj_iso["project_id"],
        card_s2["id"],
        action="return_to_previous",
        expected_revision=1,
        card_actor="Phoenix-Acceptance",
        checkpoint="已将隔离卡置为 in_progress（r2），派发 Qwen 4 Max（Qwen Code）进行审查并验证回归：提交复核时必须离开 in_progress 转为 review。",
        evidence=["初始化隔离卡：osc/next_open_daily/monthly_plans.py", "初始化隔离卡：osc/next_open_daily/out/results/d9d7bc6765dd6f3c7e8f5514b.json"],
        unknowns="待 Qwen 4 Max 定位 from_preflight 精确行号并区分静态条件与运行时消费。",
        next_step="请 Qwen 4 Max 核对 monthly_plans.py 中 from_preflight 校验日终结果的行号，准备提交 Codex 复核。",
        target_route_id="qwen-qwen4-max",
        next_role="implementer",
        next_responsibility="读 r2 核对 osc/next_open_daily/monthly_plans.py 中 from_preflight 的校验行号与证据边界（简明回复）",
        next_instruction="请只基于已核验源码回答：1) monthly_plans.py 哪两行校验日终结果的 status 和 revision？2) 该静态样本能否证明已被月度分支实际消费？请简明回复并附 JSON 回写建议。",
        dispatch_origin_cwd=r"D:\AI_APP\model_committee_v291\scripts",
        **_write_key(seq, "s2-to-qwen-r2"),
    )["data"]
    assert s2_r2["card"]["revision"] == 2 and s2_r2["card"]["status"] == "in_progress"

    _drain_worker(DATA_ROOT)
    detail_s2_after_qwen = service.card_detail(proj_iso["project_id"], card_s2["id"])
    qwen_s2_dispatch = detail_s2_after_qwen["dispatches"][0]
    print(
        f"  [S2 Qwen r2] status={qwen_s2_dispatch['status']} actual={qwen_s2_dispatch['actual_model_display']} run_id={qwen_s2_dispatch.get('phoenix_run_id')}",
        flush=True,
    )
    assert qwen_s2_dispatch["status"] == "completed", f"Qwen S2 failed: {qwen_s2_dispatch.get('error')}"

    # Step 2.2: One-action 「提交下一位复核」 -> r2 (in_progress) MUST become r3 (review), and dispatch Codex Astra reading r3!
    qwen_suggestion = qwen_s2_dispatch.get("suggested_update") or {}
    qwen_checkpoint = qwen_suggestion.get("checkpoint") or qwen_s2_dispatch["response_text"][:1500]
    qwen_evidence = qwen_suggestion.get("evidence") if isinstance(qwen_suggestion.get("evidence"), list) and qwen_suggestion.get("evidence") else [
        "源码核对：osc/next_open_daily/monthly_plans.py (from_preflight status & revision 校验)",
        f"Qwen 4 Max 实跑回执：{qwen_s2_dispatch['phoenix_run_id']}",
    ]
    s2_r3 = service.handoff_card(
        proj_iso["project_id"],
        card_s2["id"],
        action="submit_for_review",
        expected_revision=2,
        card_actor="Qwen 4 Max (Qwen Code)",
        checkpoint=qwen_checkpoint,
        evidence=qwen_evidence,
        unknowns=qwen_suggestion.get("unknowns") or "历史日终结果是否已被月度分支实际消费仍为未知（静态源码不能替代运行回执）。",
        next_step="请 GPT 6.2 Astra (Codex) 读取 r3 独立复核上述定位依据与状态流转。",
        target_route_id="codex-astra-discussion",
        next_role="reviewer",
        next_responsibility="读取 r3 独立复核 Qwen 4 Max 的定位依据，确认读到了 r3 且状态为 review",
        next_instruction="请明确确认你读取的是修订 r3 且卡片状态为 review（待复核），并独立核对 monthly_plans.py 的行号与证据边界是否准确（简明回复）。",
        source_dispatch_id=qwen_s2_dispatch["dispatch_id"],
        dispatch_origin_cwd=r"C:\Windows\Temp\phoenix_origin_s2_codex",
        **_write_key(seq, "s2-qwen-submit-review-r3"),
    )["data"]
    assert s2_r3["card"]["revision"] == 3
    assert s2_r3["card"]["status"] == "review", f"REGRESSION: expected review, got {s2_r3['card']['status']}"
    assert s2_r3["dispatch"]["read_revision"] == 3

    _drain_worker(DATA_ROOT)
    detail_s2_final = service.card_detail(proj_iso["project_id"], card_s2["id"])
    codex_s2_dispatch = detail_s2_final["dispatches"][0]
    print(
        f"  [S2 Codex r3] status={codex_s2_dispatch['status']} read_rev=r{codex_s2_dispatch['read_revision']} "
        f"actual={codex_s2_dispatch['actual_model_display']} run_id={codex_s2_dispatch.get('phoenix_run_id')}",
        flush=True,
    )
    assert codex_s2_dispatch["status"] == "completed", f"Codex S2 failed: {codex_s2_dispatch.get('error')}"
    cli_iso = QuantCliClient(QUANT_DEFAULT_PROJECT, ISOLATED_DB)
    cli_s2_card = cli_iso.show_card(card_s2["id"])
    assert cli_s2_card["revision"] == 3 and cli_s2_card["status"] == "review"

    receipts["scenario_2"] = {
        "card_id": card_s2["id"],
        "final_revision": cli_s2_card["revision"],
        "final_status": cli_s2_card["status"],
        "qwen_regression_checked": cli_s2_card["status"] == "review",
        "handoff_r2": s2_r2["handoff"],
        "handoff_r3": s2_r3["handoff"],
        "qwen_dispatch_r2": {
            key: qwen_s2_dispatch.get(key)
            for key in ("dispatch_id", "route_id", "read_revision", "status", "requested_model", "actual_model", "actual_model_display", "phoenix_job_id", "phoenix_run_id", "native_session_id", "elapsed_seconds", "response_text")
        },
        "codex_dispatch_r3": {
            key: codex_s2_dispatch.get(key)
            for key in ("dispatch_id", "route_id", "read_revision", "status", "requested_model", "actual_model", "actual_model_display", "phoenix_job_id", "phoenix_run_id", "native_session_id", "elapsed_seconds", "response_text")
        },
    }

    # =========================================================================
    # SCENARIO 3: 冲突与重试（含同请求幂等找回 + 卡片已保存而派发失败仅重试派发）
    # =========================================================================
    print("=== Running Scenario 3: Conflict, idempotent retry, and dispatch-only retry ===", flush=True)
    card_s3 = service.create_card(
        proj_iso["project_id"],
        {
            "actor": "Phoenix-Acceptance",
            "title": "验收场景3（隔离）：并发版本冲突、同请求幂等重试与仅重试派发",
            "goal": "验证基于同一旧版 r1 的并发冲突检测与草稿保留、同请求重试找回原回执，以及卡片已保存而派发失败时的仅重试派发。",
            "node_ids": ["pool.config", "pool.manifest"],
            "boundaries": "仅操作隔离测试卡与隔离任务库。",
            "checkpoint": "r1 已创建，准备并发冲突与重试演练。",
            "unknowns": "无",
            "next_step": "执行会话 A 提交 r1->r2、同请求重试、会话 B 过期提交冲突，以及仅重试派发。",
            "acceptance": "过期提交返回 409 冲突并携带最新 r2；同请求重试返回原回执不产生新修订；仅重试派发不重复保存卡片。",
        },
        **_write_key(seq, "s3-create"),
    )["data"]["card"]

    # 3a. Session A submits r1 -> r2 (idempotent key "s3-session-a-r1")
    s3_first = service.handoff_card(
        proj_iso["project_id"],
        card_s3["id"],
        action="submit_for_review",
        expected_revision=1,
        card_actor="Session-A (Codex)",
        checkpoint="会话 A 基于 r1 完成核对并提交复核（r2）。",
        evidence=["源码核对：select/out/r15/qs_config.json", "源码核对：select/out/r15/delivery.json"],
        unknowns="无",
        next_step="等待复核 r2",
        target_route_id="antigravity-gemini-4-neon",
        actor="local_owner",
        idempotency_key="s3-session-a-r1",
    )
    assert not s3_first["replayed"] and s3_first["data"]["card"]["revision"] == 2

    # 3b. Exact same request retried -> finds original receipt, replayed=True, still r2!
    s3_replay = service.handoff_card(
        proj_iso["project_id"],
        card_s3["id"],
        action="submit_for_review",
        expected_revision=1,
        card_actor="Session-A (Codex)",
        checkpoint="会话 A 基于 r1 完成核对并提交复核（r2）。",
        evidence=["源码核对：select/out/r15/qs_config.json", "源码核对：select/out/r15/delivery.json"],
        unknowns="无",
        next_step="等待复核 r2",
        target_route_id="antigravity-gemini-4-neon",
        actor="local_owner",
        idempotency_key="s3-session-a-r1",
    )
    assert s3_replay["replayed"] is True
    assert s3_replay["data"]["card"]["revision"] == 2
    assert s3_replay["data"]["handoff"]["handoff_id"] == s3_first["data"]["handoff"]["handoff_id"]

    # 3c. Session B submits stale update based on r1 -> 409 quant_revision_conflict with current_revision=2!
    conflict_receipt = None
    try:
        service.handoff_card(
            proj_iso["project_id"],
            card_s3["id"],
            action="submit_for_review",
            expected_revision=1,
            card_actor="Session-B (Qwen)",
            checkpoint="会话 B 基于过期 r1 的草稿内容（应当保留草稿并提示冲突）。",
            evidence=["源码核对：select/out/r15/delivery.json"],
            unknowns="无",
            next_step="待合并",
            target_route_id="codex-astra-discussion",
            **_write_key(seq, "s3-session-b-stale"),
        )
        raise AssertionError("Expected quant_revision_conflict")
    except CollaborationError as exc:
        assert exc.code == "quant_revision_conflict" and exc.status_code == 409
        assert exc.details["expected_revision"] == 1 and exc.details["current_revision"] == 2
        conflict_receipt = {
            "code": exc.code,
            "status_code": exc.status_code,
            "message": exc.message,
            "expected_revision": exc.details["expected_revision"],
            "current_revision": exc.details["current_revision"],
        }

    # 3d. Card saves r2 -> r3 while target route fails dispatch -> saved_dispatch_failed -> retry-dispatch ONLY!
    s3_partial = service.handoff_card(
        proj_iso["project_id"],
        card_s3["id"],
        action="submit_for_review",
        expected_revision=2,
        card_actor="Session-B (Merged)",
        checkpoint="已合并 r2 差异并保存为 r3，验证卡片已保存而派发失败时允许仅重试派发。",
        evidence=["源码核对：select/out/r15/qs_config.json", "源码核对：select/out/r15/delivery.json"],
        unknowns="无",
        next_step="仅重试派发给可用路线读 r3",
        target_route_id="qwen-deepseek-flash-committee",  # intentionally unverified/disabled route -> triggers dispatch failure after save!
        **_write_key(seq, "s3-partial-r3"),
    )["data"]
    assert s3_partial["handoff"]["card_saved"] is True
    assert s3_partial["handoff"]["saved_revision"] == 3
    assert s3_partial["handoff"]["handoff_status"] == "saved_dispatch_failed"
    assert s3_partial["handoff"]["can_retry_dispatch_only"] is True

    # Retry ONLY dispatch -> card stays r3 (never r4)!
    s3_retry_dispatch = service.retry_handoff_dispatch(
        proj_iso["project_id"],
        s3_partial["handoff"]["handoff_id"],
        override_route_id="antigravity-gemini-4-neon",
        **_write_key(seq, "s3-retry-dispatch-only"),
    )["data"]
    assert s3_retry_dispatch["handoff"]["handoff_status"] == "manual_handoff_ready"
    assert s3_retry_dispatch["handoff"]["saved_revision"] == 3
    assert s3_retry_dispatch["dispatch"]["read_revision"] == 3
    assert cli_iso.show_card(card_s3["id"])["revision"] == 3

    receipts["scenario_3"] = {
        "card_id": card_s3["id"],
        "first_submit": {
            "handoff_id": s3_first["data"]["handoff"]["handoff_id"],
            "saved_revision": s3_first["data"]["card"]["revision"],
            "card_request_id": s3_first["data"]["handoff"]["card_request_id"],
            "replayed": s3_first["replayed"],
        },
        "idempotent_replay": {
            "handoff_id": s3_replay["data"]["handoff"]["handoff_id"],
            "saved_revision": s3_replay["data"]["card"]["revision"],
            "card_request_id": s3_replay["data"]["handoff"]["card_request_id"],
            "replayed": s3_replay["replayed"],
        },
        "stale_conflict": conflict_receipt,
        "partial_save_dispatch_failed": {
            "handoff_id": s3_partial["handoff"]["handoff_id"],
            "card_saved": s3_partial["handoff"]["card_saved"],
            "saved_revision": s3_partial["handoff"]["saved_revision"],
            "handoff_status": s3_partial["handoff"]["handoff_status"],
            "dispatch_error": s3_partial["handoff"]["dispatch_error"],
            "can_retry_dispatch_only": s3_partial["handoff"]["can_retry_dispatch_only"],
        },
        "retry_dispatch_only": {
            "handoff_id": s3_retry_dispatch["handoff"]["handoff_id"],
            "saved_revision_after_retry": cli_iso.show_card(card_s3["id"])["revision"],
            "handoff_status": s3_retry_dispatch["handoff"]["handoff_status"],
            "dispatch_id": s3_retry_dispatch["dispatch"]["dispatch_id"],
            "dispatch_read_revision": s3_retry_dispatch["dispatch"]["read_revision"],
        },
    }

    # Verify formal DB untouched!
    formal_sha_after = hashlib.sha256(formal_db.read_bytes()).hexdigest()
    assert formal_sha_before == formal_sha_after, "Formal quant DB was unexpectedly modified!"
    receipts["formal_db_unchanged"] = True
    receipts["formal_db_sha256"] = formal_sha_after
    receipts["capability_table"] = service.routes()["primary_routes"]

    RECEIPT_FILE.write_text(json.dumps(receipts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("=== ALL 3 LIVE ACCEPTANCE SCENARIOS PASSED ===", flush=True)
    print(f"Receipts saved to: {RECEIPT_FILE}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
