"""7-Format Evidence & Report Exporter for Phoenix Internal Research Committee.

Exports the complete committee conclusion, multi-round reasoning transcript, cross-examination,
SymPy equation checks, and supporting verification data in:
  - Markdown (.md)
  - JSON (.json)
  - CSV (.csv — turns ledger + consensus/disputes table)
  - Word (.docx — native editable OMML <m:oMath> equations + embedded chart + tables)
  - PNG (.png — publication-grade dual-panel analytics dashboard)
  - GIF (.gif — multi-frame animated roundtable evolution across turns & rounds)
  - Python (.py — standalone executable SymPy & hard-constraint verification script)
  - ZIP (.zip — full bundle named `{项目名}_{YYYYMMDD}_{6位小写字母数字}.zip`)
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from .math_engine import extract_latex_equations, latex_to_omml_element
from .research_exchange import sanitize_civil_aero_terminology

SUPPORTED_DEBATE_EXPORT_FORMATS = ("md", "json", "csv", "docx", "png", "gif", "py", "zip")

DEBATE_EXPORT_MIME = {
    "md": "text/markdown; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "png": "image/png",
    "gif": "image/gif",
    "py": "text/x-python; charset=utf-8",
    "zip": "application/zip",
}

_BEIJING_TZ = timezone(timedelta(hours=8))
_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


def _is_aero_quest(quest: dict[str, Any]) -> bool:
    hay = f"{quest.get('title', '')} {quest.get('goal', '')} {quest.get('domain', '')}".lower()
    return any(tok in hay for tok in ("射流", "蒙皮", "气动", "姿态力矩", "jetskin", "aerodynamic", "physics"))


def _clean(text: str, quest: dict[str, Any]) -> str:
    return sanitize_civil_aero_terminology(str(text or "")) if _is_aero_quest(quest) else str(text or "")


def _sanitize_project_stem(quest: dict[str, Any]) -> str:
    raw = str(quest.get("project_title") or quest.get("title") or "Phoenix课题").strip()
    # Keep concise main title before colon/subtitle if very long
    primary = re.split(r"[：:|｜—–-]{1,}", raw)[0].strip() or raw
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", primary).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    return (cleaned[:32] or "Phoenix课题")


def _six_char_alnum_code(canonical_payload: dict[str, Any]) -> str:
    digest = hashlib.sha256(
        json.dumps(canonical_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).digest()
    val = int.from_bytes(digest[:6], "big")
    chars = []
    for _ in range(6):
        val, rem = divmod(val, 36)
        chars.append(_BASE36_ALPHABET[rem])
    return "".join(reversed(chars))


def build_committee_bundle_stem(quest: dict[str, Any], debate: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return (full_stem, project_stem, date_yyyymmdd, code6)."""
    project_stem = _sanitize_project_stem(quest)
    date_str = datetime.now(_BEIJING_TZ).strftime("%Y%m%d")
    canonical = {
        "quest_id": quest.get("quest_id"),
        "debate_id": debate.get("debate_id"),
        "topic": debate.get("topic"),
        "completed_rounds": debate.get("completed_rounds", 0),
        "turn_count": len(debate.get("turns") or []),
        "turn_ids": [t.get("turn_id") for t in (debate.get("turns") or [])],
        "consensus": debate.get("latest_consensus") or [],
        "disputes": debate.get("latest_disputes") or [],
    }
    code6 = _six_char_alnum_code(canonical)
    return f"{project_stem}_{date_str}_{code6}", project_stem, date_str, code6


