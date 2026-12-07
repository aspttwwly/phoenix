"""Phoenix <-> External Scientific Platforms Bidirectional Exchange Protocol (`phoenix-research-exchange/v1`).

Designed for seamless node-level cross-verification between:
- Forward scientific reasoning platforms (e.g., Alibaba Bermuda `shared/` & Reports, Gemini/Antigravity, DeepSeek)
- Phoenix Inverse Design Crucible (frozen hard constraints, deterministic domain verifiers, G1-G7 gates, JEV sentinel)

Supports:
1. Outbound `REVERSE_DIAGNOSIS_OUT` packets (dual-format: self-contained Markdown with YAML frontmatter
   ready to drop directly into Bermuda `shared/`, plus canonical SHA-256 machine-readable JSON).
2. Inbound `FORWARD_DERIVATION_IN` parsing (Bermuda Markdown status reports, YAML/JSON frontmatter,
   embedded JSON `spec` code blocks, or pure exchange JSON), with preview + optional auto-candidate
   creation and deterministic domain verification.
3. 4-State Cross-Verification Ledger (`CONFIRMED`, `THEORY_FALSIFIED`, `EMPIRICAL_UNEXPLAINED`,
   `DEFINITION_DRIFT`, plus `PENDING_VERIFICATION`).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from .math_engine import audit_equations_against_contract, extract_latex_equations

EXCHANGE_SCHEMA = "phoenix-research-exchange/v1"

VALID_VERDICT_STATES = {
    "CONFIRMED",
    "THEORY_FALSIFIED",
    "EMPIRICAL_UNEXPLAINED",
    "DEFINITION_DRIFT",
    "PENDING_VERIFICATION",
}

VERDICT_LABELS: dict[str, str] = {
    "CONFIRMED": "双证一致（正向推导与逆向实证吻合）",
    "THEORY_FALSIFIED": "理论未过实证（现实硬边界证伪）",
    "EMPIRICAL_UNEXPLAINED": "经验缺机理（实证有效但缺理论解释）",
    "DEFINITION_DRIFT": "口径或前提漂移（需人工仲裁）",
    "PENDING_VERIFICATION": "待逆向实证（已挂接画布节点）",
}

EXCHANGE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS studio_exchange_checkpoints(
 checkpoint_id TEXT PRIMARY KEY,
 quest_id TEXT NOT NULL,
 candidate_id TEXT,
 direction TEXT NOT NULL,
 source_platform TEXT NOT NULL,
 target_platform TEXT NOT NULL,
 verdict_state TEXT NOT NULL,
 parent_checkpoint_id TEXT,
 content_sha256 TEXT NOT NULL,
 created_at TEXT NOT NULL,
 data_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS studio_exchange_quest ON studio_exchange_checkpoints(quest_id, created_at DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def ensure_exchange_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(EXCHANGE_SCHEMA_SQL)


def _compact(text: Any, limit: int = 320) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _format_candidate_metrics_md(cand: dict[str, Any], pipe_item: dict[str, Any] | None = None) -> list[str]:
    ev = cand.get("evaluation") or {}
    m = ev.get("metrics") or {}
    lines = [
        f"- **节点标识**：`{cand.get('candidate_id')}` · **{cand.get('name')}**",
        f"- **Phoenix 判定**：`{cand.get('verdict') or 'PENDING'}`（综合分 `{cand.get('score')}`）",
    ]
    if m:
        parts = []
        if m.get("sharpe") is not None:
            parts.append(f"Sharpe `{m.get('sharpe')}`")
        if m.get("cagr_pct") is not None:
            parts.append(f"CAGR `{m.get('cagr_pct')}%`")
        if m.get("max_drawdown") is not None:
            dd = float(m.get("max_drawdown") or 0.0)
            parts.append(f"MaxDD `{(dd * 100.0 if dd <= 1.0 else dd):.1f}%`")
        if m.get("net_pnl_1x") is not None or m.get("net_pnl") is not None:
            parts.append(f"1.0x/1.5x 净利 `{m.get('net_pnl_1x', '—')}` / `{m.get('net_pnl', '—')}`")
        if m.get("closed_trades") is not None:
            parts.append(f"平仓 `{m.get('closed_trades')}` 笔")
        if not parts:
            # Non-quant domain metrics (physics / network / custom)
            for k, v in list(m.items())[:6]:
                if isinstance(v, (int, float, str, bool)):
                    parts.append(f"{k}=`{v}`")
        if parts:
            lines.append("- **实测核心指标**：" + " · ".join(parts))
    if ev.get("failure_reasons"):
        lines.append("- **未达标项 / 证伪原因**：" + "；".join(str(x) for x in ev["failure_reasons"][:5]))
    if pipe_item:
        grad = pipe_item.get("graduation") or {}
        decay = pipe_item.get("decay") or {}
        if grad.get("status"):
            lines.append(f"- **6+1 联锁状态**：`{grad.get('status')}`（{grad.get('verdict_label') or ''}）")
        if pipe_item.get("stage3_blind"):
            s3 = pipe_item["stage3_blind"]
            lines.append(
                f"- **阶段 3 封存池唯一一次盲测**：`{pipe_item.get('lifecycle_stage')}` · "
                f"Sharpe `{s3.get('sharpe')}` · CAGR `{s3.get('cagr_pct')}%` · DD `{round(float(s3.get('max_drawdown') or 0)*100, 1)}%` · "
                f"衰减原因：{'；'.join(decay.get('rejection_reasons') or ['通过'])}"
            )
    if cand.get("hypothesis"):
        lines.append(f"- **原假设**：{_compact(cand.get('hypothesis'), 420)}")
    if cand.get("mechanism"):
        lines.append(f"- **实现机理**：{_compact(cand.get('mechanism'), 420)}")
    if cand.get("failure_conditions"):
        lines.append(f"- **预设失效边界**：{_compact(cand.get('failure_conditions'), 320)}")
    return lines


def build_exchange_export_packet(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    candidates: list[dict[str, Any]],
    memories: list[dict[str, Any]],
    factory_overview: dict[str, Any] | None = None,
    candidate_id: str | None = None,
    target_platform: str = "alibaba_bermuda_shared",
    include_pitfalls: bool = True,
    include_consensus: bool = True,
    custom_question: str = "",
    stop_directives: str = "",
    day_number: int | None = None,
    persist: bool = True,
    actor: str = "local_owner",
) -> dict[str, Any]:
    """Generate a dual-format (Markdown + JSON) Research Exchange Packet ready for Bermuda `shared/` or any external model."""
    ensure_exchange_schema(conn)
    qid = quest["quest_id"]
    now = _now()
    checkpoint_id = _id("xcp")
    target = str(target_platform or "alibaba_bermuda_shared").strip()[:64]
    existing_ledger = list_exchange_checkpoints(conn, qid, limit=80)
    relay_before = compute_daily_relay_summary(conn, qid, checkpoints=existing_ledger)
    eff_day = max(1, int(day_number)) if day_number is not None else max(1, int(relay_before.get("current_day") or 1))

    target_cand = None
    if candidate_id:
        target_cand = next((c for c in candidates if c.get("candidate_id") == candidate_id), None)
    if target_cand is None and candidates:
        target_cand = sorted(candidates, key=lambda c: float(c.get("score") or 0.0), reverse=True)[0]

    is_strategy = quest.get("domain") == "strategy"
    pipe_items = (((factory_overview or {}).get("pipeline") or {}).get("items") or []) if is_strategy else []
    pipe_item = (
        next((x for x in pipe_items if x.get("candidate_id") == (target_cand or {}).get("candidate_id")), None)
        if target_cand
        else None
    )
    raw_baselines = (factory_overview or {}).get("production_baselines") or (factory_overview or {}).get("baselines") or []
    # Strict domain isolation: never leak quant production baselines into non-strategy research projects
    active_baselines = [b for b in raw_baselines if b.get("enabled")] if is_strategy else []

    pitfalls = [m for m in memories if m.get("kind") == "failure"][:8] if include_pitfalls else []
    confirmed_mems = [m for m in memories if m.get("kind") in {"success", "finding", "knowledge_card"}][:6] if include_consensus else []

    default_questions = [
        "请从第一性原理（数学 / 统计 / 物理机理）剖析当前节点的实证表现或证伪根因。",
        "在不违背上述任何一条不可妥协硬边界的前提下，提出 1~2 个低自由度结构修正猜想及其可证伪检验条件。",
        "若涉及可执行参数调整，请在回复末尾附带标准 ```json ... ``` 代码块（含 name、hypothesis、mechanism、failure_conditions 与 spec），以便直接导回 Phoenix 自动验真。",
    ]
    questions = ([custom_question.strip()] + default_questions) if custom_question.strip() else default_questions

    # Gather equations from focus node prose, quest text, and latest inbound checkpoints, then audit with SymPy
    eq_corpus = "\n".join(
        [
            str(quest.get("objective") or ""),
            "\n".join(quest.get("hard_constraints") or []),
            str((target_cand or {}).get("hypothesis") or ""),
            str((target_cand or {}).get("mechanism") or ""),
            str(custom_question or ""),
        ]
    )
    local_eqs = extract_latex_equations(eq_corpus, source="phoenix_export")
    merged_eqs: list[dict[str, Any]] = []
    seen_eq: set[str] = set()
    for eq in (relay_before.get("latest_equations") or []) + local_eqs:
        k = re.sub(r"\s+", "", str(eq.get("latex") or ""))
        if k and k not in seen_eq:
            seen_eq.add(k)
            merged_eqs.append(eq)
    math_audit = audit_equations_against_contract(
        merged_eqs[:25],
        contract=quest,
        candidate_spec=(target_cand or {}).get("spec"),
    )
    audited_equations = math_audit["equations"]
    daily_diff = relay_before.get("latest_diff") or {}

    json_packet: dict[str, Any] = {
        "schema": EXCHANGE_SCHEMA,
        "checkpoint_id": checkpoint_id,
        "day_number": eff_day,
        "direction": "REVERSE_DIAGNOSIS_OUT",
        "source_platform": "phoenix_research_studio",
        "target_platform": target,
        "exported_at": now,
        "project": {
            "quest_id": qid,
            "title": quest.get("title"),
            "domain": quest.get("domain"),
            "verifier_id": quest.get("verifier_id"),
            "status": quest.get("status"),
            "objective": quest.get("objective"),
            "hard_constraints": quest.get("hard_constraints") or [],
            "acceptance_criteria": quest.get("acceptance_criteria") or [],
            "spec_schema_hint": quest.get("spec_schema_hint") or {},
        },
        "quest": {
            "quest_id": qid,
            "title": quest.get("title"),
            "domain": quest.get("domain"),
            "verifier_id": quest.get("verifier_id"),
            "status": quest.get("status"),
        },
        "hard_invariants": {
            "objective": quest.get("objective"),
            "hard_constraints": quest.get("hard_constraints") or [],
            "acceptance_criteria": quest.get("acceptance_criteria") or [],
        },
        "active_baselines": [
            {
                "strategy_uid": b.get("strategy_uid"),
                "name": b.get("name"),
                "style_scope": b.get("style_scope"),
                "sharpe": b.get("sharpe"),
                "cagr_pct": b.get("cagr_pct"),
                "max_drawdown": b.get("max_drawdown"),
            }
            for b in active_baselines[:6]
        ],
        "focus_node": (
            {
                "candidate_id": target_cand.get("candidate_id"),
                "name": target_cand.get("name"),
                "verdict": target_cand.get("verdict"),
                "score": target_cand.get("score"),
                "hypothesis": target_cand.get("hypothesis"),
                "mechanism": target_cand.get("mechanism"),
                "failure_conditions": target_cand.get("failure_conditions"),
                "spec": target_cand.get("spec") or {},
                "metrics": (target_cand.get("evaluation") or {}).get("metrics") or {},
                "evaluation": target_cand.get("evaluation") or {},
                "failure_reasons": (target_cand.get("evaluation") or {}).get("failure_reasons") or [],
                "graduation_status": ((pipe_item or {}).get("graduation") or {}).get("status"),
                "lifecycle_stage": (pipe_item or {}).get("lifecycle_stage"),
                "stage3_blind": (pipe_item or {}).get("stage3_blind"),
            }
            if target_cand
            else None
        ),
        "equations": audited_equations,
        "daily_diff": daily_diff,
        "confirmed_consensus": [
            {"title": m.get("title"), "summary": _compact(m.get("summary") or m.get("conclusion"), 220)}
            for m in confirmed_mems
        ],
        "falsified_pitfalls": [
            {"title": m.get("title"), "summary": _compact(m.get("summary") or m.get("conclusion"), 220)}
            for m in pitfalls
        ],
        "questions_for_forward_platform": questions,
    }
    content_sha = _sha256_obj(json_packet)
    json_packet["content_sha256"] = content_sha

    # Build human + swarm readable Markdown briefing (ready to drop into Bermuda `shared/`)
    md_lines = [
        "---",
        f"schema: {EXCHANGE_SCHEMA}",
        f"checkpoint_id: {checkpoint_id}",
        f"day_number: {eff_day}",
        "direction: REVERSE_DIAGNOSIS_OUT",
        "source_platform: phoenix_research_studio",
        f"target_platform: {target}",
        f"quest_id: {qid}",
        f"domain: {quest.get('domain') or 'general'}",
        f"verifier_id: {quest.get('verifier_id') or ''}",
        f"focus_candidate_id: {(target_cand or {}).get('candidate_id') or ''}",
        f"content_sha256: {content_sha}",
        f"exported_at: {now}",
        "---",
        "",
        f"# Phoenix 日频逆向诊断与校正简报（Day {eff_day} → Day {eff_day + 1}）· {quest.get('title')}",
        "",
        "> 使用说明：可将本 `.md` 文件直接上传至 **阿里百慕大 `文件 → shared/` 目录**（全蜂群智能体立即可见），或直接粘贴给任意正向科研模型。对方输出推导结论后，可在 Phoenix「跨平台互证」页一键导回并自动挂接原节点。",
        "",
        "## 1. 研究目标与不可妥协硬边界（Hard Invariants）",
        f"- **项目领域 / 验真引擎**：`{quest.get('domain')}` / `{quest.get('verifier_id')}`",
        f"- **核心目标**：{quest.get('objective') or '—'}",
    ]
    for hc in (quest.get("hard_constraints") or []):
        md_lines.append(f"- **硬约束**：{hc}")
    for ac in (quest.get("acceptance_criteria") or [])[:6]:
        md_lines.append(f"- **验收红线**：{ac}")

    if active_baselines:
        md_lines.extend(["", "## 2. 当前在役基线红线（须正面超越或实现低相关增厚）"])
        for b in active_baselines[:5]:
            dd = b.get("max_drawdown")
            dd_str = f"{float(dd)*100:.1f}%" if isinstance(dd, (int, float)) else "—"
            md_lines.append(
                f"- `{b.get('strategy_uid')}` **{b.get('name')}** ({b.get('style_scope')}): "
                f"Sharpe `{b.get('sharpe')}` · CAGR `{b.get('cagr_pct')}%` · MaxDD `{dd_str}`"
            )

    if target_cand:
        md_lines.extend(["", "## 3. 焦点节点实证与证伪证据"])
        md_lines.extend(_format_candidate_metrics_md(target_cand, pipe_item))
        if target_cand.get("spec"):
            md_lines.extend(
                [
                    "",
                    "### 当前可执行 Spec",
                    "```json",
                    json.dumps(target_cand["spec"], ensure_ascii=False, indent=2),
                    "```",
                ]
            )

    if confirmed_mems:
        md_lines.extend(["", "## 4. 已证实共识机理（可复用前提）"])
        for m in confirmed_mems:
            md_lines.append(f"- **[已证实] {m.get('title')}**：{_compact(m.get('summary') or m.get('conclusion'), 240)}")

    if pitfalls:
        md_lines.extend(["", "## 5. 已证伪避坑红线（请勿重复踩坑）"])
        for m in pitfalls:
            md_lines.append(f"- **[已证伪] {m.get('title')}**：{_compact(m.get('summary') or m.get('conclusion'), 240)}")

    if audited_equations:
        md_lines.extend(["", "## 5.5 核心数学表达式与符号口径审计（SymPy）"])
        for idx, eq in enumerate(audited_equations[:12], 1):
            ver = eq.get("verification") or {}
            md_lines.append(f"\n**公式 ({idx})** [`{ver.get('status', 'SYMBOLIC_ONLY')}`]")
            md_lines.append(f"$$\n{eq.get('latex', '')}\n$$")
            md_lines.append(f"- 识别变量：`{', '.join(eq.get('variables') or []) or '—'}` · {ver.get('detail') or eq.get('parse_note', '')}")

    if daily_diff and (daily_diff.get("summary") or daily_diff.get("drift_alerts")):
        md_lines.extend(["", f"## 5.6 跨日差分（Day {max(1, eff_day - 1)} → Day {eff_day}）"])
        if daily_diff.get("summary"):
            md_lines.append(f"- {daily_diff['summary']}")
        for alert in (daily_diff.get("drift_alerts") or [])[:5]:
            md_lines.append(f"- **[符号口径漂移]** {alert.get('message', '')}")

    if str(stop_directives or "").strip():
        md_lines.extend(["", f"## 5.7 明日（Day {eff_day + 1}）STOP 剪枝令（暂停低收益分支）"])
        for ln in [x.strip() for x in str(stop_directives).splitlines() if x.strip()]:
            md_lines.append(f"- **[STOP]** {ln}")

    md_lines.extend(["", f"## 6. 明日（Day {eff_day + 1}）请求百慕大 / 正向平台优先求解的问题"])
    for idx, q_txt in enumerate(questions, 1):
        md_lines.append(f"{idx}. {q_txt}")

    if quest.get("spec_schema_hint"):
        md_lines.extend(
            [
                "",
                "## 7. 回传 Phoenix 自动验真的 Spec 字段约定（可选）",
                "```json",
                json.dumps(quest["spec_schema_hint"], ensure_ascii=False, indent=2),
                "```",
            ]
        )

    markdown = "\n".join(md_lines) + "\n"
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str((target_cand or {}).get("candidate_id") or qid))[:36]
    filename_md = f"phoenix_to_bermuda_{slug}.md"
    filename_json = f"phoenix_exchange_{slug}.json"

    # Build concise Token-Saving Steering Prompt ready to paste directly into Bermuda's bottom chat box
    withered_cands = [c for c in candidates if str(c.get("verdict") or "").upper() in {"NO_EFFECT", "FAIL_CLOSED"}][:4]
    short_lines = [
        f"【Phoenix → 百慕大 Day {eff_day + 1} 定向引导单（Token 节流版）】",
        f"项目：{quest.get('title')}",
        "",
    ]
    clean_stop = str(stop_directives or "").strip()
    if clean_stop:
        short_lines.append("1. 【STOP 剪枝令（请立即暂停低收益分支，省出额度）】")
        for ln in [x.strip() for x in clean_stop.splitlines() if x.strip()][:5]:
            short_lines.append(f"   - {ln}")
        short_lines.append("")
    short_lines.append(f"2. 【TARGET 明日（Day {eff_day + 1}）优先攻坚靶点】")
    if custom_question.strip():
        for ln in [x.strip() for x in custom_question.splitlines() if x.strip()][:6]:
            short_lines.append(f"   - {ln}")
    else:
        short_lines.append(f"   - 聚焦终极目标：{_compact(quest.get('objective'), 180)}")
    if quest.get("hard_constraints"):
        short_lines.append("   - 不可妥协硬红线：" + "；".join(_compact(hc, 64) for hc in (quest.get("hard_constraints") or [])[:4]))
    short_lines.append("")
    if withered_cands or pitfalls:
        short_lines.append("3. 【已证伪/已剪枝避坑红线（勿重复踩坑）】")
        for wc in withered_cands[:3]:
            short_lines.append(f"   - ✕ {wc.get('name')}：{_compact((wc.get('evaluation') or {}).get('summary') or wc.get('failure_conditions'), 90)}")
        for pf in pitfalls[:2]:
            short_lines.append(f"   - ✕ {pf.get('title')}：{_compact(pf.get('summary') or pf.get('conclusion'), 90)}")
        short_lines.append("")
    short_lines.extend(
        [
            "4. 【收敛与交付要求】",
            "   - 请将核心结论与边界条件沉淀至【共识池】，避免无休止新开子分支；",
            "   - 若涉及真实物理/工程参数可行域，请在末尾附标准 ```json ... ```（含 name、hypothesis、failure_conditions 与量化 spec）便于导回 Phoenix 自动验真；",
            f"   - 完整背景、公式与约束档案见已上传的 `shared/{filename_md}`。",
        ]
    )
    bermuda_short_prompt = "\n".join(short_lines)
    json_packet["bermuda_short_prompt"] = bermuda_short_prompt
    if clean_stop:
        json_packet["stop_directives"] = clean_stop

    record = {
        "checkpoint_id": checkpoint_id,
        "day_number": eff_day,
        "quest_id": qid,
        "candidate_id": (target_cand or {}).get("candidate_id") or "",
        "candidate_name": (target_cand or {}).get("name") or "",
        "direction": "REVERSE_DIAGNOSIS_OUT",
        "source_platform": "phoenix_research_studio",
        "target_platform": target,
        "verdict_state": "PENDING_VERIFICATION",
        "verdict_label": VERDICT_LABELS["PENDING_VERIFICATION"],
        "parent_checkpoint_id": "",
        "title": f"Day {eff_day} 导出诊断与次日校正简报 · {(target_cand or {}).get('name') or quest.get('title')}",
        "summary": _compact(custom_question or ((target_cand or {}).get("evaluation") or {}).get("summary") or quest.get("objective"), 280),
        "claims": [],
        "equations": audited_equations[:15],
        "extracted_specs_count": 0,
        "content_sha256": content_sha,
        "filename_md": filename_md,
        "filename_json": filename_json,
        "actor": actor,
        "created_at": now,
        "updated_at": now,
    }
    if persist:
        conn.execute(
            """INSERT INTO studio_exchange_checkpoints(
               checkpoint_id, quest_id, candidate_id, direction, source_platform, target_platform,
               verdict_state, parent_checkpoint_id, content_sha256, created_at, data_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                checkpoint_id,
                qid,
                record["candidate_id"],
                record["direction"],
                record["source_platform"],
                record["target_platform"],
                record["verdict_state"],
                record["parent_checkpoint_id"],
                content_sha,
                now,
                json.dumps(record, ensure_ascii=False),
            ),
        )

    return {
        "checkpoint": record,
        "day_number": eff_day,
        "markdown": markdown,
        "bermuda_short_prompt": bermuda_short_prompt,
        "json_packet": json_packet,
        "equations": audited_equations,
        "daily_diff": daily_diff,
        "ledger": [record, *existing_ledger[:50]] if persist else existing_ledger[:50],
        "filename_md": filename_md,
        "filename_json": filename_json,
        "content_sha256": content_sha,
    }


