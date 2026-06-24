from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

RESEARCH_SCHEMA_VERSION = "research_memory_v1"


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "-", value.strip()).strip("-")
    return clean[:48] or "project"


class PhoenixResearchStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.projects_root = self.root / "research_projects"

    def create_project(
        self,
        title: str,
        question: str,
        description: str = "",
        tags: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        title = title.strip()
        question = question.strip()
        if not title:
            raise ValueError("Project title is required.")
        if not question:
            raise ValueError("Project question is required.")
        project_id = f"{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{_slug(title)}"
        project_dir = self.projects_root / project_id
        counter = 1
        while project_dir.exists():
            counter += 1
            project_id = f"{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{_slug(title)}_{counter}"
            project_dir = self.projects_root / project_id
        project_dir.mkdir(parents=True, exist_ok=True)
        project = {
            "schema": RESEARCH_SCHEMA_VERSION,
            "project_id": project_id,
            "title": title,
            "question": question,
            "description": description.strip(),
            "tags": [str(item).strip() for item in tags or [] if str(item).strip()],
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "status": "active",
        }
        self._write_project(project)
        self._append_event(project_id, "project_created", project)
        return project

    def list_projects(self) -> list[dict[str, Any]]:
        if not self.projects_root.exists():
            return []
        projects: list[dict[str, Any]] = []
        for path in sorted(self.projects_root.glob("*/project.json")):
            try:
                projects.append(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                continue
        return sorted(projects, key=lambda item: str(item.get("updated_at") or ""), reverse=True)

    def load_project(self, project_id: str) -> dict[str, Any]:
        project_path = self._project_dir(project_id) / "project.json"
        if not project_path.exists():
            raise FileNotFoundError(f"Research project not found: {project_id}")
        return json.loads(project_path.read_text(encoding="utf-8"))

    def add_hypothesis(
        self,
        project_id: str,
        statement: str,
        confidence: str = "medium",
        evidence_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "hypothesis")
        record.update(
            {
                "statement": statement.strip(),
                "confidence": confidence.strip() or "medium",
                "evidence_ids": [str(item) for item in evidence_ids or [] if str(item).strip()],
                "status": "open",
            }
        )
        if not record["statement"]:
            raise ValueError("Hypothesis statement is required.")
        return self._append_record(project_id, "hypotheses.jsonl", "hypothesis_added", record)

    def add_evidence(
        self,
        project_id: str,
        summary: str,
        source_type: str = "note",
        source_path: str = "",
        content: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "evidence")
        record.update(
            {
                "summary": summary.strip(),
                "source_type": source_type.strip() or "note",
                "source_path": source_path.strip(),
                "content": content.strip(),
                "metadata": metadata or {},
            }
        )
        if not record["summary"] and not record["content"] and not record["source_path"]:
            raise ValueError("Evidence needs a summary, content, or source path.")
        return self._append_record(project_id, "evidence.jsonl", "evidence_added", record)

    def add_decision(
        self,
        project_id: str,
        decision: str,
        rationale: str = "",
        evidence_ids: Iterable[str] | None = None,
        replaces_decision_id: str = "",
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "decision")
        record.update(
            {
                "decision": decision.strip(),
                "rationale": rationale.strip(),
                "evidence_ids": [str(item) for item in evidence_ids or [] if str(item).strip()],
                "replaces_decision_id": replaces_decision_id.strip(),
            }
        )
        if not record["decision"]:
            raise ValueError("Decision text is required.")
        return self._append_record(project_id, "decisions.jsonl", "decision_added", record)

    def add_failure(
        self,
        project_id: str,
        task: str,
        output: str,
        expected: str = "",
        reason: str = "",
        model: str = "",
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "failure")
        record.update(
            {
                "task": task.strip(),
                "output": output.strip(),
                "expected": expected.strip(),
                "reason": reason.strip(),
                "model": model.strip(),
            }
        )
        if not record["task"] or not record["output"]:
            raise ValueError("Failure task and output are required.")
        return self._append_record(project_id, "failures.jsonl", "failure_added", record)

    def add_eval_case_from_failure(self, project_id: str, failure_id: str) -> dict[str, Any]:
        failures = {item["id"]: item for item in self.read_records(project_id, "failures")}
        failure = failures.get(failure_id)
        if not failure:
            raise ValueError(f"Failure not found: {failure_id}")
        record = self._base_record(project_id, "eval_case")
        record.update(
            {
                "source_failure_id": failure_id,
                "input": failure.get("task", ""),
                "expected": failure.get("expected", ""),
                "bad_output": failure.get("output", ""),
                "grading_note": failure.get("reason", ""),
                "status": "active",
            }
        )
        return self._append_record(project_id, "eval_cases.jsonl", "eval_case_added", record)

    def add_debate(
        self,
        project_id: str,
        question: str,
        participant_outputs: Iterable[dict[str, Any]],
        consensus: str,
        disagreements: str = "",
        recommended_experiments: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "debate")
        outputs = [dict(item) for item in participant_outputs]
        record.update(
            {
                "question": question.strip(),
                "participant_outputs": outputs,
                "consensus": consensus.strip(),
                "disagreements": disagreements.strip(),
                "recommended_experiments": [
                    str(item).strip() for item in recommended_experiments or [] if str(item).strip()
                ],
            }
        )
        if not record["question"] or not outputs:
            raise ValueError("Debate question and participant outputs are required.")
        return self._append_record(project_id, "debates.jsonl", "debate_added", record)

    def add_prompt_version(
        self,
        project_id: str,
        name: str,
        prompt: str,
        purpose: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = self._base_record(project_id, "prompt_version")
        record.update(
            {
                "name": name.strip(),
                "prompt": prompt.strip(),
                "purpose": purpose.strip(),
                "metadata": metadata or {},
            }
        )
        if not record["name"] or not record["prompt"]:
            raise ValueError("Prompt version name and prompt are required.")
        return self._append_record(project_id, "prompt_versions.jsonl", "prompt_version_added", record)

    def add_routing_strategy(
        self,
        project_id: str,
        name: str,
        model_aliases: Iterable[str],
        routing_notes: str = "",
        prompt_version_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aliases = [str(item).strip() for item in model_aliases if str(item).strip()]
        record = self._base_record(project_id, "routing_strategy")
        record.update(
            {
                "name": name.strip(),
                "model_aliases": aliases,
                "routing_notes": routing_notes.strip(),
                "prompt_version_id": prompt_version_id.strip(),
                "metadata": metadata or {},
            }
        )
        if not record["name"] or not aliases:
            raise ValueError("Routing strategy name and model aliases are required.")
        return self._append_record(project_id, "routing_strategies.jsonl", "routing_strategy_added", record)

    def evaluate_routing_strategy(
        self,
        project_id: str,
        strategy_id: str,
        results: Iterable[dict[str, Any]],
        notes: str = "",
    ) -> dict[str, Any]:
        strategies = {item["id"]: item for item in self.read_records(project_id, "routing_strategies")}
        if strategy_id not in strategies:
            raise ValueError(f"Routing strategy not found: {strategy_id}")
        eval_cases = {item["id"]: item for item in self.read_records(project_id, "eval_cases")}
        clean_results: list[dict[str, Any]] = []
        for item in results:
            eval_case_id = str(item.get("eval_case_id") or "").strip()
            if eval_case_id not in eval_cases:
                raise ValueError(f"Eval case not found: {eval_case_id}")
            passed = bool(item.get("passed"))
            raw_score = item.get("score", 1.0 if passed else 0.0)
            try:
                score = float(raw_score)
            except (TypeError, ValueError):
                score = 1.0 if passed else 0.0
            clean_results.append(
                {
                    "eval_case_id": eval_case_id,
                    "passed": passed,
                    "score": score,
                    "notes": str(item.get("notes") or ""),
                }
            )
        if not clean_results:
            raise ValueError("At least one routing evaluation result is required.")
        passed_count = sum(1 for item in clean_results if item["passed"])
        average_score = sum(float(item["score"]) for item in clean_results) / len(clean_results)
        record = self._base_record(project_id, "routing_evaluation")
        record.update(
            {
                "strategy_id": strategy_id,
                "strategy_name": strategies[strategy_id].get("name", ""),
                "results": clean_results,
                "passed_count": passed_count,
                "total_count": len(clean_results),
                "pass_rate": passed_count / len(clean_results),
                "average_score": average_score,
                "notes": notes.strip(),
            }
        )
        return self._append_record(project_id, "routing_evaluations.jsonl", "routing_evaluation_added", record)

    def compare_routing_strategies(self, project_id: str) -> list[dict[str, Any]]:
        evaluations = self.read_records(project_id, "routing_evaluations")
        latest_by_strategy: dict[str, dict[str, Any]] = {}
        for item in evaluations:
            latest_by_strategy[str(item.get("strategy_id") or "")] = item
        ranking = list(latest_by_strategy.values())
        return sorted(
            ranking,
            key=lambda item: (
                float(item.get("pass_rate") or 0),
                float(item.get("average_score") or 0),
                str(item.get("created_at") or ""),
            ),
            reverse=True,
        )

    def read_records(self, project_id: str, kind: str) -> list[dict[str, Any]]:
        filename = {
            "hypotheses": "hypotheses.jsonl",
            "evidence": "evidence.jsonl",
            "decisions": "decisions.jsonl",
            "failures": "failures.jsonl",
            "eval_cases": "eval_cases.jsonl",
            "debates": "debates.jsonl",
            "prompt_versions": "prompt_versions.jsonl",
            "routing_strategies": "routing_strategies.jsonl",
            "routing_evaluations": "routing_evaluations.jsonl",
            "events": "events.jsonl",
        }.get(kind)
        if not filename:
            raise ValueError(f"Unknown research record kind: {kind}")
        return self._read_jsonl(self._project_dir(project_id) / filename)

    def project_summary(self, project_id: str) -> dict[str, Any]:
        project = self.load_project(project_id)
        counts = {
            "hypotheses": len(self.read_records(project_id, "hypotheses")),
            "evidence": len(self.read_records(project_id, "evidence")),
            "decisions": len(self.read_records(project_id, "decisions")),
            "failures": len(self.read_records(project_id, "failures")),
            "eval_cases": len(self.read_records(project_id, "eval_cases")),
            "debates": len(self.read_records(project_id, "debates")),
            "prompt_versions": len(self.read_records(project_id, "prompt_versions")),
            "routing_strategies": len(self.read_records(project_id, "routing_strategies")),
            "routing_evaluations": len(self.read_records(project_id, "routing_evaluations")),
        }
        latest_decisions = self.read_records(project_id, "decisions")[-3:]
        return {"project": project, "counts": counts, "latest_decisions": latest_decisions}

    def explain_decision_change(self, project_id: str) -> str:
        decisions = self.read_records(project_id, "decisions")
        if not decisions:
            return "No decision has been recorded yet."
        latest = decisions[-1]
        previous = None
        if latest.get("replaces_decision_id"):
            previous = next((item for item in decisions if item.get("id") == latest["replaces_decision_id"]), None)
        elif len(decisions) >= 2:
            previous = decisions[-2]
        if not previous:
            return f"Current decision: {latest.get('decision')}\nReason: {latest.get('rationale') or '(no rationale recorded)'}"
        return (
            f"Previous decision: {previous.get('decision')}\n"
            f"Current decision: {latest.get('decision')}\n"
            f"Why it changed: {latest.get('rationale') or '(no rationale recorded)'}\n"
            f"New evidence IDs: {', '.join(latest.get('evidence_ids') or []) or '(none linked)'}"
        )

    def _project_dir(self, project_id: str) -> Path:
        clean = str(project_id).strip()
        if not clean or clean in {".", ".."}:
            raise ValueError("Invalid research project id.")
        path = (self.projects_root / clean).resolve()
        try:
            path.relative_to(self.projects_root.resolve())
        except ValueError as exc:
            raise ValueError("Research project path escapes the research root.") from exc
        return path

    def _write_project(self, project: dict[str, Any]) -> None:
        project["updated_at"] = _utc_now()
        path = self._project_dir(str(project["project_id"]))
        path.mkdir(parents=True, exist_ok=True)
        (path / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")

    def _base_record(self, project_id: str, kind: str) -> dict[str, Any]:
        self.load_project(project_id)
        return {
            "schema": RESEARCH_SCHEMA_VERSION,
            "id": f"{kind}_{uuid.uuid4().hex[:12]}",
            "project_id": project_id,
            "created_at": _utc_now(),
            "kind": kind,
        }

    def _append_record(self, project_id: str, filename: str, event: str, record: dict[str, Any]) -> dict[str, Any]:
        project_dir = self._project_dir(project_id)
        self._append_jsonl(project_dir / filename, record)
        self._append_event(project_id, event, record)
        project = self.load_project(project_id)
        self._write_project(project)
        return record

    def _append_event(self, project_id: str, event: str, payload: dict[str, Any]) -> None:
        entry = {
            "schema": RESEARCH_SCHEMA_VERSION,
            "event": event,
            "time": _utc_now(),
            "project_id": project_id,
            "payload": payload,
        }
        self._append_jsonl(self._project_dir(project_id) / "events.jsonl", entry)

    def _append_jsonl(self, path: Path, record: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _read_jsonl(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            records.append(json.loads(line))
        return records