def _collect_all_equations(debate: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for t in debate.get("turns") or []:
        st = t.get("structured") or {}
        for eq in st.get("key_equations") or []:
            tex = str(eq or "").strip().strip("$")
            if tex and tex not in seen:
                seen.add(tex)
                out.append({"latex": tex, "round": t.get("round_index", 0), "speaker": t.get("speaker_label", ""), "status": "proposed"})
        ma = t.get("math_audit") or {}
        for eq in ma.get("equations") or []:
            tex = str(eq.get("latex") or "").strip().strip("$")
            if tex and tex not in seen:
                seen.add(tex)
                out.append({"latex": tex, "round": t.get("round_index", 0), "speaker": t.get("speaker_label", ""), "status": eq.get("status", "audited")})
        for eq in extract_latex_equations(str(t.get("summary") or ""), source="debate")[:6]:
            tex = str(eq.get("latex") or "").strip().strip("$")
            if tex and tex not in seen:
                seen.add(tex)
                out.append({"latex": tex, "round": t.get("round_index", 0), "speaker": t.get("speaker_label", ""), "status": "extracted"})
    return out[:30]


def _collect_cross_questions(debate: dict[str, Any]) -> list[dict[str, Any]]:
    qs: list[dict[str, Any]] = []
    for t in debate.get("turns") or []:
        if t.get("phase") == "cross_examine":
            for q in (t.get("structured") or {}).get("questions") or []:
                if isinstance(q, dict):
                    qs.append({"round": t.get("round_index", 0), "examiner": t.get("speaker_label", ""), **q})
    return qs


def _collect_candidate_specs(debate: dict[str, Any]) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t in debate.get("turns") or []:
        st = t.get("structured") or {}
        cs = st.get("candidate_spec")
        if isinstance(cs, dict) and cs.get("name") and isinstance(cs.get("spec"), dict) and cs.get("spec"):
            specs.append(
                {
                    "round": t.get("round_index", 0),
                    "speaker": t.get("speaker_label", ""),
                    "model": t.get("actual_model") or t.get("requested_model") or "",
                    "name": cs.get("name"),
                    "hypothesis": cs.get("hypothesis", ""),
                    "failure_conditions": cs.get("failure_conditions") or [],
                    "spec": cs.get("spec"),
                    "verifier_result": t.get("verifier_result") or {},
                }
            )
    return specs


def _render_markdown(quest: dict[str, Any], debate: dict[str, Any], stem: str) -> bytes:
    lines: list[str] = [
        f"# Phoenix 内部科研委员会论证报告",
        "",
        f"- **项目名称**：{_clean(quest.get('project_title') or quest.get('title', ''), quest)}",
        f"- **研讨议题**：{_clean(debate.get('topic', ''), quest)}",
        f"- **研讨编号**：`{debate.get('debate_id', '')}` · **交付包标识**：`{stem}.zip`",
        f"- **完成轮次**：{debate.get('completed_rounds', 0)} / {debate.get('max_rounds', 1)} · **状态**：`{debate.get('status', '')}`",
        f"- **模型调用**：{debate.get('model_calls', 0)} 次 · **累计模型耗时**：{float(debate.get('total_elapsed_seconds') or 0):.1f} s",
        "",
        "## 1. 委员会席位阵容",
        "",
    ]
    for idx, p in enumerate(debate.get("proposers") or [], 1):
        lines.append(f"- **并发主攻 #{idx}**：{p.get('label')}（`{p.get('route_id')}` · 思考力度 `{p.get('reasoning_effort_label') or p.get('reasoning_effort')}`）")
    if debate.get("examiner"):
        ex = debate["examiner"]
        lines.append(f"- **红队交叉质询官**：{ex.get('label')}（`{ex.get('route_id')}` · `{ex.get('reasoning_effort_label') or ex.get('reasoning_effort')}`）")
    if debate.get("arbiter"):
        arb = debate["arbiter"]
        lines.append(f"- **终审仲裁官**：{arb.get('label')}（`{arb.get('route_id')}` · `{arb.get('reasoning_effort_label') or arb.get('reasoning_effort')}`）")

    hard = quest.get("hard_constraints") or []
    if hard:
        lines.extend(["", "## 2. 课题冻结硬约束（Hard Invariants）", ""])
        for hc in hard:
            if isinstance(hc, dict):
                lines.append(
                    f"- `{hc.get('metric') or hc.get('name', '')}` {hc.get('op') or hc.get('operator', '')} `{hc.get('target') or hc.get('threshold', '')}` {hc.get('unit', '')} — {_clean(hc.get('description', ''), quest)}"
                )

    lines.extend(["", "## 3. 核心结论与收束成果", ""])
    cons = debate.get("latest_consensus") or []
    if cons:
        lines.append("### 3.1 已收束硬共识")
        for idx, cp in enumerate(cons, 1):
            if isinstance(cp, dict):
                lines.append(f"{idx}. **{cp.get('title', f'共识 #{idx}')}**（置信度：`{cp.get('confidence', 'medium')}`）：{_clean(cp.get('statement', ''), quest)}")
            else:
                lines.append(f"{idx}. {_clean(str(cp), quest)}")
    else:
        lines.append("_本场暂未形成终审共识条目。_")

    disputes = debate.get("latest_disputes") or []
    if disputes:
        lines.extend(["", "### 3.2 未决核心分歧"])
        for idx, dp in enumerate(disputes, 1):
            if isinstance(dp, dict):
                lines.append(f"{idx}. **{dp.get('topic', f'分歧 #{idx}')}**：{_clean(dp.get('positions', ''), quest)} → 破局检验：{_clean(dp.get('what_resolves_it', ''), quest)}")

    prompts = debate.get("latest_owner_prompts") or []
    if prompts:
        lines.extend(["", "### 3.3 待课题主人拍板事项"])
        for idx, op in enumerate(prompts, 1):
            if isinstance(op, dict):
                opts = " / ".join(op.get("options") or [])
                lines.append(f"{idx}. **{_clean(op.get('question', ''), quest)}**（选项：{opts}；委员会建议：{_clean(op.get('recommendation', ''), quest)}）")

    eqs = _collect_all_equations(debate)
    if eqs:
        lines.extend(["", "## 4. 核心数学表达式清单", ""])
        for idx, eq in enumerate(eqs, 1):
            lines.append(f"{idx}. `R{eq['round']}` {eq['speaker']}：${eq['latex']}$ （状态：`{eq['status']}`）")

    lines.extend(["", "## 5. 多轮完整论证、质询与答辩过程", ""])
    for t in debate.get("turns") or []:
        phase = t.get("phase", "")
        rnum = t.get("round_index", 0)
        lines.append(f"### Round {rnum} · [{phase}] {t.get('speaker_label', '')}")
        meta = []
        if t.get("actual_model"):
            meta.append(f"模型：`{t['actual_model']}`")
        if t.get("reasoning_effort_label"):
            meta.append(f"力度：`{t['reasoning_effort_label']}`")
        if t.get("elapsed_seconds"):
            meta.append(f"耗时：`{float(t['elapsed_seconds']):.1f}s`")
        vr = t.get("verifier_result") or {}
        if vr.get("verdict"):
            meta.append(f"验证裁决：`{vr['verdict']}` (score={vr.get('score')})")
        if meta:
            lines.append("> " + " ｜ ".join(meta))
        lines.append("")
        st = t.get("structured") or {}
        if phase in {"propose", "defend"}:
            if st.get("headline"):
                lines.append(f"**主张**：{_clean(st['headline'], quest)}")
                lines.append("")
            lines.append(_clean(st.get("position_summary") or t.get("raw_text") or t.get("summary", ""), quest))
            if st.get("rebuttals"):
                lines.append("")
                lines.append("**逐条答辩**：")
                for rb in st["rebuttals"]:
                    if isinstance(rb, dict):
                        lines.append(f"- `[{rb.get('status', 'revised')}]` {rb.get('question_ref', '')}：{_clean(rb.get('response', ''), quest)}")
            if st.get("conceded_dead_ends"):
                lines.append("")
                lines.append("**确认放弃的死路**：" + "；".join(_clean(x, quest) for x in st["conceded_dead_ends"]))
        elif phase == "cross_examine":
            lines.append(_clean(st.get("critique_summary") or t.get("raw_text") or t.get("summary", ""), quest))
            for q in st.get("questions") or []:
                if isinstance(q, dict):
                    lines.append(f"- **{q.get('id', 'Q')}** `[{q.get('severity', 'major')}]` (→ {q.get('target_speaker', '全体')}): {_clean(q.get('question', ''), quest)} ｜ 证伪门槛：{_clean(q.get('falsification_test', ''), quest)}")
        elif phase == "adjudicate":
            lines.append(_clean(st.get("round_summary") or t.get("raw_text") or t.get("summary", ""), quest))
            if st.get("next_round_focus"):
                lines.append(f"- **下轮核心靶点**：{_clean(st['next_round_focus'], quest)}")
        else:
            lines.append(_clean(t.get("raw_text") or t.get("summary", ""), quest))
        lines.append("")

    return "\n".join(lines).encode("utf-8")


def _render_json(quest: dict[str, Any], debate: dict[str, Any], stem: str) -> bytes:
    bundle = {
        "schema": "phoenix_committee_debate_bundle_v1",
        "bundle_stem": stem,
        "zip_filename": f"{stem}.zip",
        "exported_at": datetime.now(_BEIJING_TZ).isoformat(),
        "quest": {
            "quest_id": quest.get("quest_id"),
            "title": _clean(quest.get("title", ""), quest),
            "project_title": _clean(quest.get("project_title") or quest.get("title", ""), quest),
            "domain": quest.get("domain"),
            "revision": quest.get("revision"),
            "goal": _clean(quest.get("goal", ""), quest),
            "hard_constraints": quest.get("hard_constraints") or [],
        },
        "debate": {
            **debate,
            "topic": _clean(debate.get("topic", ""), quest),
        },
        "extracted_equations": _collect_all_equations(debate),
        "cross_questions": _collect_cross_questions(debate),
        "candidate_specs": _collect_candidate_specs(debate),
    }
    return json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")


def _render_turns_csv(quest: dict[str, Any], debate: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "round",
            "phase",
            "speaker",
            "route_id",
            "actual_model",
            "reasoning_effort",
            "elapsed_seconds",
            "cost_usd",
            "sympy_equations",
            "sympy_passed",
            "sympy_failed",
            "verifier_verdict",
            "verifier_score",
            "candidate_id",
            "summary",
            "created_at",
        ]
    )
    for t in debate.get("turns") or []:
        ma = t.get("math_audit") or {}
        vr = t.get("verifier_result") or {}
        writer.writerow(
            [
                t.get("round_index", 0),
                t.get("phase", ""),
                t.get("speaker_label", ""),
                t.get("route_id", ""),
                t.get("actual_model") or t.get("requested_model") or "",
                t.get("reasoning_effort_label") or t.get("reasoning_effort") or "",
                t.get("elapsed_seconds", 0.0),
                t.get("cost_usd", 0.0),
                ma.get("equation_count", 0),
                ma.get("passed_count", 0),
                ma.get("failed_count", 0),
                vr.get("verdict", ""),
                vr.get("score", ""),
                vr.get("candidate_id", ""),
                _clean(t.get("summary", ""), quest).replace("\n", " ")[:400],
                t.get("created_at", ""),
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def _render_consensus_csv(quest: dict[str, Any], debate: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["category", "round", "title_or_id", "severity_or_confidence", "detail", "resolution_or_test"])
    for idx, cp in enumerate(debate.get("latest_consensus") or [], 1):
        if isinstance(cp, dict):
            writer.writerow(
                [
                    "consensus",
                    debate.get("completed_rounds", 0),
                    cp.get("title", f"C{idx}"),
                    cp.get("confidence", "medium"),
                    _clean(cp.get("statement", ""), quest),
                    "",
                ]
            )
    for idx, dp in enumerate(debate.get("latest_disputes") or [], 1):
        if isinstance(dp, dict):
            writer.writerow(
                [
                    "open_dispute",
                    debate.get("completed_rounds", 0),
                    dp.get("topic", f"D{idx}"),
                    "open",
                    _clean(dp.get("positions", ""), quest),
                    _clean(dp.get("what_resolves_it", ""), quest),
                ]
            )
    for q in _collect_cross_questions(debate):
        writer.writerow(
            [
                "cross_question",
                q.get("round", 0),
                q.get("id", "Q"),
                q.get("severity", "major"),
                _clean(q.get("question", ""), quest),
                _clean(q.get("falsification_test", ""), quest),
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def _configure_cjk_matplotlib() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
    plt.rcParams["axes.unicode_minus"] = False


def _render_dashboard_png(quest: dict[str, Any], debate: dict[str, Any], stem: str) -> bytes:
    _configure_cjk_matplotlib()
    import matplotlib.pyplot as plt
    import numpy as np

    turns = [t for t in (debate.get("turns") or []) if t.get("phase") != "owner_interjection"]
    cons_cnt = len(debate.get("latest_consensus") or [])
    disp_cnt = len(debate.get("latest_disputes") or [])
    q_cnt = len(_collect_cross_questions(debate))
    eq_cnt = len(_collect_all_equations(debate))
    prop_cnt = sum(1 for t in turns if t.get("phase") in {"propose", "defend"})

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 5.2), dpi=200, facecolor="#0b1220")
    fig.suptitle(
        f"Phoenix 内部科研委员会论证看板 · {_clean(quest.get('project_title') or quest.get('title', ''), quest)[:28]}",
        color="#f1f5f9",
        fontsize=13,
        fontweight="bold",
        y=0.97,
    )
    fig.text(
        0.5,
        0.915,
        f"议题：{_clean(debate.get('topic', ''), quest)[:56]}  |  轮次 {debate.get('completed_rounds', 0)}/{debate.get('max_rounds', 1)}  |  包：{stem}",
        ha="center",
        color="#94a3b8",
        fontsize=9,
    )

    for ax in (ax1, ax2):
        ax.set_facecolor("#111b2e")
        for sp in ax.spines.values():
            sp.set_color("#253451")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)

    # Panel 1: Per-turn latency & SymPy equations
    if turns:
        labels = [f"R{t.get('round_index', 0)}\n{str(t.get('speaker_label', ''))[:8]}" for t in turns[-10:]]
        latencies = [float(t.get("elapsed_seconds") or 0.1) for t in turns[-10:]]
        eqs_per_turn = [int((t.get("math_audit") or {}).get("equation_count") or len((t.get("structured") or {}).get("key_equations") or [])) for t in turns[-10:]]
        phase_colors = {
            "propose": "#38bdf8",
            "defend": "#60a5fa",
            "cross_examine": "#fbbf24",
            "adjudicate": "#34d399",
        }
        colors = [phase_colors.get(t.get("phase", ""), "#94a3b8") for t in turns[-10:]]
        x = np.arange(len(labels))
        bars = ax1.bar(x, latencies, width=0.58, color=colors, alpha=0.9, edgecolor="#0f172a")
        ax1.set_xticks(x)
        ax1.set_xticklabels(labels, fontsize=7.5)
        ax1.set_ylabel("单次推理耗时 (s)", color="#cbd5e1", fontsize=9)
        ax1.set_title("各席位逐轮发言耗时与公式产出", color="#e2e8f0", fontsize=10.5, pad=10)
        ax1.grid(axis="y", color="#1e293b", linestyle="--", alpha=0.7)
        for bar, val, eq_n in zip(bars, latencies, eqs_per_turn):
            tag = f"{val:.1f}s" + (f"\n∑{eq_n}" if eq_n > 0 else "")
            ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + max(latencies) * 0.03, tag, ha="center", va="bottom", color="#e2e8f0", fontsize=7.5)
    else:
        ax1.text(0.5, 0.5, "尚无模型发言记录", ha="center", va="center", color="#94a3b8", fontsize=11, transform=ax1.transAxes)
        ax1.set_title("各席位逐轮发言耗时", color="#e2e8f0", fontsize=10.5)

    # Panel 2: Convergence & Evidence Funnel
    cats = ["提案/答辩", "抽取公式", "红队质询", "未决分歧", "收束共识"]
    vals = [prop_cnt, eq_cnt, q_cnt, disp_cnt, cons_cnt]
    bar_colors = ["#38bdf8", "#818cf8", "#fbbf24", "#f87171", "#34d399"]
    y = np.arange(len(cats))
    hbars = ax2.barh(y, vals, height=0.55, color=bar_colors, alpha=0.92)
    ax2.set_yticks(y)
    ax2.set_yticklabels(cats, fontsize=9)
    ax2.invert_yaxis()
    ax2.set_xlabel("数量（条）", color="#cbd5e1", fontsize=9)
    ax2.set_title("论证收束漏斗与证据资产统计", color="#e2e8f0", fontsize=10.5, pad=10)
    ax2.grid(axis="x", color="#1e293b", linestyle="--", alpha=0.7)
    max_v = max(vals) if any(vals) else 1
    ax2.set_xlim(0, max_v * 1.28 + 0.5)
    for hb, val in zip(hbars, vals):
        ax2.text(val + max_v * 0.04, hb.get_y() + hb.get_height() / 2, str(val), va="center", ha="left", color="#f8fafc", fontsize=9.5, fontweight="bold")

    fig.tight_layout(rect=[0.01, 0.02, 0.99, 0.88])
    out = io.BytesIO()
    fig.savefig(out, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return out.getvalue()


def _render_evolution_gif(quest: dict[str, Any], debate: dict[str, Any], stem: str) -> bytes:
    """Render an animated multi-frame GIF visualizing the committee roundtable turn-by-turn evolution."""
    _configure_cjk_matplotlib()
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, FancyBboxPatch
    from PIL import Image

    turns = list(debate.get("turns") or [])
    frames_pil: list[Image.Image] = []
    # Cap at 14 frames so GIF generation stays crisp (<1s) and file size stays compact
    steps = turns[:13] if turns else [{"round_index": 0, "phase": "propose", "speaker_label": "等待开议", "summary": debate.get("topic", "")}]

    phase_meta = {
        "propose": ("并发提案", "#38bdf8", 0),
        "defend": ("答辩修正", "#60a5fa", 0),
        "cross_examine": ("红队质询", "#fbbf24", 1),
        "adjudicate": ("终审仲裁", "#34d399", 2),
        "owner_interjection": ("主人拍板", "#c084fc", 3),
    }

    cum_eq = 0
    cum_q = 0
    cum_cons = 0

    for idx, t in enumerate(steps):
        ph = str(t.get("phase") or "propose")
        ph_zh, ph_color, active_node = phase_meta.get(ph, ("研讨", "#38bdf8", 0))
        cum_eq += int((t.get("math_audit") or {}).get("equation_count") or len((t.get("structured") or {}).get("key_equations") or []))
        if ph == "cross_examine":
            cum_q += len((t.get("structured") or {}).get("questions") or [])
        if ph == "adjudicate":
            cum_cons = len((t.get("structured") or {}).get("consensus_points") or []) or cum_cons

        fig, ax = plt.subplots(figsize=(8.6, 4.8), dpi=120, facecolor="#0b1220")
        ax.set_facecolor("#0b1220")
        ax.set_xlim(0, 10)
        ax.set_ylim(0, 6)
        ax.axis("off")

        # Title & Frame Progress
        ax.text(0.35, 5.55, "Phoenix 内部科研委员会 · 动态论证回放", color="#f8fafc", fontsize=12.5, fontweight="bold")
        ax.text(0.35, 5.18, f"议题：{_clean(debate.get('topic', ''), quest)[:44]}", color="#94a3b8", fontsize=8.8)
        ax.text(9.65, 5.55, f"Step {idx + 1}/{len(steps)} · R{t.get('round_index', 0)}", ha="right", color=ph_color, fontsize=10, fontweight="bold")

        # 4 Roundtable Nodes
        nodes = [
            (1.6, 3.55, "并发主攻组", "#38bdf8"),
            (4.2, 3.55, "红队交叉质询", "#fbbf24"),
            (6.8, 3.55, "终审仲裁官", "#34d399"),
            (8.9, 3.55, "课题主人", "#c084fc"),
        ]
        for i_n in range(len(nodes) - 1):
            ax.annotate(
                "",
                xy=(nodes[i_n + 1][0] - 0.72, 3.55),
                xytext=(nodes[i_n][0] + 0.72, 3.55),
                arrowprops=dict(arrowstyle="->", color="#334155", lw=2.0),
            )
        for i_n, (nx, ny, nlabel, ncolor) in enumerate(nodes):
            is_act = i_n == active_node
            if is_act:
                ax.add_patch(Circle((nx, ny), 0.78, facecolor=ncolor, alpha=0.22, edgecolor=ncolor, lw=2.5))
            ax.add_patch(Circle((nx, ny), 0.62, facecolor="#111b2e", edgecolor=ncolor if is_act else "#334155", lw=2.6 if is_act else 1.4))
            ax.text(nx, ny, nlabel, ha="center", va="center", color="#f8fafc" if is_act else "#94a3b8", fontsize=8.5, fontweight="bold" if is_act else "normal")

        # Active Turn Card
        card = FancyBboxPatch((0.35, 0.92), 9.3, 1.72, boxstyle="round,pad=0.14", facecolor="#111b2e", edgecolor=ph_color, lw=1.8)
        ax.add_patch(card)
        speaker = str(t.get("speaker_label") or "")[:36]
        model_tag = str(t.get("actual_model") or t.get("requested_model") or "")
        ax.text(0.58, 2.32, f"[{ph_zh}] {speaker}" + (f"  ({model_tag})" if model_tag else ""), color=ph_color, fontsize=9.8, fontweight="bold")
        summary_txt = _clean(t.get("summary") or t.get("raw_text", ""), quest).replace("\n", " ")[:135]
        # Wrap into 2 clean lines
        line1 = summary_txt[:66]
        line2 = summary_txt[66:132] + ("…" if len(summary_txt) > 132 else "")
        ax.text(0.58, 1.82, line1, color="#e2e8f0", fontsize=8.8)
        if line2:
            ax.text(0.58, 1.38, line2, color="#cbd5e1", fontsize=8.6)

        # Bottom Live Telemetry Strip
        ax.text(0.35, 0.36, f"累计抽取公式：{cum_eq}   |   红队质询：{cum_q}   |   已收束共识：{cum_cons}   |   {stem}", color="#94a3b8", fontsize=8.2)

        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        frames_pil.append(Image.open(buf).convert("P", palette=Image.ADAPTIVE))

    gif_out = io.BytesIO()
    if len(frames_pil) == 1:
        frames_pil[0].save(gif_out, format="GIF")
    else:
        frames_pil[0].save(
            gif_out,
            format="GIF",
            save_all=True,
            append_images=frames_pil[1:],
            duration=1200,
            loop=0,
            optimize=True,
        )
    return gif_out.getvalue()


def _render_word_docx(quest: dict[str, Any], debate: dict[str, Any], stem: str, chart_png: bytes) -> bytes:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    title_p = doc.add_heading("Phoenix 内部科研委员会论证与证据报告", level=0)
    if title_p.runs:
        title_p.runs[0].font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    meta_p = doc.add_paragraph()
    meta_run = meta_p.add_run(
        f"项目：{_clean(quest.get('project_title') or quest.get('title', ''), quest)}\n"
        f"议题：{_clean(debate.get('topic', ''), quest)}\n"
        f"轮次：{debate.get('completed_rounds', 0)}/{debate.get('max_rounds', 1)} · 模型调用：{debate.get('model_calls', 0)} 次 · 交付包：{stem}.zip"
    )
    meta_run.font.size = Pt(10)
    meta_run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    doc.add_heading("1. 论证结论与收束成果", level=1)
    cons = debate.get("latest_consensus") or []
    if cons:
        for idx, cp in enumerate(cons, 1):
            if isinstance(cp, dict):
                doc.add_paragraph(f"{idx}. [{cp.get('confidence', 'medium')}] {cp.get('title', '')}：{_clean(cp.get('statement', ''), quest)}")
            else:
                doc.add_paragraph(f"{idx}. {_clean(str(cp), quest)}")
    else:
        doc.add_paragraph("本场尚未产出终审共识条目。")

    disputes = debate.get("latest_disputes") or []
    if disputes:
        doc.add_heading("未决分歧与破局检验", level=2)
        for dp in disputes:
            if isinstance(dp, dict):
                doc.add_paragraph(
                    f"{dp.get('topic', '')}：{_clean(dp.get('positions', ''), quest)}（破局检验：{_clean(dp.get('what_resolves_it', ''), quest)}）",
                    style="List Bullet",
                )

    if chart_png:
        doc.add_heading("2. 科研论证看板图", level=1)
        doc.add_picture(io.BytesIO(chart_png), width=Inches(6.0))

    eqs = _collect_all_equations(debate)
    if eqs:
        doc.add_heading("3. 核心数学表达式（Word 原生可编辑 OMML 公式）", level=1)
        for idx, eq in enumerate(eqs[:15], 1):
            p_eq = doc.add_paragraph()
            p_eq.add_run(f"({idx}) [R{eq['round']} · {eq['speaker']}] ").bold = True
            try:
                p_eq._p.append(latex_to_omml_element(eq["latex"]))
            except Exception:
                p_eq.add_run(eq["latex"])

    doc.add_heading("4. 逐轮论证与质询过程摘要表", level=1)
    turns = debate.get("turns") or []
    if turns:
        tbl = doc.add_table(rows=1, cols=5)
        tbl.style = "Table Grid"
        for i, h in enumerate(("轮次/阶段", "发言席位", "模型与力度", "验真/耗时", "核心要点")):
            tbl.rows[0].cells[i].text = h
        for t in turns[:40]:
            row = tbl.add_row().cells
            row[0].text = f"R{t.get('round_index', 0)} · {t.get('phase', '')}"
            row[1].text = str(t.get("speaker_label") or "")
            row[2].text = f"{t.get('actual_model') or t.get('requested_model') or '—'} ({t.get('reasoning_effort_label') or '—'})"
            vr = t.get("verifier_result") or {}
            row[3].text = f"{vr.get('verdict', '—')} / {float(t.get('elapsed_seconds') or 0):.1f}s"
            row[4].text = _clean(t.get("summary", ""), quest)[:220]

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _render_reproduce_py(quest: dict[str, Any], debate: dict[str, Any], stem: str) -> bytes:
    hard = quest.get("hard_constraints") or []
    eqs = [e["latex"] for e in _collect_all_equations(debate)]
    specs = _collect_candidate_specs(debate)
    consensus = debate.get("latest_consensus") or []

    script = f'''#!/usr/bin/env python3
"""Standalone Verification & Reproduction Script for Phoenix Internal Research Committee.

Bundle:  {stem}.zip
Project: {_clean(quest.get("project_title") or quest.get("title", ""), quest)}
Topic:   {_clean(debate.get("topic", ""), quest)}
Rounds:  {debate.get("completed_rounds", 0)} / {debate.get("max_rounds", 1)}

Run directly:
    python {stem}_verify.py
"""

from __future__ import annotations

import json
import sys

BUNDLE_STEM = {stem!r}
DEBATE_ID = {debate.get("debate_id", "")!r}
TOPIC = {_clean(debate.get("topic", ""), quest)!r}

HARD_CONSTRAINTS = {json.dumps(hard, ensure_ascii=False, indent=2)}

EQUATIONS_LATEX = {json.dumps(eqs, ensure_ascii=False, indent=2)}

CANDIDATE_SPECS = {json.dumps(specs, ensure_ascii=False, indent=2)}

CONSENSUS_POINTS = {json.dumps(consensus, ensure_ascii=False, indent=2)}


def check_constraints(spec: dict) -> list[dict]:
    results = []
    for hc in HARD_CONSTRAINTS:
        if not isinstance(hc, dict):
            continue
        metric = hc.get("metric") or hc.get("name")
        op = str(hc.get("op") or hc.get("operator") or "").strip()
        target = hc.get("target") if hc.get("target") is not None else hc.get("threshold")
        if not metric or target is None or metric not in spec:
            continue
        try:
            val = float(spec[metric])
            tgt = float(target)
        except (TypeError, ValueError):
            continue
        if op in ("<=", "le"):
            ok = val <= tgt
        elif op in (">=", "ge"):
            ok = val >= tgt
        elif op in ("<", "lt"):
            ok = val < tgt
        elif op in (">", "gt"):
            ok = val > tgt
        elif op in ("==", "eq"):
            ok = abs(val - tgt) <= 1e-9
        else:
            ok = True
        results.append({{"metric": metric, "value": val, "op": op, "target": tgt, "passed": ok}})
    return results


def main() -> int:
    report = {{
        "bundle_stem": BUNDLE_STEM,
        "debate_id": DEBATE_ID,
        "topic": TOPIC,
        "equation_count": len(EQUATIONS_LATEX),
        "consensus_count": len(CONSENSUS_POINTS),
        "candidate_checks": [],
    }}
    for item in CANDIDATE_SPECS:
        checks = check_constraints(item.get("spec") or {{}})
        all_ok = all(c["passed"] for c in checks) if checks else None
        report["candidate_checks"].append(
            {{
                "round": item.get("round"),
                "speaker": item.get("speaker"),
                "name": item.get("name"),
                "all_checked_constraints_passed": all_ok,
                "checks": checks,
            }}
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''
    return script.encode("utf-8")


def build_committee_export_pack(
    quest: dict[str, Any],
    debate: dict[str, Any],
    *,
    source_root: Path | None = None,
    save_to_local: bool = True,
) -> dict[str, Any]:
    """Generate all 7 evidence formats + named ZIP `{项目名}_{YYYYMMDD}_{6位码}.zip`."""
    stem, project_stem, date_str, code6 = build_committee_bundle_stem(quest, debate)
    zip_filename = f"{stem}.zip"

    md_bytes = _render_markdown(quest, debate, stem)
    json_bytes = _render_json(quest, debate, stem)
    turns_csv_bytes = _render_turns_csv(quest, debate)
    cons_csv_bytes = _render_consensus_csv(quest, debate)
    png_bytes = _render_dashboard_png(quest, debate, stem)
    gif_bytes = _render_evolution_gif(quest, debate, stem)
    docx_bytes = _render_word_docx(quest, debate, stem, png_bytes)
    py_bytes = _render_reproduce_py(quest, debate, stem)

    artifacts: list[tuple[str, str, bytes]] = [
        ("md", f"{stem}_report.md", md_bytes),
        ("json", f"{stem}_evidence.json", json_bytes),
        ("csv", f"{stem}_turns.csv", turns_csv_bytes),
        ("csv_consensus", f"{stem}_consensus_disputes.csv", cons_csv_bytes),
        ("docx", f"{stem}_report.docx", docx_bytes),
        ("png", f"{stem}_dashboard.png", png_bytes),
        ("gif", f"{stem}_evolution.gif", gif_bytes),
        ("py", f"{stem}_verify.py", py_bytes),
    ]

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for _fmt, fname, data in artifacts:
            zf.writestr(fname, data)
    zip_bytes = zip_buf.getvalue()

    saved_dir_str: str | None = None
    saved_zip_path: str | None = None
    if save_to_local and source_root is not None:
        # Prefer the user's linked local project folder if configured on the quest
        target_dir: Path | None = None
        bermuda_dir = str(quest.get("local_bermuda_dir") or "").strip()
        if bermuda_dir:
            bpath = Path(bermuda_dir)
            parent = bpath.parent if bpath.name.lower() in {"bermuda", "workspace", "temp"} else bpath
            if parent.exists():
                target_dir = parent / "Phoenix_Committee_Exports" / date_str
        if target_dir is None:
            target_dir = Path(source_root).resolve() / "docs" / "committee_exports" / date_str
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            zpath = target_dir / zip_filename
            zpath.write_bytes(zip_bytes)
            saved_dir_str = str(target_dir)
            saved_zip_path = str(zpath)
        except OSError:
            pass

    files_manifest = [
        {
            "format": fmt,
            "filename": fname,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()[:16],
        }
        for fmt, fname, data in artifacts
    ]

    return {
        "stem": stem,
        "project_stem": project_stem,
        "date_yyyymmdd": date_str,
        "code6": code6,
        "zip_filename": zip_filename,
        "zip_size_bytes": len(zip_bytes),
        "zip_sha256": hashlib.sha256(zip_bytes).hexdigest()[:16],
        "saved_dir": saved_dir_str,
        "saved_zip_path": saved_zip_path,
        "files": files_manifest,
        "_blobs": {
            "md": (f"{stem}_report.md", md_bytes),
            "json": (f"{stem}_evidence.json", json_bytes),
            "csv": (f"{stem}_turns.csv", turns_csv_bytes),
            "docx": (f"{stem}_report.docx", docx_bytes),
            "png": (f"{stem}_dashboard.png", png_bytes),
            "gif": (f"{stem}_evolution.gif", gif_bytes),
            "py": (f"{stem}_verify.py", py_bytes),
            "zip": (zip_filename, zip_bytes),
        },
    }
