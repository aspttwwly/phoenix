"""Phoenix Internal Research Committee Debate Engine.

Enables heterogeneous models inside Phoenix (Codex GPT-6.3-Astra, Antigravity Gemini,
Alibaba Bailian Token Plan Qwen/DeepSeek/GLM, DeepSeek Official) to conduct structured,
multi-round, self-directed research debates without relying on external platforms:

  Phase A (Parallel): 1-3 Proposers draft competing falsifiable hypotheses + formulas + specs
                      (in Round 2+, Defenders answer cross-questions & deterministic errors)
  Referee (0.5s):     SymPy equation audit + Phoenix deterministic hard-constraint verifier
  Phase B (Red-Team): Cross-Examiner fires sharp falsifiable questions targeting weak spots
  Phase C (Judge):    Arbiter distills consensus points, open disputes, and owner decision gates
  Pause / Resume:     Persists every turn to SQLite so multi-minute / overnight sessions survive
                      browser closes or restarts, with owner interjection at any pause point.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import sqlite3
import threading
import time
from typing import Any

from .debate_exporter import DEBATE_EXPORT_MIME, SUPPORTED_DEBATE_EXPORT_FORMATS, build_committee_export_pack
from .math_engine import audit_equations_against_contract, extract_latex_equations
from .research_exchange import CIVIL_AERO_ACADEMIC_FRAMING, sanitize_civil_aero_terminology
from .store import _id, _now

DEBATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_debates(
    debate_id TEXT PRIMARY KEY,
    quest_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_debates_quest ON studio_debates(quest_id, updated_at DESC);
"""

_DEBATE_LOCK = threading.RLock()
_ACTIVE_DEBATE_CANCEL: dict[str, threading.Event] = {}
_ACTIVE_DEBATE_PAUSE_ONLY: dict[str, bool] = {}
_DEBATE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="phoenix-debate")


def ensure_debate_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DEBATE_SCHEMA)


def _is_aero_quest(quest: dict[str, Any]) -> bool:
    hay = f"{quest.get('title', '')} {quest.get('goal', '')} {quest.get('domain', '')}".lower()
    return any(tok in hay for tok in ("射流", "蒙皮", "气动", "姿态力矩", "jetskin", "aerodynamic", "physics"))


def _clean_text_for_quest(text: str, quest: dict[str, Any]) -> str:
    if _is_aero_quest(quest):
        return sanitize_civil_aero_terminology(text)
    return text