def _extract_frontmatter(text: str) -> tuple[dict[str, str], str]:
    clean = text.lstrip("\ufeff")
    if not clean.startswith("---"):
        return {}, clean
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", clean, flags=re.DOTALL)
    if not m:
        return {}, clean
    fm: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip().lower()] = v.strip().strip('"').strip("'")
    return fm, clean[m.end() :]


def _extract_json_blocks(text: str) -> list[Any]:
    blocks: list[Any] = []
    # 1. Whole-document JSON
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            blocks.append(json.loads(stripped))
            return blocks
        except ValueError:
            pass
    # 2. Fenced ```json ... ``` blocks
    for m in re.finditer(r"```(?:json)?\s*\r?\n(.*?)\r?\n```", text, flags=re.DOTALL | re.IGNORECASE):
        chunk = m.group(1).strip()
        if not chunk or not chunk.startswith(("{", "[")):
            continue
        try:
            blocks.append(json.loads(chunk))
        except ValueError:
            continue
    return blocks


def extract_bermuda_consensus_and_signals(
    body: str,
    consensus_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse structured Bermuda consensus cards + high-signal markers from N1/N2/N3 notes.md."""
    parsed_cards: list[dict[str, Any]] = []
    for idx, raw_card in enumerate(consensus_items or [], 1):
        if not isinstance(raw_card, dict):
            continue
        text = str(raw_card.get("text") or "").strip()
        if not text:
            continue
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        tag = str(raw_card.get("tag") or f"#{idx}").strip()[:24]
        title = str(raw_card.get("title") or (lines[0][:96] if lines else f"共识条目 {tag}")).strip()[:120]
        trunk_label = str(raw_card.get("trunk_label") or "百慕大共识主干").strip()[:80]
        round_index = max(1, int(raw_card.get("round_index") or 1))
        status_hint = str(raw_card.get("status_hint") or "auto").strip().upper()
        reopen_condition = str(raw_card.get("reopen_condition") or "").strip()[:800]
        parent_candidate_id = str(raw_card.get("parent_candidate_id") or "").strip()[:80]

        # Extract "关键假设" & "卡点/边界" blocks from Bermuda consensus card format
        assumptions: list[str] = []
        blockers: list[str] = []
        in_assump = False
        for ln in lines[1:]:
            if re.match(r"^(?:##\s*)?关键假设", ln):
                in_assump = True
                continue
            if re.match(r"^(?:1\.|推导|文献|数值|引用|严格性层级)", ln):
                in_assump = False
            if in_assump and len(ln) >= 4:
                assumptions.append(_compact(ln, 180))
            if any(k in ln for k in ("卡点", "未证明", "开放", "死路", "dead_end", "证死", "不成立", "退化")):
                blockers.append(_compact(ln, 220))

        # Auto-infer living vs withered vs reopened status when status_hint == AUTO
        inferred = status_hint
        if inferred in {"", "AUTO"}:
            head_txt = f"{title} {text[:360]}"
            if any(k in head_txt for k in ("复活", "重激活", "重新激活")) or reopen_condition:
                inferred = "GO"
            elif any(k in head_txt for k in ("dead_end", "死路", "证死", "证伪", "已撤回", "永不使", "不可行")):
                inferred = "NO_EFFECT"
            elif any(k in head_txt for k in ("严格优于", "已验证", "proved", "确证", "定理", "上界", "增益")):
                inferred = "GO"
            else:
                inferred = "PENDING"
        elif inferred == "REOPEN":
            inferred = "GO"

        eqs = extract_latex_equations(text, source=f"bermuda_consensus:{tag}")
        parsed_cards.append(
            {
                "tag": tag,
                "title": title,
                "trunk_label": trunk_label,
                "round_index": round_index,
                "verdict_hint": inferred,
                "is_reopen": status_hint == "REOPEN" or bool(reopen_condition) or ("复活" in title),
                "reopen_condition": reopen_condition,
                "parent_candidate_id": parent_candidate_id,
                "summary": _compact(text, 420),
                "assumptions": assumptions[:8],
                "blockers": blockers[:5],
                "equations_count": len(eqs),
                "raw_text": text,
            }
        )

    # Lightweight signal scan for Bermuda N1/N2/N3 notes.md files
    dead_ends: list[str] = []
    conflicts: list[str] = []
    missing_params: list[str] = []
    for ln in body.splitlines():
        s = ln.strip()
        if not s:
            continue
        if any(k in s for k in ("dead_end", "证死", "已撤回", "死路")):
            dead_ends.append(_compact(re.sub(r"^[-*•\s]+", "", s), 180))
        if any(k in s for k in ("核心分歧", "承重分歧", "冲突点", "裁决中")):
            conflicts.append(_compact(re.sub(r"^[-*•\s]+", "", s), 180))
        if re.match(r"^[①②③④⑤]", s):
            missing_params.append(_compact(s, 180))

    return {
        "consensus_cards": parsed_cards,
        "dead_ends": dead_ends[:8],
        "conflicts": conflicts[:6],
        "missing_params": missing_params[:6],
    }


def parse_external_derivation(
    raw_text: str,
    *,
    source_platform: str = "alibaba_bermuda",
    filename: str = "",
    extra_equations: list[dict[str, Any]] | None = None,
    tables: list[dict[str, Any]] | None = None,
    extra_proposals: list[dict[str, Any]] | None = None,
    consensus_items: list[dict[str, Any]] | None = None,
    quest_contract: dict[str, Any] | None = None,
    prev_equations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse an inbound Bermuda Markdown report, YAML frontmatter, or JSON exchange payload."""
    clean_text = str(raw_text or "").lstrip("\ufeff").strip()
    if not clean_text:
        raise ValueError("导入内容为空，请粘贴外部科研平台推导文本或上传 .md/.json 文件。")

    fm, body = _extract_frontmatter(clean_text)
    json_blocks = _extract_json_blocks(body)

    detected_platform = fm.get("source_platform") or source_platform or "alibaba_bermuda"
    parent_cp = fm.get("parent_checkpoint_id") or fm.get("checkpoint_id") or ""
    parent_cand = fm.get("focus_candidate_id") or fm.get("parent_candidate_id") or ""

    # Title extraction
    title = fm.get("title") or ""
    if not title:
        for line in body.splitlines():
            s = line.strip()
            if s.startswith("#"):
                title = re.sub(r"^#+\s*", "", s).strip()[:120]
                break
    if not title:
        title = (filename.rsplit(".", 1)[0] if filename else "") or _compact(body, 64) or "外部正向推导回传"

    # Claims / key bullets extraction
    claims: list[str] = []
    risk_notes: list[str] = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("```"):
            continue
        if re.match(r"^([-*•]|\d+[.)])\s+", s):
            item = re.sub(r"^([-*•]|\d+[.)])\s+", "", s).strip()
            if len(item) >= 8:
                if any(k in item for k in ("风险", "瓶颈", "失效", "证伪", "不可达", "限制", "前提", "未证明")):
                    risk_notes.append(_compact(item, 240))
                else:
                    claims.append(_compact(item, 240))

    # Extract executable candidate proposals / specs from JSON blocks
    extracted_proposals: list[dict[str, Any]] = []
    for blk in json_blocks:
        items = blk if isinstance(blk, list) else [blk]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            if obj.get("schema") == EXCHANGE_SCHEMA:
                detected_platform = str(obj.get("source_platform") or detected_platform)
                parent_cp = str(obj.get("parent_checkpoint_id") or obj.get("checkpoint_id") or parent_cp)
                if isinstance(obj.get("claims"), list):
                    for c in obj["claims"]:
                        if str(c).strip():
                            claims.append(_compact(c, 240))
                if isinstance(obj.get("proposals"), list):
                    for pr in obj["proposals"]:
                        if isinstance(pr, dict) and isinstance(pr.get("spec"), dict):
                            extracted_proposals.append(pr)
                elif isinstance(obj.get("focus_node"), dict) and isinstance(obj["focus_node"].get("spec"), dict):
                    extracted_proposals.append(obj["focus_node"])
                continue
            if isinstance(obj.get("spec"), dict) and obj["spec"]:
                extracted_proposals.append(
                    {
                        "name": str(obj.get("name") or obj.get("title") or title)[:90],
                        "cross_domain_lens": str(obj.get("cross_domain_lens") or f"外部正向推导 ({detected_platform})")[:90],
                        "hypothesis": str(obj.get("hypothesis") or (claims[0] if claims else _compact(body, 280)))[:600],
                        "mechanism": str(obj.get("mechanism") or "; ".join(claims[:3]) or _compact(body, 400))[:800],
                        "failure_conditions": str(obj.get("failure_conditions") or "; ".join(risk_notes[:2]) or "须通过 Phoenix 领域验真与红线校验")[:400],
                        "spec": obj["spec"],
                    }
                )
            elif obj and not any(k in obj for k in ("schema", "checkpoint_id", "project", "questions_for_forward_platform")):
                # Bare parameter spec dict (e.g. {"w_mom": ..., "dd_smooth_span": ...} or physics params)
                scalar_vals = sum(1 for v in obj.values() if isinstance(v, (int, float, bool, str, list, type(None))))
                if scalar_vals >= 2 and scalar_vals == len(obj):
                    extracted_proposals.append(
                        {
                            "name": f"{title[:56]} · 推导方案",
                            "cross_domain_lens": f"外部正向推导 ({detected_platform})",
                            "hypothesis": (claims[0] if claims else _compact(body, 280)),
                            "mechanism": "; ".join(claims[:3]) or _compact(body, 400),
                            "failure_conditions": "; ".join(risk_notes[:2]) or "须通过 Phoenix 硬约束与样本外验真",
                            "spec": obj,
                        }
                    )

    # Deduplicate claims preserving order
    seen_c: set[str] = set()
    uniq_claims: list[str] = []
    for c in claims:
        if c not in seen_c:
            seen_c.add(c)
            uniq_claims.append(c)

    # Plain summary text (strip fenced json blocks)
    prose = re.sub(r"```.*?```", "", body, flags=re.DOTALL).strip()
    summary = _compact(prose, 480)

    # Merge table-inferred proposals if any
    for ep in extra_proposals or []:
        if isinstance(ep, dict) and isinstance(ep.get("spec"), dict) and ep["spec"]:
            extracted_proposals.append(ep)

    # Extract & SymPy-audit mathematical expressions
    text_eqs = extract_latex_equations(body, source=f"inbound:{detected_platform}")
    merged_eqs: list[dict[str, Any]] = []
    seen_eq: set[str] = set()
    for eq in list(extra_equations or []) + text_eqs:
        k = re.sub(r"\s+", "", str(eq.get("latex") or ""))
        if k and k not in seen_eq:
            seen_eq.add(k)
            merged_eqs.append(eq)

    first_spec = extracted_proposals[0].get("spec") if extracted_proposals else None
    math_audit = audit_equations_against_contract(
        merged_eqs[:35],
        contract=quest_contract,
        candidate_spec=first_spec,
        prev_equations=prev_equations,
    )

    bermuda_signals = extract_bermuda_consensus_and_signals(body, consensus_items=consensus_items)
    confidence = "high" if (fm or extracted_proposals or bermuda_signals["consensus_cards"] or len(uniq_claims) >= 2 or math_audit["parsed_count"] >= 1) else "medium"
    return {
        "schema": EXCHANGE_SCHEMA,
        "title": title,
        "source_platform": detected_platform,
        "filename": filename,
        "parent_checkpoint_id": parent_cp,
        "parent_candidate_id": parent_cand,
        "summary": summary,
        "claims": uniq_claims[:12],
        "risk_notes": risk_notes[:8],
        "extracted_proposals": extracted_proposals[:5],
        "bermuda_signals": bermuda_signals,
        "equations": math_audit["equations"],
        "math_audit": {
            "total_equations": math_audit["total_equations"],
            "parsed_count": math_audit["parsed_count"],
            "verified_count": math_audit["verified_count"],
            "counterexamples": math_audit["counterexamples"],
            "drift_alerts": math_audit["drift_alerts"],
            "all_variables": math_audit["all_variables"],
        },
        "tables": (tables or [])[:12],
        "parse_confidence": confidence,
        "content_sha256": hashlib.sha256(clean_text.encode("utf-8")).hexdigest(),
    }


def _infer_verdict_from_candidates(created_candidates: list[dict[str, Any]], requested_state: str = "") -> str:
    req = str(requested_state or "").strip().upper()
    if req in VALID_VERDICT_STATES:
        return req
    if not created_candidates:
        return "PENDING_VERIFICATION"
    verdicts = [str(c.get("verdict") or "").upper() for c in created_candidates]
    if any(v == "GO" for v in verdicts):
        return "CONFIRMED"
    if any(v == "FAIL_CLOSED" for v in verdicts):
        return "DEFINITION_DRIFT"
    if any(v in {"NO_EFFECT", "RE_ESTIMATE"} for v in verdicts):
        return "THEORY_FALSIFIED"
    return "PENDING_VERIFICATION"


def import_exchange_derivation(
    conn: sqlite3.Connection,
    *,
    quest: dict[str, Any],
    raw_text: str,
    source_platform: str = "alibaba_bermuda",
    filename: str = "",
    day_number: int = 1,
    attachments: list[dict[str, Any]] | None = None,
    extra_equations: list[dict[str, Any]] | None = None,
    tables: list[dict[str, Any]] | None = None,
    extra_proposals: list[dict[str, Any]] | None = None,
    parent_candidate_id: str = "",
    parent_checkpoint_id: str = "",
    verdict_state: str = "",
    note: str = "",
    create_candidates_fn: Callable[[list[dict[str, Any]], str], list[dict[str, Any]]] | None = None,
    auto_create_candidate: bool = True,
    actor: str = "local_owner",
) -> dict[str, Any]:
    """Persist an inbound external derivation checkpoint and optionally materialize & verify extracted proposals."""
    ensure_exchange_schema(conn)
    qid = quest["quest_id"]
    eff_day = max(1, int(day_number or 1))
    existing_cps = list_exchange_checkpoints(conn, qid, limit=80)
    prev_eqs: list[dict[str, Any]] = []
    for cp in existing_cps:
        if int(cp.get("day_number") or 1) < eff_day:
            prev_eqs.extend(cp.get("equations") or [])

    parsed = parse_external_derivation(
        raw_text,
        source_platform=source_platform,
        filename=filename,
        extra_equations=extra_equations,
        tables=tables,
        extra_proposals=extra_proposals,
        quest_contract=quest,
        prev_equations=prev_eqs,
    )
    now = _now()
    checkpoint_id = _id("xcp")
    eff_parent_cp = parent_checkpoint_id.strip() or parsed.get("parent_checkpoint_id") or ""
    eff_parent_cand = parent_candidate_id.strip() or parsed.get("parent_candidate_id") or ""

    created_candidates: list[dict[str, Any]] = []
    if auto_create_candidate and create_candidates_fn and parsed["extracted_proposals"]:
        src_lbl = f"外部科研互证 Day {eff_day} · {parsed['source_platform']} ({checkpoint_id[:10]})"
        created_candidates = create_candidates_fn(parsed["extracted_proposals"], src_lbl)

    final_verdict = _infer_verdict_from_candidates(created_candidates, verdict_state)
    # Escalate verdict automatically if symbolic math audit caught drift or counterexamples
    ma = parsed.get("math_audit") or {}
    if not str(verdict_state or "").strip() and final_verdict == "PENDING_VERIFICATION":
        if ma.get("drift_alerts"):
            final_verdict = "DEFINITION_DRIFT"
        elif ma.get("counterexamples"):
            final_verdict = "THEORY_FALSIFIED"
        elif (ma.get("verified_count") or 0) > 0:
            final_verdict = "CONFIRMED"

    linked_cand_id = (
        created_candidates[0].get("candidate_id") if created_candidates else eff_parent_cand
    )
    linked_cand_name = (
        created_candidates[0].get("name") if created_candidates else ""
    )

    record = {
        "checkpoint_id": checkpoint_id,
        "day_number": eff_day,
        "quest_id": qid,
        "candidate_id": linked_cand_id or "",
        "candidate_name": linked_cand_name or "",
        "parent_candidate_id": eff_parent_cand,
        "direction": "FORWARD_DERIVATION_IN",
        "source_platform": parsed["source_platform"],
        "target_platform": "phoenix_research_studio",
        "verdict_state": final_verdict,
        "verdict_label": VERDICT_LABELS.get(final_verdict, final_verdict),
        "parent_checkpoint_id": eff_parent_cp,
        "title": parsed["title"],
        "summary": parsed["summary"],
        "claims": parsed["claims"],
        "risk_notes": parsed["risk_notes"],
        "equations": (parsed.get("equations") or [])[:20],
        "math_audit": ma,
        "tables_count": len(parsed.get("tables") or []),
        "attachments": (attachments or [])[:12],
        "extracted_specs_count": len(parsed["extracted_proposals"]),
        "created_candidate_ids": [c.get("candidate_id") for c in created_candidates if c.get("candidate_id")],
        "created_candidate_verdicts": [
            {"candidate_id": c.get("candidate_id"), "name": c.get("name"), "verdict": c.get("verdict"), "score": c.get("score")}
            for c in created_candidates
        ],
        "note": _compact(note, 500),
        "filename": filename,
        "content_sha256": parsed["content_sha256"],
        "actor": actor,
        "created_at": now,
        "updated_at": now,
    }
    conn.execute(
        """INSERT INTO studio_exchange_checkpoints(
           checkpoint_id, quest_id, candidate_id, direction, source_platform, target_platform,
           verdict_state, parent_checkpoint_id, content_sha256, created_at, data_json
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            checkpoint_id,
            qid,
            record["candidate_id"],
            record["direction"],
            record["source_platform"],
            record["target_platform"],
            record["verdict_state"],
            record["parent_checkpoint_id"],
            record["content_sha256"],
            now,
            json.dumps(record, ensure_ascii=False),
        ),
    )
    return {
        "checkpoint": record,
        "parsed": parsed,
        "created_candidates": created_candidates,
    }


def list_exchange_checkpoints(conn: sqlite3.Connection, quest_id: str, limit: int = 60) -> list[dict[str, Any]]:
    ensure_exchange_schema(conn)
    rows = conn.execute(
        """SELECT data_json FROM studio_exchange_checkpoints
           WHERE quest_id=? ORDER BY created_at DESC LIMIT ?""",
        (quest_id, max(1, min(200, int(limit)))),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for (dj,) in rows:
        try:
            rec = json.loads(dj)
            rec["verdict_label"] = VERDICT_LABELS.get(rec.get("verdict_state", ""), rec.get("verdict_state", ""))
            out.append(rec)
        except ValueError:
            continue
    return out


def update_exchange_verdict(
    conn: sqlite3.Connection,
    checkpoint_id: str,
    *,
    verdict_state: str,
    note: str = "",
    actor: str = "local_owner",
) -> dict[str, Any] | None:
    ensure_exchange_schema(conn)
    vs = str(verdict_state or "").strip().upper()
    if vs not in VALID_VERDICT_STATES:
        raise ValueError(f"不支持的互证状态：{verdict_state}（仅支持 {', '.join(sorted(VALID_VERDICT_STATES))}）")
    row = conn.execute(
        "SELECT data_json FROM studio_exchange_checkpoints WHERE checkpoint_id=?",
        (checkpoint_id,),
    ).fetchone()
    if not row:
        return None
    rec = json.loads(row[0])
    rec["verdict_state"] = vs
    rec["verdict_label"] = VERDICT_LABELS[vs]
    if note is not None and str(note).strip():
        rec["note"] = _compact(note, 500)
    rec["updated_at"] = _now()
    rec["updated_by"] = actor
    conn.execute(
        "UPDATE studio_exchange_checkpoints SET verdict_state=?, data_json=? WHERE checkpoint_id=?",
        (vs, json.dumps(rec, ensure_ascii=False), checkpoint_id),
    )
    return rec


def compute_daily_relay_summary(
    conn: sqlite3.Connection,
    quest_id: str,
    *,
    checkpoints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Group cross-platform exchange checkpoints by Day-N cycle and compute Day-(N-1) -> Day-N delta."""
    cps = checkpoints if checkpoints is not None else list_exchange_checkpoints(conn, quest_id, limit=120)
    by_day: dict[int, list[dict[str, Any]]] = {}
    for cp in cps:
        d = max(1, int(cp.get("day_number") or 1))
        by_day.setdefault(d, []).append(cp)

    day_nums = sorted(by_day.keys())
    current_day = day_nums[-1] if day_nums else 1
    days_out: list[dict[str, Any]] = []
    for d in day_nums:
        items = by_day[d]
        in_items = [x for x in items if x.get("direction") == "FORWARD_DERIVATION_IN"]
        out_items = [x for x in items if x.get("direction") == "REVERSE_DIAGNOSIS_OUT"]
        eqs = [eq for x in items for eq in (x.get("equations") or [])]
        drift_n = sum(len((x.get("math_audit") or {}).get("drift_alerts") or []) for x in in_items)
        days_out.append(
            {
                "day_number": d,
                "inbound_count": len(in_items),
                "outbound_count": len(out_items),
                "confirmed_count": sum(1 for x in items if x.get("verdict_state") == "CONFIRMED"),
                "falsified_count": sum(1 for x in items if x.get("verdict_state") == "THEORY_FALSIFIED"),
                "drift_count": sum(1 for x in items if x.get("verdict_state") == "DEFINITION_DRIFT") + drift_n,
                "equation_count": len(eqs),
                "latest_title": items[0].get("title") if items else "",
                "status": "STEERING_SENT" if out_items else ("VERIFIED_INBOUND" if in_items else "OPEN"),
            }
        )

    # Deduplicated equations from latest day (fallback all days)
    latest_eqs: list[dict[str, Any]] = []
    seen_eq: set[str] = set()
    for cp in (by_day.get(current_day) or []) + cps[:12]:
        for eq in cp.get("equations") or []:
            k = re.sub(r"\s+", "", str(eq.get("latex") or ""))
            if k and k not in seen_eq:
                seen_eq.add(k)
                latest_eqs.append(eq)

    # Compute cross-day diff (current_day vs previous recorded day)
    latest_diff: dict[str, Any] = {"from_day": max(1, current_day - 1), "to_day": current_day, "summary": "", "drift_alerts": [], "new_claims": [], "falsified_items": []}
    if current_day in by_day:
        curr_in = [x for x in by_day[current_day] if x.get("direction") == "FORWARD_DERIVATION_IN"]
        prev_day = day_nums[-2] if len(day_nums) >= 2 else 0
        prev_in = [x for x in by_day.get(prev_day, []) if x.get("direction") == "FORWARD_DERIVATION_IN"] if prev_day else []
        prev_claims = {c for x in prev_in for c in (x.get("claims") or [])}
        new_claims = [c for x in curr_in for c in (x.get("claims") or []) if c not in prev_claims][:6]
        drift_alerts = [a for x in curr_in for a in ((x.get("math_audit") or {}).get("drift_alerts") or [])][:6]
        falsified_items = [x.get("title", "") for x in curr_in if x.get("verdict_state") == "THEORY_FALSIFIED"][:5]
        parts = []
        if prev_day:
            parts.append(f"Day {prev_day} → Day {current_day}")
        else:
            parts.append(f"Day {current_day} 阶段汇总")
        parts.append(f"导回 {len(curr_in)} 份材料，提取 {len(new_claims)} 条新主张，{len(latest_eqs)} 个数学表达式")
        if falsified_items:
            parts.append(f"证伪 {len(falsified_items)} 项")
        if drift_alerts:
            parts.append(f"捕获 {len(drift_alerts)} 处符号口径漂移")
        latest_diff = {
            "from_day": prev_day or current_day,
            "to_day": current_day,
            "summary": "；".join(parts) + "。",
            "drift_alerts": drift_alerts,
            "new_claims": new_claims,
            "falsified_items": falsified_items,
        }

    return {
        "current_day": current_day,
        "next_day": current_day + 1 if current_day in by_day else current_day,
        "days": days_out,
        "latest_equations": latest_eqs[:25],
        "latest_diff": latest_diff,
    }
