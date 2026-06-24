from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from model_committee_patch_engine import MaterializedPatch

PATCH_ENGINE_MATERIALIZATION_SCHEMA = "phoenix_patch_engine_materialization_v1"


class PatchEngineEvidenceStore:
    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.session_root = self.workspace_root / "patch_sessions"

    def build_materialization_record(
        self,
        result: MaterializedPatch,
        *,
        allowed_paths: Iterable[str] | None = None,
        report_path: str = "",
        direct_diff_used: bool = False,
        direct_diff_candidates: int = 0,
        check_result: Any | None = None,
    ) -> dict[str, Any]:
        check = check_result.to_dict() if hasattr(check_result, "to_dict") else (check_result or {})
        summary = result.to_dict()
        if summary.get("diff"):
            summary["diff"] = f"<{len(result.diff)} chars local diff>"
        return {
            "schema": PATCH_ENGINE_MATERIALIZATION_SCHEMA,
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "allowed_root": str(self.workspace_root),
            "allowed_paths": list(allowed_paths or []),
            "report_path": report_path,
            "engine": summary,
            "package": result.package or {},
            "direct_diff_fallback": {
                "used": bool(direct_diff_used),
                "candidate_count": int(direct_diff_candidates or 0),
            },
            "check_result": check,
        }

    def write_materialization_record(self, session_id: str, record: dict[str, Any]) -> dict[str, str]:
        if not session_id:
            raise ValueError("Patch session ID is required.")
        session_dir = (self.session_root / session_id).resolve()
        try:
            session_dir.relative_to(self.session_root.resolve())
        except ValueError as exc:
            raise ValueError("Patch session path is outside managed session root.") from exc
        session_dir.mkdir(parents=True, exist_ok=True)
        json_path = session_dir / "patch_engine_materialization.json"
        md_path = session_dir / "patch_engine_materialization.md"
        record["evidence_files"] = {"json_path": str(json_path), "summary_path": str(md_path)}
        json_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(self.format_materialization_markdown(record), encoding="utf-8")
        return {"json_path": str(json_path), "summary_path": str(md_path)}

    def format_materialization_markdown(self, record: dict[str, Any]) -> str:
        engine = record.get("engine") or {}
        fallback = record.get("direct_diff_fallback") or {}
        lines = [
            "# Phoenix Patch Engine Materialization",
            "",
            f"- Schema: `{record.get('schema')}`",
            f"- Created: `{record.get('created_at')}`",
            f"- Strategy: `{engine.get('strategy') or '(none)'}`",
            f"- Source schema: `{engine.get('source_schema') or '(none)'}`",
            f"- OK: `{engine.get('ok')}`",
            f"- Message: {engine.get('message') or ''}",
            f"- Structured candidates: `{engine.get('candidate_count', 0)}`",
            f"- Direct diff fallback used: `{fallback.get('used')}`",
            f"- Direct diff candidates: `{fallback.get('candidate_count', 0)}`",
            "",
            "## Touched Files",
            "",
        ]
        lines.extend([f"- `{path}`" for path in engine.get("touched_files") or []] or ["- none"])
        lines.extend(["", "## Attempts", "", "```json"])
        lines.append(json.dumps(engine.get("attempts") or [], ensure_ascii=False, indent=2))
        lines.extend(["```", "", "## Package", "", "```json"])
        lines.append(json.dumps((engine.get("package") or record.get("package") or {}), ensure_ascii=False, indent=2))
        lines.extend(["```", "", "## Check Result", "", "```json"])
        lines.append(json.dumps(record.get("check_result") or {}, ensure_ascii=False, indent=2))
        lines.append("```")
        return "\n".join(lines).rstrip() + "\n"
