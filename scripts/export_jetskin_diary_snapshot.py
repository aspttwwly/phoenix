"""Strictly read-only Phoenix Studio snapshot extractor for the daily Jet-Skin Research Diary automation.

Reads the target Phoenix quest (`qst_e5e9a8c495b94525b7f39808e460fcc7` by default) from SQLite using
`mode=ro` (zero write capability) and outputs structured JSON containing:
- Project contract & revision history (hard constraints, acceptance criteria, cross-domain lenses)
- All canvas candidates grouped by trunk, round, verdict, metrics, hypotheses, reopen conditions
- All bidirectional Bermuda exchange checkpoints (day numbers, attachments, SymPy equations, claims)
- All consensus / pitfall / cross-domain knowledge-card memories
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(r"D:\AI_APP\model_committee_v291\.quant_v1\collaboration_data\phoenix.sqlite3")
DEFAULT_QUEST_ID = "qst_e5e9a8c495b94525b7f39808e460fcc7"
SHANGHAI_TZ = timezone(timedelta(hours=8))


def load_snapshot(db_path: Path, quest_id: str) -> dict[str, Any]:
    if not db_path.is_file():
        raise FileNotFoundError(f"Phoenix Studio database not found: {db_path}")

    uri = f"file:///{str(db_path.resolve()).replace(chr(92), '/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        q_row = conn.execute("SELECT data_json FROM studio_quests WHERE quest_id=?", (quest_id,)).fetchone()
        if not q_row:
            raise KeyError(f"Quest not found in Phoenix Studio DB: {quest_id}")
        quest = json.loads(q_row[0])

        c_rows = conn.execute(
            "SELECT data_json FROM studio_candidates WHERE quest_id=? ORDER BY created_at ASC",
            (quest_id,),
        ).fetchall()
        candidates = [json.loads(r[0]) for r in c_rows]

        x_rows = conn.execute(
            "SELECT data_json FROM studio_exchange_checkpoints WHERE quest_id=? ORDER BY created_at ASC",
            (quest_id,),
        ).fetchall()
        checkpoints = [json.loads(r[0]) for r in x_rows]

        m_rows = conn.execute(
            "SELECT data_json FROM studio_memories WHERE quest_id=? ORDER BY created_at ASC",
            (quest_id,),
        ).fetchall()
        memories = [json.loads(r[0]) for r in m_rows]
    finally:
        conn.close()

    trunks: dict[str, list[dict[str, Any]]] = {}
    for c in candidates:
        prov = c.get("provenance") or {}
        t_label = str(prov.get("trunk_label") or c.get("cross_domain_lens") or "默认主干")
        ev = c.get("evaluation") or {}
        trunks.setdefault(t_label, []).append(
            {
                "candidate_id": c.get("candidate_id"),
                "name": c.get("name"),
                "verdict": c.get("verdict"),
                "score": c.get("score"),
                "round_index": int(prov.get("round_index") or 1),
                "parent_candidate_id": prov.get("parent_candidate_id") or "",
                "reopened_from_falsified": bool(prov.get("reopened_from_falsified")),
                "reopen_condition": prov.get("reopen_condition") or "",
                "created_at": c.get("created_at"),
                "hypothesis": c.get("hypothesis") or "",
                "mechanism": c.get("mechanism") or "",
                "failure_conditions": c.get("failure_conditions") or "",
                "metrics": ev.get("metrics") or {},
                "summary": ev.get("summary") or "",
                "gates": ev.get("gates") or [],
            }
        )

    compact_checkpoints = [
        {
            "checkpoint_id": cp.get("checkpoint_id"),
            "day_number": cp.get("day_number"),
            "direction": cp.get("direction"),
            "source_platform": cp.get("source_platform"),
            "target_platform": cp.get("target_platform"),
            "verdict_state": cp.get("verdict_state"),
            "title": cp.get("title"),
            "summary": cp.get("summary"),
            "claims": cp.get("claims") or [],
            "equations": [
                {
                    "latex": eq.get("latex"),
                    "variables": eq.get("variables") or [],
                    "status": (eq.get("verification") or {}).get("status"),
                }
                for eq in (cp.get("equations") or [])
            ],
            "attachments": [a.get("filename") for a in (cp.get("attachments") or [])],
            "created_at": cp.get("created_at"),
        }
        for cp in checkpoints
    ]

    compact_memories = [
        {
            "memory_id": m.get("memory_id"),
            "kind": m.get("kind"),
            "title": m.get("title"),
            "summary": m.get("summary"),
            "conclusion": m.get("conclusion"),
            "isomorphic_mapping": m.get("isomorphic_mapping"),
            "failure_boundary": m.get("failure_boundary"),
            "created_at": m.get("created_at"),
        }
        for m in memories
    ]

    return {
        "captured_at_shanghai": datetime.now(SHANGHAI_TZ).isoformat(),
        "quest": {
            "quest_id": quest.get("quest_id"),
            "title": quest.get("title"),
            "domain": quest.get("domain"),
            "revision": quest.get("revision"),
            "status": quest.get("status"),
            "origin_title": quest.get("origin_title"),
            "origin_summary": quest.get("origin_summary"),
            "objective": quest.get("objective"),
            "hard_constraints": quest.get("hard_constraints") or [],
            "acceptance_criteria": quest.get("acceptance_criteria") or [],
            "cross_domain_lenses": quest.get("cross_domain_lenses") or [],
            "contract_revisions": quest.get("contract_revisions") or [],
            "updated_at": quest.get("updated_at"),
        },
        "counts": {
            "total_candidates": len(candidates),
            "go_count": sum(1 for c in candidates if c.get("verdict") == "GO"),
            "falsified_count": sum(1 for c in candidates if c.get("verdict") in {"NO_EFFECT", "FAIL_CLOSED"}),
            "pending_count": sum(1 for c in candidates if c.get("verdict") not in {"GO", "NO_EFFECT", "FAIL_CLOSED"}),
            "trunk_count": len(trunks),
            "checkpoint_count": len(compact_checkpoints),
            "memory_count": len(compact_memories),
        },
        "trunks": trunks,
        "exchange_checkpoints": compact_checkpoints,
        "memories": compact_memories,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only Phoenix Jet-Skin diary snapshot exporter.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--quest-id", default=DEFAULT_QUEST_ID)
    args = parser.parse_args()

    snap = load_snapshot(args.db, args.quest_id)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(snap, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
