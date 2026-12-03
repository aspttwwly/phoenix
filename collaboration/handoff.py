"""Create a read-only handoff projection from authoritative collaboration data."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from .redaction import redact


def build_handoff(store, task_id: str) -> dict[str, Any]:
    conversation = None
    engineering = None
    if hasattr(store, "read_handoff_snapshot"):
        snapshot = store.read_handoff_snapshot(task_id)
        task, project, events = snapshot["task"], snapshot["project"], snapshot["events"]
        event_seq = snapshot["event_seq"]
        conversation = snapshot.get("conversation")
        engineering = snapshot.get("engineering")
    else:
        # Compatibility for read-only callers with a fixed, already captured snapshot.
        task = store.get_task(task_id)
        project = store.get_project(task["project_id"])
        events = store.list_events(task_id=task_id)
        if isinstance(events, dict):
            events = events.get("events", [])
        event_seq = max((event.get("seq", 0) for event in events), default=0)
    payload = redact({
        "schema": "phoenix_task_handoff_v1",
        "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),
        "authoritative": False,
        "source": "collaboration_sqlite",
        "workflow_mode": "manual",
        "task_id": task_id,
        "task_version": task["version"],
        "event_seq": event_seq,
        "project": project,
        "task": task,
        "events": events,
        "next_step": task.get("next_step") or _next_step(task),
        "unverified": [
            "人工导入报告未由执行服务核验。",
            "P1 不启动模型、修改源码、执行测试或回测。",
            "行政归档不代表工程验收通过，也不授予发布权限。",
        ],
    })
    if conversation is not None:
        payload["conversation"] = redact(conversation)
        payload["workflow_mode"] = "discussion_only"
        payload["unverified"][1] = "P2 只开放模型讨论；模型回复不证明代码修改、测试或回测已经执行。"
    if engineering is not None:
        payload["engineering"] = redact(engineering)
        payload["workflow_mode"] = "manually_triggered_engineering"
        payload["unverified"] = [
            "人工导入报告和模型自述不能代替受管执行证据。",
            "工程结论仅适用于当前固定交付、数据、配置、环境及批准版本；核对过期与缺失证据。",
            "工程通过不代表研究假设成立，也不授予生产发布权限。",
        ]
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    payload["snapshot_sha256"] = hashlib.sha256(encoded).hexdigest()
    lines = [
        "# Phoenix 任务交接",
        "",
        f"任务：{task.get('title', task_id)}",
        f"任务 ID：{task_id}；版本：{task['version']}；事件序号：{payload['event_seq']}",
        f"生成时间：{payload['generated_at']}",
        "此文件是数据库的只读导出，不能回写覆盖目标或批准记录。",
        "",
        "## 当前任务",
        "",
        f"阶段：{task['status']}；工程结果：{task.get('engineering_result', 'unverified')}",
        f"下一步：{payload['next_step']}",
    ]
    for title, value in (
        ("当前批准目标", project.get("approved_goal")),
        ("本任务绑定目标", task.get("goal_revision")),
        ("本任务绑定计划", task.get("plan_revision")),
        ("审批", task.get("approvals", [])),
        ("阻塞与未决事项", task.get("blocked_reasons", [])),
        ("人工报告", task.get("reports", [])),
        ("角色会话与消息", {"sessions": task.get("sessions", []), "messages": task.get("messages", [])}),
    ):
        lines += ["", f"## {title}", "", "~~~json", json.dumps(redact(value), ensure_ascii=False, indent=2), "~~~"]
    if conversation is not None:
        lines += [
            "", "## P2 角色会话、消息与投递记录", "",
            "模型回复只是讨论结果；未知派发不得自动重发。接手前核对会话、输入版本及未决状态。",
            "", "~~~json", json.dumps(redact(conversation), ensure_ascii=False, indent=2), "~~~",
        ]
    if engineering is not None:
        lines += ["", "## P3 受控工程闭环与证据", "", "~~~json", json.dumps(redact(engineering), ensure_ascii=False, indent=2), "~~~"]
    lines += ["", "## 未验证项", "", *[f"- {item}" for item in payload["unverified"]], ""]
    payload["markdown"] = redact("\n".join(lines))
    return payload


def _next_step(task: dict[str, Any]) -> str:
    if task.get("status") == "completed":
        return "保留归档与未验证标签；需要继续时建立明确的新任务或版本。"
    if task.get("blocked_reasons"):
        return "先处理阻塞或待决定事项，再按当前批准版本继续。"
    return {
        "planning": "形成并批准本任务计划。",
        "ready": "按批准计划记录人工实施交接；P1 不启动编码代理。",
        "implementing": "导入实施报告并提交人工复核。",
        "review_pending": "导入针对当前材料的复核意见。",
        "acceptance_pending": "核对问题与未验证项，选择行政归档或等待后续真实验证。",
        "completed": "保留归档与未验证标签；需要继续时建立明确的新任务或版本。",
    }.get(task.get("status"), "核对任务状态、批准版本与未决事项。")