def _extract_json_block(raw_text: str) -> tuple[dict[str, Any], str]:
    """Parse structured JSON from model output with graceful fallback."""
    txt = str(raw_text or "").strip()
    if not txt:
        return {}, "empty"
    candidates: list[str] = []
    # Prefer fenced ```json ... ``` blocks
    for m in re.finditer(r"```(?:json)?\s*\n([\s\S]*?)```", txt, flags=re.I):
        block = m.group(1).strip()
        if block.startswith("{") and block.endswith("}"):
            candidates.append(block)
    if txt.startswith("{") and txt.endswith("}"):
        candidates.append(txt)
    else:
        first = txt.find("{")
        last = txt.rfind("}")
        if first != -1 and last > first:
            candidates.append(txt[first : last + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj, "json"
        except ValueError:
            continue
    return {}, "prose_fallback"


def _quest_brief_block(quest: dict[str, Any], memories: list[dict[str, Any]], candidates: list[dict[str, Any]]) -> str:
    hard = quest.get("hard_constraints") or []
    constraints_lines = []
    for hc in hard[:12]:
        if isinstance(hc, dict):
            constraints_lines.append(
                f"- {hc.get('metric') or hc.get('name')}: {hc.get('op') or hc.get('operator') or ''} {hc.get('target') or hc.get('threshold') or ''} {hc.get('unit') or ''}（{hc.get('description') or ''}）"
            )
    mem_lines = []
    for m in memories[:14]:
        kind = "避坑红线" if m.get("kind") == "pitfall" else "已证共识"
        mem_lines.append(f"- [{kind}] {m.get('title', '')}: {str(m.get('summary') or '')[:220]}")
    cand_lines = []
    for c in candidates[:8]:
        cand_lines.append(
            f"- [{c.get('verdict', 'PENDING')} · score={c.get('score', 0)}] {c.get('name', '')}: {str(c.get('hypothesis') or '')[:160]}"
        )
    parts = [
        f"【课题名称】{quest.get('title', '')}",
        f"【研究目标】{quest.get('goal', '')}",
    ]
    if constraints_lines:
        parts.append("【不可妥协硬约束】\n" + "\n".join(constraints_lines))
    if mem_lines:
        parts.append("【已有共识与已证伪避坑红线（严禁重复踩坑）】\n" + "\n".join(mem_lines))
    if cand_lines:
        parts.append("【当前画布代表候选】\n" + "\n".join(cand_lines))
    return _clean_text_for_quest("\n\n".join(parts), quest)


def _format_prior_history(debate: dict[str, Any], *, max_chars: int = 16000) -> str:
    turns = debate.get("turns") or []
    if not turns:
        return ""
    blocks = []
    for t in turns[-14:]:
        rnum = t.get("round_index", 0)
        phase = t.get("phase", "")
        speaker = t.get("speaker_label") or t.get("route_label") or phase
        summary = str(t.get("summary") or "").strip()
        structured = t.get("structured") or {}
        lines = [f"### Round {rnum} · {phase} · {speaker}"]
        if summary:
            lines.append(summary[:1200])
        if phase == "cross_examine" and structured.get("questions"):
            for q in structured["questions"][:6]:
                if isinstance(q, dict):
                    lines.append(f"  - 质询[{q.get('severity', 'major')}] ({q.get('target_speaker', '全体')}): {q.get('question', '')} | 证伪检验: {q.get('falsification_test', '')}")
        if phase == "adjudicate":
            if structured.get("consensus_points"):
                lines.append("  - 暂定共识: " + "；".join(str(x.get("title") or x) for x in structured["consensus_points"][:5] if x))
            if structured.get("open_disputes"):
                lines.append("  - 未决分歧: " + "；".join(str(x.get("topic") or x) for x in structured["open_disputes"][:4] if x))
            if structured.get("next_round_focus"):
                lines.append(f"  - 下轮聚焦: {structured['next_round_focus']}")
        if phase == "owner_interjection":
            lines.append(f"  - 【课题主人裁决与新指令】: {t.get('raw_text', '')}")
        ver = t.get("verifier_result")
        if isinstance(ver, dict) and ver.get("verdict"):
            lines.append(f"  - [确定性验证器裁决] {ver.get('candidate_name', '')} -> {ver.get('verdict')} (score={ver.get('score')}) {ver.get('reason', '')[:240]}")
        math_res = t.get("math_audit")
        if isinstance(math_res, dict) and math_res.get("equation_count", 0) > 0:
            lines.append(
                f"  - [SymPy公式审计] 抽取 {math_res.get('equation_count')} 条公式，通过 {math_res.get('passed_count', 0)}，告警/反例 {math_res.get('failed_count', 0)}"
            )
        blocks.append("\n".join(lines))
    joined = "\n\n".join(blocks)
    return joined[-max_chars:]


def _build_proposer_prompt(
    quest: dict[str, Any],
    debate: dict[str, Any],
    *,
    speaker_label: str,
    round_idx: int,
    memories: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> str:
    framing = (CIVIL_AERO_ACADEMIC_FRAMING + "\n\n") if _is_aero_quest(quest) else ""
    brief = _quest_brief_block(quest, memories, candidates)
    history = _format_prior_history(debate)
    is_defense = round_idx > 1 and bool(history)
    role_desc = (
        f"你是 Phoenix 内部科研委员会的【第 {round_idx} 轮答辩与修正主攻手：{speaker_label}】。\n"
        "请逐条正面回应上一轮红队质询官提出的问题、确定性验证器暴露的硬约束缺口，以及课题主人的最新裁决指令。\n"
        "若某条假设在物理/数学上已被证伪，必须坦诚承认证伪（写入 conceded_dead_ends），绝不强词夺理；若可修正，必须给出定量修正方程与新的可验证参数。"
        if is_defense
        else f"你是 Phoenix 内部科研委员会的【第 {round_idx} 轮独立提案主攻手：{speaker_label}】。\n"
        "请围绕议题提出清晰、可定量证伪的技术路线、核心数学表达（用 LaTeX `$...$`）与明确的失效边界条件，避免泛泛而谈。"
    )
    schema_hint = """
请严格输出一个合法 JSON 对象（可用 ```json ... ``` 包裹），字段如下：
{
  "headline": "不超过 30 字的本轮核心主张标题",
  "position_summary": "200-500 字核心论证，可包含 LaTeX 公式 $...$",
  "key_equations": ["关键定量公式 LaTeX（不含$）"],
  "rebuttals": [
    {"question_ref": "对应的质询点（首轮可空数组）", "response": "定量回应或修正", "status": "resolved|revised|conceded"}
  ],
  "conceded_dead_ends": ["本轮确认放弃的死路（如有）"],
  "assumptions_and_limits": ["关键假设与失效条件"],
  "candidate_spec": {
    "name": "若能给出可量化候选方案填方案名，否则填 null",
    "hypothesis": "核心可证伪机理描述",
    "failure_conditions": ["什么数值现象出现即判证伪"],
    "spec": {}
  },
  "questions_for_peers": ["你向其他模型提出的 1-2 个反问（用于交叉质询）"]
}
"""
    parts = [
        framing.strip(),
        role_desc,
        f"【本场研讨议题】{debate.get('topic', '')}",
        brief,
    ]
    if history:
        parts.append("【前序轮次研讨与验真记录】\n" + history)
    parts.append(schema_hint.strip())
    return _clean_text_for_quest("\n\n".join(p for p in parts if p), quest)


def _build_examiner_prompt(
    quest: dict[str, Any],
    debate: dict[str, Any],
    *,
    round_idx: int,
    round_proposals: list[dict[str, Any]],
    memories: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> str:
    framing = (CIVIL_AERO_ACADEMIC_FRAMING + "\n\n") if _is_aero_quest(quest) else ""
    brief = _quest_brief_block(quest, memories, candidates)
    prop_blocks = []
    for p in round_proposals:
        st = p.get("structured") or {}
        ver = p.get("verifier_result") or {}
        ma = p.get("math_audit") or {}
        prop_blocks.append(
            f"#### 发言人：{p.get('speaker_label')}（模型：{p.get('actual_model') or p.get('requested_model')}）\n"
            f"- 主张：{st.get('headline') or p.get('summary', '')[:160]}\n"
            f"- 论证：{str(st.get('position_summary') or p.get('raw_text', ''))[:2400]}\n"
            f"- 公式：{json.dumps(st.get('key_equations') or [], ensure_ascii=False)}\n"
            f"- 反问：{json.dumps(st.get('questions_for_peers') or [], ensure_ascii=False)}\n"
            f"- 确定性验证结果：{json.dumps(ver, ensure_ascii=False) if ver else '无'}\n"
            f"- SymPy审计：公式 {ma.get('equation_count', 0)} 条，告警 {ma.get('failed_count', 0)} 条"
        )
    schema_hint = """
你是 Phoenix 内部科研委员会的【独立红队交叉质询官】。
你的任务不是客套赞美，而是对比所有提案之间的矛盾、检查守恒律/量纲/硬约束漏洞、吸收提案方之间的互问，提出 3-5 条最致命、可定量证伪的交叉质询！
请严格输出合法 JSON（可用 ```json ... ``` 包裹）：
{
  "critique_summary": "150-350 字总体红队尖锐点评",
  "questions": [
    {
      "id": "Q1",
      "target_speaker": "被质询的发言人名称或全体",
      "severity": "critical|major|minor",
      "question": "尖锐、具体的质询问题（可含 LaTeX 公式）",
      "falsification_test": "对方必须给出什么数值/推导才能过关，否则判证伪"
    }
  ],
  "cross_model_contradictions": ["模型 A 与模型 B 之间的直接物理/数值矛盾"],
  "suspected_dead_ends": ["建议下轮直接剪枝的死路"]
}
"""
    parts = [
        framing.strip(),
        f"【本场研讨议题 · 第 {round_idx} 轮交叉质询】{debate.get('topic', '')}",
        brief,
        "【本轮各主攻手提交的方案与验真结果】\n" + "\n\n".join(prop_blocks),
        schema_hint.strip(),
    ]
    return _clean_text_for_quest("\n\n".join(p for p in parts if p), quest)


def _build_arbiter_prompt(
    quest: dict[str, Any],
    debate: dict[str, Any],
    *,
    round_idx: int,
    round_turns: list[dict[str, Any]],
    memories: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> str:
    framing = (CIVIL_AERO_ACADEMIC_FRAMING + "\n\n") if _is_aero_quest(quest) else ""
    brief = _quest_brief_block(quest, memories, candidates)
    turn_lines = []
    for t in round_turns:
        turn_lines.append(
            f"#### [{t.get('phase')}] {t.get('speaker_label')}（{t.get('actual_model') or t.get('requested_model')}）\n"
            f"{str(t.get('summary') or t.get('raw_text', ''))[:1800]}"
        )
        if t.get("phase") == "cross_examine":
            qs = (t.get("structured") or {}).get("questions") or []
            for q in qs[:6]:
                if isinstance(q, dict):
                    turn_lines.append(f"  - 质询 {q.get('id', '')} [{q.get('severity', '')}]: {q.get('question', '')}")
        if t.get("verifier_result"):
            turn_lines.append(f"  - 确定性验证：{json.dumps(t['verifier_result'], ensure_ascii=False)}")
    schema_hint = """
你是 Phoenix 内部科研委员会的【终审仲裁与收束官】。
请基于本轮各方提案、红队交叉质询与确定性验真结果，沉淀已经站稳脚跟的硬共识、明确尚未弥合的核心分歧，并提炼 1-2 个需要课题主人拍板的工程/方向选择。
请严格输出合法 JSON（可用 ```json ... ``` 包裹）：
{
  "round_summary": "150-300 字本轮研判总结",
  "verdict_trend": "converging|diverging|needs_owner_decision|go_achieved",
  "consensus_points": [
    {"title": "共识短标题", "statement": "带量化边界的清晰结论（可含 LaTeX）", "confidence": "high|medium"}
  ],
  "dead_ends_to_seal": ["本轮可封存的死路"],
  "open_disputes": [
    {"topic": "未决核心分歧", "positions": "各方观点简述", "what_resolves_it": "下一轮什么计算或判定可以解决"}
  ],
  "owner_decision_prompts": [
    {"question": "需要课题主人拍板的问题", "options": ["选项A", "选项B"], "recommendation": "委员会推荐选项与理由"}
  ],
  "next_round_focus": "下一轮（若继续）应聚焦的唯一最高价值靶点"
}
"""
    parts = [
        framing.strip(),
        f"【本场研讨议题 · 第 {round_idx} 轮收束与仲裁】{debate.get('topic', '')}",
        brief,
        "【本轮全部发言与红队质询】\n" + "\n\n".join(turn_lines),
        schema_hint.strip(),
    ]
    return _clean_text_for_quest("\n\n".join(p for p in parts if p), quest)


def _run_sympy_audit_on_turn(text: str, quest: dict[str, Any], candidate_spec: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        eqs = extract_latex_equations(text or "", source="debate_turn")
        if not eqs:
            return {"equation_count": 0, "passed_count": 0, "failed_count": 0, "equations": []}
        audited = audit_equations_against_contract(
            eqs[:12],
            quest,
            candidate_spec=(candidate_spec.get("spec") if isinstance(candidate_spec, dict) else None),
        )
        passed = sum(1 for item in audited if item.get("status") in {"ok", "consistent", "verified"})
        failed = sum(1 for item in audited if item.get("status") in {"violation", "counterexample", "mismatch", "error"})
        return {
            "equation_count": len(audited),
            "passed_count": passed,
            "failed_count": failed,
            "equations": [
                {
                    "latex": item.get("latex", ""),
                    "status": item.get("status", ""),
                    "note": str(item.get("note") or item.get("message") or "")[:180],
                }
                for item in audited[:6]
            ],
        }
    except Exception:
        return {"equation_count": 0, "passed_count": 0, "failed_count": 0, "equations": []}


class CommitteeDebateMixin:
    """Mixin attached to StudioService providing persistent multi-model internal committee debates."""

    def _save_debate(self, debate: dict[str, Any]) -> None:
        debate["updated_at"] = _now()
        with self.store._connection() as conn:
            ensure_debate_schema(conn)
            conn.execute(
                "INSERT INTO studio_debates(debate_id, quest_id, status, created_at, updated_at, data_json) "
                "VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(debate_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at, data_json=excluded.data_json",
                (
                    debate["debate_id"],
                    debate["quest_id"],
                    debate["status"],
                    debate["created_at"],
                    debate["updated_at"],
                    json.dumps(debate, ensure_ascii=False),
                ),
            )
            conn.commit()

    def _reconcile_stale_debate(self, debate: dict[str, Any]) -> dict[str, Any]:
        if debate.get("status") in {"queued", "running"}:
            with _DEBATE_LOCK:
                is_live = debate["debate_id"] in _ACTIVE_DEBATE_CANCEL
            if not is_live:
                debate = dict(debate)
                debate["status"] = "paused"
                debate["progress"] = "服务曾重启，已安全保留此前全部轮次与断点，点击「续跑」即可继续。"
                debate["active_speaker"] = None
                self._save_debate(debate)
        return debate

    def list_debates(self, quest_id: str) -> list[dict[str, Any]]:
        with self.store._connection() as conn:
            ensure_debate_schema(conn)
            rows = conn.execute(
                "SELECT data_json FROM studio_debates WHERE quest_id=? ORDER BY updated_at DESC LIMIT 30",
                (quest_id,),
            ).fetchall()
        out = []
        for (raw,) in rows:
            item = self._reconcile_stale_debate(json.loads(raw))
            out.append(item)
        return out

    def get_debate(self, debate_id: str) -> dict[str, Any]:
        with self.store._connection() as conn:
            ensure_debate_schema(conn)
            row = conn.execute("SELECT data_json FROM studio_debates WHERE debate_id=?", (debate_id,)).fetchone()
            if not row:
                from .studio_service import _err

                raise _err("debate_not_found", f"未找到内部研讨记录：{debate_id}", 404)
            return self._reconcile_stale_debate(json.loads(row[0]))

    def _validate_seat(self, seat: dict[str, Any], *, role_name: str) -> dict[str, Any]:
        from runners.cli import resolve_reasoning_effort_for_profile
        from .studio_service import _err

        rid = str(seat.get("route_id") or "").strip()
        if not rid:
            raise _err("missing_debate_route", f"{role_name}未指定模型路线。", 422)
        rt = self._find_route(rid)
        if rt.get("dispatch_mode") == "manual_handoff":
            raise _err("manual_route_in_debate", f"{role_name}（{rt.get('display_model')}）为人工接手路线，内部自动研讨请选择自动模型。", 422)
        try:
            prof = self._find_profile(rid)
        except Exception:
            prof = None
        effort_raw = seat.get("reasoning_effort")
        try:
            resolved_eff, eff_meta = resolve_reasoning_effort_for_profile(prof, effort_raw, route=rt)
        except ValueError as exc:
            raise _err("unsupported_reasoning_effort", f"{role_name}推理力度无效：{exc}", 422) from exc
        timeout_s = max(60, min(600, int(eff_meta.get("timeout_seconds") or 240)))
        return {
            "route_id": rid,
            "platform_id": seat.get("platform_id") or rt.get("platform_id") or "",
            "display_model": rt.get("display_model") or rid,
            "client_name": rt.get("client_name") or "",
            "label": str(seat.get("label") or "").strip() or f"{rt.get('display_model') or rid}",
            "reasoning_effort": resolved_eff,
            "reasoning_effort_label": eff_meta.get("label") or resolved_eff,
            "timeout_seconds": timeout_s,
        }

    def start_debate(
        self,
        quest_id: str,
        *,
        topic: str,
        proposers: list[dict[str, Any]],
        examiner: dict[str, Any] | None = None,
        arbiter: dict[str, Any] | None = None,
        max_rounds: int = 3,
        pause_every_rounds: int = 1,
        auto_verify_specs: bool = True,
        stop_on_go: bool = False,
        synchronous: bool = False,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .studio_service import _err

        clean_topic = str(topic or "").strip()
        if not clean_topic:
            raise _err("empty_debate_topic", "请填写本场内部研讨的核心议题。", 422)
        with self.store._connection() as conn:
            ensure_debate_schema(conn)
            self._read_quest(conn, quest_id)

        if not proposers or len(proposers) > 3:
            raise _err("invalid_debate_proposers", "请至少选择 1 个、最多 3 个提案/答辩模型。", 422)

        valid_proposers = [
            self._validate_seat(s, role_name=f"主攻手 #{idx + 1}")
            for idx, s in enumerate(proposers)
        ]
        valid_examiner = self._validate_seat(examiner, role_name="红队交叉质询官") if (examiner and examiner.get("route_id")) else None
        valid_arbiter = self._validate_seat(arbiter, role_name="终审仲裁官") if (arbiter and arbiter.get("route_id")) else None

        debate_id = _id("sdeb")
        now = _now()
        debate = {
            "debate_id": debate_id,
            "quest_id": quest_id,
            "topic": clean_topic[:2000],
            "status": "queued",
            "progress": "已组建多模型委员会，准备开始第 1 轮并发提案…",
            "active_speaker": None,
            "proposers": valid_proposers,
            "examiner": valid_examiner,
            "arbiter": valid_arbiter,
            "max_rounds": max(1, min(10, int(max_rounds or 3))),
            "pause_every_rounds": max(0, min(10, int(pause_every_rounds if pause_every_rounds is not None else 1))),
            "auto_verify_specs": bool(auto_verify_specs),
            "stop_on_go": bool(stop_on_go),
            "current_round": 0,
            "completed_rounds": 0,
            "model_calls": 0,
            "total_elapsed_seconds": 0.0,
            "total_cost_usd": 0.0,
            "turns": [],
            "latest_consensus": [],
            "latest_disputes": [],
            "latest_owner_prompts": [],
            "created_candidate_ids": [],
            "stop_reason": "",
            "error": "",
            "created_by": actor,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
        }
        self._save_debate(debate)
        self._launch_debate_worker(debate_id, synchronous=synchronous)
        return self.get_debate(debate_id)

    def _launch_debate_worker(self, debate_id: str, *, synchronous: bool = False) -> None:
        cancel_ev = threading.Event()
        with _DEBATE_LOCK:
            _ACTIVE_DEBATE_CANCEL[debate_id] = cancel_ev
            _ACTIVE_DEBATE_PAUSE_ONLY[debate_id] = False
        if synchronous:
            self._execute_debate(debate_id, cancel_ev)
        else:
            _DEBATE_EXECUTOR.submit(self._execute_debate, debate_id, cancel_ev)

    def export_debate_artifact(
        self,
        debate_id: str,
        *,
        export_format: str = "zip",
        save_to_local: bool = True,
        include_preview_media: bool = False,
    ) -> dict[str, Any]:
        from .studio_service import _err

        fmt = str(export_format or "zip").strip().lower()
        if fmt not in SUPPORTED_DEBATE_EXPORT_FORMATS:
            raise _err(
                "unsupported_debate_export_format",
                f"不支持的导出格式：{fmt}（支持 {', '.join(SUPPORTED_DEBATE_EXPORT_FORMATS)}）",
                422,
            )
        debate = self.get_debate(debate_id)
        detail = self.get_quest_detail(debate["quest_id"])
        quest = detail["quest"]
        pack = build_committee_export_pack(
            quest,
            debate,
            source_root=self.source_root,
            save_to_local=save_to_local,
        )
        fname, raw_bytes = pack["_blobs"][fmt]
        resp: dict[str, Any] = {
            "debate_id": debate_id,
            "format": fmt,
            "filename": fname,
            "mime_type": DEBATE_EXPORT_MIME[fmt],
            "size_bytes": len(raw_bytes),
            "content_base64": base64.b64encode(raw_bytes).decode("ascii"),
            "stem": pack["stem"],
            "project_stem": pack["project_stem"],
            "date_yyyymmdd": pack["date_yyyymmdd"],
            "code6": pack["code6"],
            "zip_filename": pack["zip_filename"],
            "zip_size_bytes": pack["zip_size_bytes"],
            "zip_sha256": pack["zip_sha256"],
            "saved_dir": pack["saved_dir"],
            "saved_zip_path": pack["saved_zip_path"],
            "files": pack["files"],
        }
        if include_preview_media:
            resp["preview_png_base64"] = base64.b64encode(pack["_blobs"]["png"][1]).decode("ascii")
            resp["preview_gif_base64"] = base64.b64encode(pack["_blobs"]["gif"][1]).decode("ascii")
        return resp

    def pause_or_cancel_debate(self, debate_id: str, *, cancel: bool = False) -> dict[str, Any]:
        debate = self.get_debate(debate_id)
        with _DEBATE_LOCK:
            ev = _ACTIVE_DEBATE_CANCEL.get(debate_id)
            if ev is not None:
                _ACTIVE_DEBATE_PAUSE_ONLY[debate_id] = not cancel
                ev.set()
        if debate["status"] in {"queued", "running"}:
            debate["progress"] = "正在停止本场研讨…" if cancel else "正在完成/安全中断当前发言并保存断点…"
            if ev is None:
                debate["status"] = "cancelled" if cancel else "paused"
                debate["active_speaker"] = None
            self._save_debate(debate)
        return debate

    def interject_and_resume_debate(
        self,
        debate_id: str,
        *,
        owner_note: str = "",
        additional_rounds: int = 0,
        resume: bool = True,
        synchronous: bool = False,
        actor: str = "local_owner",
    ) -> dict[str, Any]:
        from .studio_service import _err

        debate = self.get_debate(debate_id)
        if debate["status"] in {"queued", "running"}:
            raise _err("debate_already_running", "当前研讨仍在运行中，请先点击暂停或等待本轮停靠后再注入指令。", 409)
        note = str(owner_note or "").strip()
        if note:
            debate["turns"].append(
                {
                    "turn_id": _id("dtrn"),
                    "round_index": int(debate.get("completed_rounds") or 0),
                    "phase": "owner_interjection",
                    "speaker_label": "课题主人（插话/裁决）",
                    "route_id": "owner",
                    "route_label": actor,
                    "summary": note[:400],
                    "raw_text": note[:6000],
                    "structured": {"note": note[:6000]},
                    "created_at": _now(),
                }
            )
        if additional_rounds and additional_rounds > 0:
            debate["max_rounds"] = min(15, int(debate.get("max_rounds") or 1) + int(additional_rounds))
        elif resume and int(debate.get("completed_rounds") or 0) >= int(debate.get("max_rounds") or 1):
            # Automatically grant 1 more round if user clicks Resume after reaching max_rounds
            debate["max_rounds"] = min(15, int(debate.get("completed_rounds") or 0) + 1)

        if resume:
            debate["status"] = "queued"
            debate["stop_reason"] = ""
            debate["error"] = ""
            debate["finished_at"] = None
            debate["progress"] = f"已接收主人指示，准备继续第 {int(debate.get('completed_rounds') or 0) + 1} 轮研讨…"
            self._save_debate(debate)
            self._launch_debate_worker(debate_id, synchronous=synchronous)
        else:
            self._save_debate(debate)
        return self.get_debate(debate_id)

    def _invoke_debate_seat(
        self,
        quest_id: str,
        seat: dict[str, Any],
        prompt: str,
        *,
        role: str,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        return self._invoke_route(
            seat["route_id"],
            prompt,
            quest_id=quest_id,
            role=role,
            timeout_seconds=int(seat.get("timeout_seconds") or 240),
            cancel_event=cancel_event,
            reasoning_effort=seat.get("reasoning_effort"),
        )

    def _execute_debate(self, debate_id: str, cancel_event: threading.Event) -> None:
        try:
            debate = self.get_debate(debate_id)
            quest_id = debate["quest_id"]
            debate["status"] = "running"
            self._save_debate(debate)

            start_round = int(debate.get("completed_rounds") or 0) + 1
            max_rounds = int(debate.get("max_rounds") or 1)
            pause_every = int(debate.get("pause_every_rounds") or 0)
            rounds_run_this_burst = 0

            for round_idx in range(start_round, max_rounds + 1):
                if cancel_event.is_set():
                    break
                detail = self.get_quest_detail(quest_id)
                quest = detail["quest"]
                memories = detail["memories"]
                candidates = detail["candidates"]

                debate["current_round"] = round_idx
                proposers = debate.get("proposers") or []
                phase_a = "defend" if round_idx > 1 else "propose"
                names_joined = " + ".join(f"{p['label']}({p['reasoning_effort_label']})" for p in proposers)
                debate["progress"] = (
                    f"第 {round_idx}/{max_rounds} 轮 · {'并发答辩修正' if phase_a == 'defend' else '并发独立提案'}：{names_joined}"
                )
                debate["active_speaker"] = names_joined
                self._save_debate(debate)

                # Phase A: Run proposers concurrently!
                round_prop_turns: list[dict[str, Any]] = []
                go_hit_this_round = False

                def run_one_proposer(idx: int, seat: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                    prompt = _build_proposer_prompt(
                        quest,
                        debate,
                        speaker_label=seat["label"],
                        round_idx=round_idx,
                        memories=memories,
                        candidates=candidates,
                    )
                    receipt = self._invoke_debate_seat(quest_id, seat, prompt, role="planner", cancel_event=cancel_event)
                    parsed, parse_mode = _extract_json_block(receipt.get("text") or "")
                    summary = str(parsed.get("headline") or parsed.get("position_summary") or receipt.get("text") or "").strip()[:500]
                    math_text = "\n".join(
                        [
                            str(parsed.get("position_summary") or ""),
                            *[f"${eq}$" for eq in (parsed.get("key_equations") or []) if isinstance(eq, str)],
                            str(receipt.get("text") or ""),
                        ]
                    )
                    cand_spec = parsed.get("candidate_spec") if isinstance(parsed.get("candidate_spec"), dict) else None
                    math_audit = _run_sympy_audit_on_turn(math_text, quest, cand_spec)

                    verifier_result: dict[str, Any] | None = None
                    if (
                        debate.get("auto_verify_specs")
                        and isinstance(cand_spec, dict)
                        and cand_spec.get("name")
                        and isinstance(cand_spec.get("spec"), dict)
                        and cand_spec.get("spec")
                    ):
                        try:
                            saved = self._save_candidate(
                                quest,
                                {
                                    "name": str(cand_spec["name"])[:120],
                                    "hypothesis": str(cand_spec.get("hypothesis") or summary)[:1200],
                                    "failure_conditions": cand_spec.get("failure_conditions") or [],
                                    "spec": cand_spec["spec"],
                                    "lineage": {
                                        "stage": 2 if round_idx >= 2 else 1,
                                        "edge_kind": "refine" if round_idx >= 2 else "diverge",
                                        "branch_reason": f"内部委员会研讨第 {round_idx} 轮（{seat['label']}）",
                                        "source": "recorded",
                                    },
                                },
                                provenance={
                                    "source_kind": "committee_debate",
                                    "debate_id": debate_id,
                                    "round_index": round_idx,
                                    "route_id": receipt["route_id"],
                                    "route_label": receipt["route_label"],
                                    "requested_model": receipt.get("requested_model"),
                                    "actual_model": receipt.get("actual_model"),
                                    "actual_model_display": receipt.get("actual_model_display"),
                                    "receipt_id": receipt.get("receipt_id"),
                                },
                                auto_verify=True,
                                round_index=round_idx,
                            )
                            verifier_result = {
                                "candidate_id": saved.get("candidate_id"),
                                "candidate_name": saved.get("name"),
                                "verdict": saved.get("verdict"),
                                "score": saved.get("score"),
                                "reason": str((saved.get("verification") or {}).get("summary") or "")[:300],
                            }
                        except Exception as exc:
                            verifier_result = {"verdict": "SKIPPED", "reason": f"候选入库验证跳过：{str(exc)[:180]}"}

                    turn = {
                        "turn_id": _id("dtrn"),
                        "round_index": round_idx,
                        "phase": phase_a,
                        "speaker_label": seat["label"],
                        "route_id": receipt["route_id"],
                        "route_label": receipt["route_label"],
                        "requested_model": receipt.get("requested_model"),
                        "actual_model": receipt.get("actual_model") or receipt.get("actual_model_display"),
                        "reasoning_effort": receipt.get("reasoning_effort") or seat.get("reasoning_effort"),
                        "reasoning_effort_label": receipt.get("reasoning_effort_label") or seat.get("reasoning_effort_label"),
                        "elapsed_seconds": receipt.get("elapsed_seconds") or 0.0,
                        "cost_usd": receipt.get("cost_usd") or 0.0,
                        "parse_mode": parse_mode,
                        "summary": summary,
                        "structured": parsed,
                        "raw_text": str(receipt.get("text") or "")[:12000],
                        "math_audit": math_audit,
                        "verifier_result": verifier_result,
                        "created_at": _now(),
                    }
                    return idx, turn

                if len(proposers) == 1:
                    _, turn = run_one_proposer(0, proposers[0])
                    ordered_turns = [turn]
                else:
                    results_map: dict[int, dict[str, Any]] = {}
                    errors_list: list[str] = []
                    with ThreadPoolExecutor(max_workers=min(3, len(proposers))) as pool:
                        futs = {pool.submit(run_one_proposer, i, s): (i, s) for i, s in enumerate(proposers)}
                        for fut in as_completed(futs):
                            idx, seat = futs[fut]
                            try:
                                k, t_obj = fut.result()
                                results_map[k] = t_obj
                            except Exception as exc:
                                errors_list.append(f"{seat['label']}: {exc}")
                                results_map[idx] = {
                                    "turn_id": _id("dtrn"),
                                    "round_index": round_idx,
                                    "phase": phase_a,
                                    "speaker_label": seat["label"],
                                    "route_id": seat["route_id"],
                                    "route_label": seat["label"],
                                    "error": str(exc)[:400],
                                    "summary": f"本轮调用失败：{str(exc)[:240]}",
                                    "structured": {},
                                    "raw_text": "",
                                    "created_at": _now(),
                                }
                    ordered_turns = [results_map[i] for i in sorted(results_map.keys())]
                    if all(t.get("error") for t in ordered_turns):
                        raise RuntimeError("；".join(errors_list))

                for t in ordered_turns:
                    round_prop_turns.append(t)
                    debate["turns"].append(t)
                    if not t.get("error"):
                        debate["model_calls"] += 1
                        debate["total_elapsed_seconds"] = round(
                            float(debate.get("total_elapsed_seconds") or 0.0) + float(t.get("elapsed_seconds") or 0.0), 2
                        )
                        debate["total_cost_usd"] = round(
                            float(debate.get("total_cost_usd") or 0.0) + float(t.get("cost_usd") or 0.0), 6
                        )
                    vr = t.get("verifier_result") or {}
                    if vr.get("candidate_id") and vr["candidate_id"] not in debate["created_candidate_ids"]:
                        debate["created_candidate_ids"].append(vr["candidate_id"])
                    if vr.get("verdict") == "GO":
                        go_hit_this_round = True
                self._save_debate(debate)

                if cancel_event.is_set():
                    break

                round_all_turns = list(round_prop_turns)

                # Phase B: Cross-Examination (Red-Team questioning)
                examiner = debate.get("examiner")
                if examiner and any(not t.get("error") for t in round_prop_turns):
                    debate["progress"] = (
                        f"第 {round_idx}/{max_rounds} 轮 · 红队交叉质询：{examiner['label']}({examiner['reasoning_effort_label']})"
                    )
                    debate["active_speaker"] = examiner["label"]
                    self._save_debate(debate)
                    ex_prompt = _build_examiner_prompt(
                        quest,
                        debate,
                        round_idx=round_idx,
                        round_proposals=[t for t in round_prop_turns if not t.get("error")],
                        memories=memories,
                        candidates=candidates,
                    )
                    ex_rec = self._invoke_debate_seat(quest_id, examiner, ex_prompt, role="reviewer", cancel_event=cancel_event)
                    ex_parsed, ex_pmode = _extract_json_block(ex_rec.get("text") or "")
                    ex_turn = {
                        "turn_id": _id("dtrn"),
                        "round_index": round_idx,
                        "phase": "cross_examine",
                        "speaker_label": f"红队质询 · {examiner['label']}",
                        "route_id": ex_rec["route_id"],
                        "route_label": ex_rec["route_label"],
                        "requested_model": ex_rec.get("requested_model"),
                        "actual_model": ex_rec.get("actual_model") or ex_rec.get("actual_model_display"),
                        "reasoning_effort": ex_rec.get("reasoning_effort") or examiner.get("reasoning_effort"),
                        "reasoning_effort_label": ex_rec.get("reasoning_effort_label") or examiner.get("reasoning_effort_label"),
                        "elapsed_seconds": ex_rec.get("elapsed_seconds") or 0.0,
                        "cost_usd": ex_rec.get("cost_usd") or 0.0,
                        "parse_mode": ex_pmode,
                        "summary": str(ex_parsed.get("critique_summary") or ex_rec.get("text") or "").strip()[:500],
                        "structured": ex_parsed,
                        "raw_text": str(ex_rec.get("text") or "")[:12000],
                        "created_at": _now(),
                    }
                    debate["turns"].append(ex_turn)
                    round_all_turns.append(ex_turn)
                    debate["model_calls"] += 1
                    debate["total_elapsed_seconds"] = round(
                        float(debate.get("total_elapsed_seconds") or 0.0) + float(ex_turn["elapsed_seconds"]), 2
                    )
                    debate["total_cost_usd"] = round(
                        float(debate.get("total_cost_usd") or 0.0) + float(ex_turn["cost_usd"]), 6
                    )
                    self._save_debate(debate)

                if cancel_event.is_set():
                    break

                # Phase C: Adjudication & Consensus Synthesis
                arbiter = debate.get("arbiter")
                arb_trend = ""
                if arbiter and any(not t.get("error") for t in round_all_turns):
                    debate["progress"] = (
                        f"第 {round_idx}/{max_rounds} 轮 · 终审收束与共识提炼：{arbiter['label']}({arbiter['reasoning_effort_label']})"
                    )
                    debate["active_speaker"] = arbiter["label"]
                    self._save_debate(debate)
                    arb_prompt = _build_arbiter_prompt(
                        quest,
                        debate,
                        round_idx=round_idx,
                        round_turns=round_all_turns,
                        memories=memories,
                        candidates=candidates,
                    )
                    arb_rec = self._invoke_debate_seat(quest_id, arbiter, arb_prompt, role="acceptor", cancel_event=cancel_event)
                    arb_parsed, arb_pmode = _extract_json_block(arb_rec.get("text") or "")
                    arb_turn = {
                        "turn_id": _id("dtrn"),
                        "round_index": round_idx,
                        "phase": "adjudicate",
                        "speaker_label": f"终审仲裁 · {arbiter['label']}",
                        "route_id": arb_rec["route_id"],
                        "route_label": arb_rec["route_label"],
                        "requested_model": arb_rec.get("requested_model"),
                        "actual_model": arb_rec.get("actual_model") or arb_rec.get("actual_model_display"),
                        "reasoning_effort": arb_rec.get("reasoning_effort") or arbiter.get("reasoning_effort"),
                        "reasoning_effort_label": arb_rec.get("reasoning_effort_label") or arbiter.get("reasoning_effort_label"),
                        "elapsed_seconds": arb_rec.get("elapsed_seconds") or 0.0,
                        "cost_usd": arb_rec.get("cost_usd") or 0.0,
                        "parse_mode": arb_pmode,
                        "summary": str(arb_parsed.get("round_summary") or arb_rec.get("text") or "").strip()[:500],
                        "structured": arb_parsed,
                        "raw_text": str(arb_rec.get("text") or "")[:12000],
                        "created_at": _now(),
                    }
                    debate["turns"].append(arb_turn)
                    debate["model_calls"] += 1
                    debate["total_elapsed_seconds"] = round(
                        float(debate.get("total_elapsed_seconds") or 0.0) + float(arb_turn["elapsed_seconds"]), 2
                    )
                    debate["total_cost_usd"] = round(
                        float(debate.get("total_cost_usd") or 0.0) + float(arb_turn["cost_usd"]), 6
                    )
                    if isinstance(arb_parsed.get("consensus_points"), list):
                        debate["latest_consensus"] = arb_parsed["consensus_points"]
                    if isinstance(arb_parsed.get("open_disputes"), list):
                        debate["latest_disputes"] = arb_parsed["open_disputes"]
                    if isinstance(arb_parsed.get("owner_decision_prompts"), list):
                        debate["latest_owner_prompts"] = arb_parsed["owner_decision_prompts"]
                    arb_trend = str(arb_parsed.get("verdict_trend") or "")
                    self._save_debate(debate)

                debate["completed_rounds"] = round_idx
                rounds_run_this_burst += 1
                self._save_debate(debate)

                if debate.get("stop_on_go") and (go_hit_this_round or arb_trend == "go_achieved"):
                    debate["status"] = "completed"
                    debate["active_speaker"] = None
                    debate["stop_reason"] = f"第 {round_idx} 轮已产出通过硬约束的 GO 方案，自动收官"
                    debate["progress"] = debate["stop_reason"]
                    debate["finished_at"] = _now()
                    self._save_debate(debate)
                    return

                if round_idx < max_rounds and pause_every > 0 and (rounds_run_this_burst % pause_every == 0):
                    debate["status"] = "paused_for_owner"
                    debate["active_speaker"] = None
                    debate["progress"] = (
                        f"第 {round_idx}/{max_rounds} 轮研讨已完成，已停靠等待课题主人审阅共识与分歧（可插话纠偏并续跑第 {round_idx + 1} 轮）。"
                    )
                    self._save_debate(debate)
                    return

            # Loop ended normally or via cancel/pause
            if cancel_event.is_set():
                with _DEBATE_LOCK:
                    pause_only = _ACTIVE_DEBATE_PAUSE_ONLY.get(debate_id, True)
                debate["status"] = "paused" if pause_only else "cancelled"
                debate["active_speaker"] = None
                debate["stop_reason"] = "用户暂停并保存断点" if pause_only else "用户手动终止"
                debate["progress"] = debate["stop_reason"]
                if not pause_only:
                    debate["finished_at"] = _now()
            else:
                debate["status"] = "completed"
                debate["active_speaker"] = None
                debate["stop_reason"] = f"已完成全部 {debate['completed_rounds']} 轮内部委员会研讨"
                debate["progress"] = debate["stop_reason"]
                debate["finished_at"] = _now()
            self._save_debate(debate)
        except Exception as exc:
            try:
                debate = self.get_debate(debate_id)
                debate["status"] = "failed"
                debate["active_speaker"] = None
                debate["error"] = str(exc)[:800]
                debate["progress"] = f"研讨中断：{str(exc)[:180]}"
                self._save_debate(debate)
            except Exception:
                pass
        finally:
            with _DEBATE_LOCK:
                _ACTIVE_DEBATE_CANCEL.pop(debate_id, None)
                _ACTIVE_DEBATE_PAUSE_ONLY.pop(debate_id, None)
