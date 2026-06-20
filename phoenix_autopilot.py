from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

try:
    from .model_committee import CommitteeRunner, explain_provider_error
    from .phoenix_reliability import ProviderReliabilityStore
    from .phoenix_stage_plan import PhoenixStagePlanStore
except ImportError:  # pragma: no cover - supports running as a script.
    from model_committee import CommitteeRunner, explain_provider_error
    from phoenix_reliability import ProviderReliabilityStore
    from phoenix_stage_plan import PhoenixStagePlanStore


DEFAULT_AUTOPILOT_CONFIG: Dict[str, Any] = {
    "active_stage": "v0.4",
    "target_version": "v1.0",
    "max_cycles_per_start": 1,
    "allow_remote_calls": True,
    "require_deepseek": True,
    "allow_git_commit": False,
    "allow_git_tag": False,
    "auto_stage_plan": True,
    "stage_plan_id": "",
    "deepseek_key_file": "deepseek_api_key.txt",
    "deepseek_provider_ids": [],
    "models": [],
    "review_max_file_chars": 12000,
    "review_max_total_context_chars": 45000,
    "review_max_context_files": 14,
    "verification_commands": [
        [
            "python",
            "-m",
            "py_compile",
            "model_committee.py",
            "model_committee_gui.py",
            "model_committee_patch.py",
            "phoenix_autopilot.py",
            "phoenix_reliability.py",
            "phoenix_research.py",
            "phoenix_routing.py",
            "phoenix_stage_plan.py",
        ],
        [
            "python",
            "-m",
            "unittest",
            "tests.test_model_committee_patch",
            "tests.test_phoenix_autopilot",
            "tests.test_phoenix_reliability",
            "tests.test_phoenix_research",
            "tests.test_phoenix_routing",
            "tests.test_phoenix_stage_plan",
        ],
    ],
}


def default_autopilot_config_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root else Path(__file__).resolve().parent
    return base / "autopilot_config.json"


def load_autopilot_config(path: Path) -> Dict[str, Any]:
    config = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            incoming = json.load(fh)
        if isinstance(incoming, dict):
            config.update(incoming)
    return config


def save_autopilot_config(config: Dict[str, Any], path: Path) -> None:
    merged = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
    merged.update(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(merged, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


@dataclass
class AutopilotRecord:
    cycle_id: str
    stage: str
    target_version: str
    status: str
    summary: str
    verification_path: str
    committee_review_path: str
    state_path: str
    report_path: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "cycle_id": self.cycle_id,
            "stage": self.stage,
            "target_version": self.target_version,
            "status": self.status,
            "summary": self.summary,
            "verification_path": self.verification_path,
            "committee_review_path": self.committee_review_path,
            "state_path": self.state_path,
            "report_path": self.report_path,
        }


class PhoenixAutopilot:
    def __init__(
        self,
        root: Path,
        committee_config: Dict[str, Any],
        committee_config_path: Path,
        autopilot_config: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.committee_config = committee_config
        self.committee_config_path = committee_config_path
        self.autopilot_config = json.loads(json.dumps(DEFAULT_AUTOPILOT_CONFIG))
        if isinstance(autopilot_config, dict):
            self.autopilot_config.update(autopilot_config)
        self.reliability_store = ProviderReliabilityStore(self.root)
        self.stage_plan_store = PhoenixStagePlanStore(self.root)

    def run_cycle(self) -> Dict[str, Any]:
        stage = str(self.autopilot_config.get("active_stage") or "v0.4")
        target = str(self.autopilot_config.get("target_version") or "v1.0")
        cycle_id = _dt.datetime.now().strftime("autopilot_%Y%m%d_%H%M%S")
        selected_models = self._selected_models()
        stage_plan = self._ensure_stage_plan(stage, target)

        health = self._provider_health(selected_models)
        self.reliability_store.record_health(cycle_id, health)
        verification = self._run_verification()
        committee = self._run_committee_review(stage, target, cycle_id, selected_models, health, verification)
        decision = self._decision(verification, committee)

        records = self._write_records(
            cycle_id=cycle_id,
            stage=stage,
            target=target,
            selected_models=selected_models,
            health=health,
            verification=verification,
            committee=committee,
            decision=decision,
        )
        stage_plan_state = self._record_stage_plan_cycle(
            plan=stage_plan,
            stage=stage,
            target=target,
            cycle_id=cycle_id,
            selected_models=selected_models,
            health=health,
            verification=verification,
            committee=committee,
            decision=decision,
            records=records,
        )
        payload = {
            "cycle_id": cycle_id,
            "stage": stage,
            "target_version": target,
            "selected_models": selected_models,
            "health": health,
            "verification": verification,
            "committee": committee,
            "decision": decision,
            "records": records.to_dict(),
            "stage_plan": stage_plan_state,
            "text": self._format_status(records, health, verification, committee, decision, stage_plan_state),
        }
        return payload

    def _ensure_stage_plan(self, stage: str, target: str) -> Dict[str, Any]:
        if not bool(self.autopilot_config.get("auto_stage_plan", True)):
            return {}
        configured_id = str(self.autopilot_config.get("stage_plan_id") or "").strip()
        plan_id = configured_id or f"{target}-autonomous-rd-loop"
        stage_title = f"{stage} Autonomous R&D Loop"
        return self.stage_plan_store.ensure_plan(
            plan_id=plan_id,
            title=f"Phoenix {target} Autonomous R&D Loop",
            objective=(
                "Turn Phoenix into a rollback-safe autonomous research and development loop "
                "with explicit goals, staged work, verification gates, committee review, and release evidence."
            ),
            target_version=target,
            scope=[
                "Record objectives, stages, acceptance criteria, blockers, and completion status locally.",
                "Connect Autopilot cycles to stage-plan progress evidence.",
                "Keep runtime records local while versioning schemas and code.",
            ],
            acceptance_criteria=[
                "Phoenix can load the current plan state without reading release notes.",
                "Each Autopilot cycle records verification, committee, blocker, and artifact links.",
                "Blocked stages expose the concrete reason and next action.",
            ],
            safety_limits=[
                "No secrets are written to versioned files.",
                "Stage-plan runtime data stays ignored under stage_plans/.",
                "Passing a stage-plan update does not apply patches or tag releases by itself.",
            ],
            stages=[
                {
                    "id": stage,
                    "title": stage_title,
                    "objective": f"Build and verify Phoenix {target} as small rollback-safe slices.",
                    "status": "in_progress",
                    "acceptance_criteria": [
                        "Local verification passes.",
                        "DeepSeek participates in required gates.",
                        "Stage progress and blockers are recorded in the local plan.",
                    ],
                }
            ],
        )

    def _record_stage_plan_cycle(
        self,
        plan: Dict[str, Any],
        stage: str,
        target: str,
        cycle_id: str,
        selected_models: List[str],
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
        committee: Dict[str, Any],
        decision: Dict[str, Any],
        records: AutopilotRecord,
    ) -> Dict[str, Any]:
        if not plan:
            return {}
        plan_id = str(plan.get("plan_id") or "")
        if not plan_id:
            return {}
        verification_total = len(verification)
        verification_passed = sum(1 for item in verification if item.get("ok"))
        blockers: List[str] = []
        failed_checks = [
            " ".join(item.get("command") or [])
            for item in verification
            if not item.get("ok")
        ]
        if failed_checks:
            blockers.append("Failed verification: " + "; ".join(failed_checks))
        if decision.get("deepseek_required") and not decision.get("deepseek_ok"):
            blockers.append("Required DeepSeek gate did not pass.")
        if committee.get("error"):
            blockers.append(str(committee.get("diagnosis") or committee.get("error")))
        if str(decision.get("status") or "") == "BLOCKED" and not blockers:
            blockers.append(str(decision.get("summary") or "Autopilot cycle is blocked."))

        self.stage_plan_store.record_progress(
            plan_id=plan_id,
            stage_id=stage,
            event_type="autopilot_cycle",
            summary=f"{cycle_id}: {decision.get('status')} - {decision.get('summary')}",
            details={
                "cycle_id": cycle_id,
                "target_version": target,
                "selected_models": selected_models,
                "verification_passed": verification_passed,
                "verification_total": verification_total,
                "deepseek_required": bool(decision.get("deepseek_required")),
                "deepseek_ok": bool(decision.get("deepseek_ok")),
                "committee_ok": bool(decision.get("committee_ok")),
                "provider_health": [
                    {
                        "provider": item.get("provider"),
                        "ok": bool(item.get("ok")),
                        "selected": bool(item.get("selected")),
                        "diagnosis": item.get("diagnosis") or item.get("error") or "",
                    }
                    for item in health
                ],
            },
            blockers=blockers,
            completed_work=[
                f"Verification passed {verification_passed}/{verification_total}.",
                f"Committee decision: {decision.get('status')}.",
            ],
            artifacts=[
                records.verification_path,
                records.committee_review_path,
                records.state_path,
                records.report_path,
            ],
        )
        return self.stage_plan_store.current_state(plan_id)

    def _config_with_deepseek_key_file(self) -> Dict[str, Any]:
        config = json.loads(json.dumps(self.committee_config))
        raw_key_file = str(self.autopilot_config.get("deepseek_key_file") or "").strip()
        if not raw_key_file:
            return config
        key_path = Path(raw_key_file).expanduser()
        if not key_path.is_absolute():
            key_path = self.root / key_path
        if not key_path.exists():
            return config
        target_provider_ids = self._deepseek_provider_ids(config)
        for provider_name, provider in config.get("providers", {}).items():
            if provider_name in target_provider_ids:
                provider["api_key_file"] = str(key_path)
        return config

    def _deepseek_provider_ids(self, config: Optional[Dict[str, Any]] = None) -> set:
        source = config or self.committee_config
        explicit = {
            str(item).strip()
            for item in self.autopilot_config.get("deepseek_provider_ids", [])
            if str(item).strip()
        }
        if explicit:
            return explicit
        providers = source.get("providers", {})
        return {
            provider_name
            for provider_name, provider in providers.items()
            if "deepseek" in f"{provider_name} {provider.get('base_url', '')}".lower()
        }

    def _selected_models(self) -> List[str]:
        configured = [str(item).strip() for item in self.autopilot_config.get("models", []) if str(item).strip()]
        models = self.committee_config.get("models", {})
        if configured:
            return [alias for alias in configured if alias in models]

        deepseek = []
        local = []
        providers = self.committee_config.get("providers", {})
        deepseek_provider_ids = self._deepseek_provider_ids()
        for alias, model_cfg in sorted(models.items()):
            provider_id = str(model_cfg.get("provider") or "")
            provider = providers.get(provider_id, {})
            if provider_id in deepseek_provider_ids:
                deepseek.append(alias)
            elif provider.get("local"):
                local.append(alias)
        return (deepseek[:4] + local[:2]) or sorted(models)[:4]

    def _provider_health(self, selected_models: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        effective_config = self._config_with_deepseek_key_file()
        runner = CommitteeRunner(effective_config, self.committee_config_path)
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        selected_provider_ids = {
            str(effective_config.get("models", {}).get(alias, {}).get("provider") or "")
            for alias in selected_models
        }
        for name, provider in sorted(effective_config.get("providers", {}).items()):
            base_url = str(provider.get("base_url") or "").strip()
            local = bool(provider.get("local"))
            key_source = self._key_source(provider)
            entry: Dict[str, Any] = {
                "provider": name,
                "base_url": base_url,
                "local": local,
                "key_source": key_source,
                "selected": name in selected_provider_ids,
                "ok": False,
                "error": "",
                "diagnosis": "",
                "model_count": 0,
            }
            if not base_url:
                entry["error"] = "Provider has no base_url."
                entry["diagnosis"] = explain_provider_error(entry["error"])
                results.append(entry)
                continue
            if not local and not allow_remote:
                entry["error"] = "Remote calls disabled by autopilot_config."
                entry["diagnosis"] = "Enable allow_remote_calls before requiring remote provider acceptance."
                results.append(entry)
                continue
            try:
                models = runner.list_provider_models(name)
                entry["ok"] = True
                entry["model_count"] = len(models)
                entry["sample_models"] = models[:6]
            except Exception as exc:
                entry["error"] = str(exc)
                entry["diagnosis"] = explain_provider_error(str(exc))
            results.append(entry)
        return results

    def _key_source(self, provider: Dict[str, Any]) -> str:
        if provider.get("local"):
            return "not required"
        if str(provider.get("api_key") or "").strip():
            return "runtime/config key present"
        key_file = str(provider.get("api_key_file") or "").strip()
        if key_file and Path(key_file).expanduser().exists():
            return f"file:{key_file}"
        env_name = str(provider.get("api_key_env") or "").strip()
        if env_name and os.environ.get(env_name):
            return f"env:{env_name}"
        if env_name:
            return f"missing env:{env_name}"
        return "missing key"

    def _run_verification(self) -> List[Dict[str, Any]]:
        checks: List[Dict[str, Any]] = []
        for raw in self.autopilot_config.get("verification_commands", []):
            if isinstance(raw, list):
                args = [str(part) for part in raw if str(part).strip()]
            elif isinstance(raw, str):
                args = raw.split()
            else:
                checks.append(
                    {
                        "command": [],
                        "returncode": -1,
                        "ok": False,
                        "stdout": "",
                        "stderr": f"Invalid verification command type: {type(raw).__name__}. Expected list or string.",
                    }
                )
                continue
            if not args:
                continue
            try:
                completed = subprocess.run(
                    args,
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                checks.append(
                    {
                        "command": args,
                        "returncode": completed.returncode,
                        "ok": completed.returncode == 0,
                        "stdout": completed.stdout[-4000:],
                        "stderr": completed.stderr[-4000:],
                    }
                )
            except Exception as exc:
                checks.append(
                    {
                        "command": args,
                        "returncode": -1,
                        "ok": False,
                        "stdout": "",
                        "stderr": str(exc),
                    }
                )
        return checks

    def _run_committee_review(
        self,
        stage: str,
        target: str,
        cycle_id: str,
        models: List[str],
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        allow_remote = bool(self.autopilot_config.get("allow_remote_calls", True))
        task = self._committee_task(stage, target, health, verification)
        files = self._review_files(stage)
        try:
            runner = CommitteeRunner(self._committee_config_for_models(models), self.committee_config_path)
            payload = runner.run(
                task=task,
                mode="review",
                model_aliases=models or None,
                files=files,
                out_dir=self.root / "runs" / cycle_id,
                dry_run=not allow_remote,
                max_workers=1,
            )
            report_path = str(payload.get("report_path") or "")
            deepseek_ok = self._deepseek_ok(payload)
            all_results_ok = all(bool(item.get("ok")) for item in payload.get("results", []))
            return {
                "ok": all_results_ok,
                "deepseek_ok": deepseek_ok,
                "dry_run": not allow_remote,
                "report_path": report_path,
                "models": models,
                "error": "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "deepseek_ok": False,
                "dry_run": not allow_remote,
                "report_path": "",
                "models": models,
                "error": str(exc),
                "diagnosis": explain_provider_error(str(exc)),
            }

    def _committee_config_for_models(self, models: List[str]) -> Dict[str, Any]:
        config = json.loads(json.dumps(self.reliability_store.enrich_config(self._config_with_deepseek_key_file())))
        settings = config.setdefault("settings", {})
        review_max_file_chars = int(self.autopilot_config.get("review_max_file_chars") or 12000)
        review_max_total_context_chars = int(self.autopilot_config.get("review_max_total_context_chars") or 45000)
        review_max_context_files = int(self.autopilot_config.get("review_max_context_files") or 14)
        settings["max_file_chars"] = max(1000, review_max_file_chars)
        settings["max_total_context_chars"] = max(4000, review_max_total_context_chars)
        settings["max_context_files"] = max(3, review_max_context_files)
        settings["max_workers"] = 1
        if not models:
            return config
        configured_models = config.get("models", {})
        planner_alias = ""
        for alias in models:
            if "planner" in (configured_models.get(alias, {}).get("roles") or []):
                planner_alias = alias
                break
        if not planner_alias:
            planner_alias = models[0]
        config.setdefault("settings", {})["orchestrator_model"] = planner_alias
        return config

    def _committee_task(
        self,
        stage: str,
        target: str,
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
    ) -> str:
        health_lines = []
        for item in health:
            status = "OK" if item.get("ok") else "ERROR"
            scope = "selected" if item.get("selected") else "optional"
            detail = item.get("diagnosis") or f"{item.get('model_count', 0)} model(s)"
            health_lines.append(f"- {item.get('provider')}: {status}; scope={scope}; key={item.get('key_source')}; {detail}")
        verification_lines = []
        for item in verification:
            status = "PASS" if item.get("ok") else "FAIL"
            verification_lines.append(f"- {status}: {' '.join(item.get('command') or [])}")
        return (
            "You are the Phoenix release acceptance committee. Review the current Autopilot cycle evidence.\n"
            "Your response is the committee review for this cycle and will be written to docs/committee_reviews after you answer. "
            "Do not reject the cycle merely because the current-cycle review file does not exist yet.\n"
            f"Active stage: {stage}\n"
            f"Target version: {target}\n\n"
            "Current cycle provider health:\n"
            + "\n".join(health_lines)
            + "\n\n"
            "Current cycle local verification:\n"
            + "\n".join(verification_lines)
            + "\n\n"
            "Important: the current cycle evidence above is authoritative. Older draft notes may describe prior failed key attempts and must not override the current health results. Optional/non-selected provider failures are not blocking for this cycle unless the selected committee models depend on them.\n\n"
            "Judge whether this stage is moving safely toward the roadmap. Focus on:\n"
            "1. Whether the implementation matches AUTONOMOUS_PROTOCOL.md.\n"
            "2. Whether DeepSeek is truly participating when required.\n"
            "3. Whether local verification evidence is sufficient.\n"
            "4. Whether the system should proceed, pause, or require a fix.\n\n"
            "Return: Key judgment, evidence, risks, required fixes, and acceptance decision."
        )

    def _review_files(self, stage: str) -> List[str]:
        candidates = [
            "README.md",
            "ROADMAP.md",
            "AUTONOMOUS_PROTOCOL.md",
            "VERSION_LOG.md",
            f"docs/verification/{stage}-draft.md",
            f"docs/committee_reviews/{stage}-draft.md",
            f"docs/releases/{stage}-draft.md",
            f"docs/verification/{stage}.md",
            f"docs/committee_reviews/{stage}.md",
            f"docs/releases/{stage}.md",
            "phoenix_autopilot.py",
            "phoenix_reliability.py",
            "phoenix_research.py",
            "phoenix_routing.py",
            "phoenix_stage_plan.py",
            "model_committee_patch.py",
            "model_committee_gui.py",
            "tests/test_model_committee_patch.py",
            "tests/test_phoenix_autopilot.py",
            "tests/test_phoenix_reliability.py",
            "tests/test_phoenix_research.py",
            "tests/test_phoenix_routing.py",
            "tests/test_phoenix_stage_plan.py",
            "docs/schemas/research_memory_v1.md",
            "docs/schemas/stage_plan_v1.md",
        ]
        return [str(self.root / item) for item in candidates if (self.root / item).exists()]

    def _deepseek_ok(self, payload: Dict[str, Any]) -> bool:
        deepseek_provider_ids = self._deepseek_provider_ids()
        for item in payload.get("results", []):
            if str(item.get("provider") or "") in deepseek_provider_ids and item.get("ok"):
                return True
            marker = " ".join(
                str(item.get(key) or "")
                for key in ("alias", "provider", "model")
            ).lower()
            if "deepseek" in marker and item.get("ok"):
                return True
        return False

    def _decision(self, verification: List[Dict[str, Any]], committee: Dict[str, Any]) -> Dict[str, Any]:
        verification_ok = all(item.get("ok") for item in verification) if verification else False
        require_deepseek = bool(self.autopilot_config.get("require_deepseek", True))
        deepseek_ok = bool(committee.get("deepseek_ok"))
        if verification_ok and (not require_deepseek or deepseek_ok) and committee.get("ok"):
            status = "PASS"
            summary = "Verification and committee gates passed."
        elif verification_ok and (not require_deepseek or deepseek_ok):
            status = "NEEDS_ATTENTION"
            summary = "Core gates passed, but at least one committee participant reported an issue."
        elif verification_ok and require_deepseek and committee.get("dry_run") and not deepseek_ok:
            status = "NEEDS_ATTENTION"
            summary = "Local verification passed, but live DeepSeek acceptance is still required because this was a dry run."
        else:
            status = "BLOCKED"
            summary = "Required verification or DeepSeek acceptance did not pass."
        return {
            "status": status,
            "summary": summary,
            "verification_ok": verification_ok,
            "deepseek_required": require_deepseek,
            "deepseek_ok": deepseek_ok,
            "committee_ok": bool(committee.get("ok")),
        }

    def _write_records(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        selected_models: List[str],
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
        committee: Dict[str, Any],
        decision: Dict[str, Any],
    ) -> AutopilotRecord:
        autopilot_dir = self.root / "docs" / "autopilot"
        verification_dir = self.root / "docs" / "verification"
        review_dir = self.root / "docs" / "committee_reviews"
        for folder in (autopilot_dir, verification_dir, review_dir):
            folder.mkdir(parents=True, exist_ok=True)

        state_path = autopilot_dir / f"{cycle_id}.json"
        verification_path = verification_dir / f"{stage}-{cycle_id}.md"
        review_path = review_dir / f"{stage}-{cycle_id}.md"

        state = {
            "cycle_id": cycle_id,
            "stage": stage,
            "target_version": target,
            "selected_models": selected_models,
            "health": health,
            "verification": verification,
            "committee": committee,
            "decision": decision,
        }
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        verification_path.write_text(
            self._verification_markdown(cycle_id, stage, target, verification),
            encoding="utf-8",
        )
        review_path.write_text(
            self._review_markdown(cycle_id, stage, target, selected_models, health, committee, decision),
            encoding="utf-8",
        )
        latest_path = autopilot_dir / "latest.md"
        latest_path.write_text(
            self._cycle_markdown(cycle_id, stage, target, selected_models, health, verification, committee, decision),
            encoding="utf-8",
        )
        return AutopilotRecord(
            cycle_id=cycle_id,
            stage=stage,
            target_version=target,
            status=str(decision.get("status")),
            summary=str(decision.get("summary")),
            verification_path=str(verification_path),
            committee_review_path=str(review_path),
            state_path=str(state_path),
            report_path=str(committee.get("report_path") or ""),
        )

    def _verification_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        verification: List[Dict[str, Any]],
    ) -> str:
        lines = [
            f"# Phoenix {stage} Autopilot Verification",
            "",
            f"- Cycle: `{cycle_id}`",
            f"- Target: `{target}`",
            "",
            "## Checks",
            "",
        ]
        for item in verification:
            status = "PASS" if item.get("ok") else "FAIL"
            command = " ".join(item.get("command") or [])
            lines.append(f"### {status}: `{command}`")
            if item.get("stdout"):
                lines.append("\n```text\n" + str(item.get("stdout")).strip() + "\n```")
            if item.get("stderr"):
                lines.append("\n```text\n" + str(item.get("stderr")).strip() + "\n```")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _review_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        models: List[str],
        health: List[Dict[str, Any]],
        committee: Dict[str, Any],
        decision: Dict[str, Any],
    ) -> str:
        lines = [
            f"# Phoenix {stage} Autopilot Committee Review",
            "",
            f"- Cycle: `{cycle_id}`",
            f"- Target: `{target}`",
            f"- Models: `{', '.join(models) or 'auto'}`",
            f"- Decision: `{decision.get('status')}`",
            f"- DeepSeek OK: `{decision.get('deepseek_ok')}`",
            f"- Report: `{committee.get('report_path') or '(not generated)'}`",
            "",
            "## Provider Health",
            "",
        ]
        for item in health:
            status = "OK" if item.get("ok") else "ERROR"
            scope = "selected" if item.get("selected") else "optional"
            lines.append(f"- `{item.get('provider')}`: {status}; {scope}; {item.get('diagnosis') or item.get('model_count')}")
        lines.extend(["", "## Summary", "", str(decision.get("summary") or "")])
        if committee.get("error"):
            lines.extend(["", "## Committee Error", "", str(committee.get("error"))])
            if committee.get("diagnosis"):
                lines.extend(["", "Diagnosis: " + str(committee.get("diagnosis"))])
        return "\n".join(lines).rstrip() + "\n"

    def _cycle_markdown(
        self,
        cycle_id: str,
        stage: str,
        target: str,
        models: List[str],
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
        committee: Dict[str, Any],
        decision: Dict[str, Any],
    ) -> str:
        return "\n".join(
            [
                f"# Phoenix Autopilot Cycle `{cycle_id}`",
                "",
                f"- Stage: `{stage}`",
                f"- Target: `{target}`",
                f"- Status: `{decision.get('status')}`",
                f"- Summary: {decision.get('summary')}",
                f"- Models: `{', '.join(models) or 'auto'}`",
                f"- Verification checks: `{sum(1 for item in verification if item.get('ok'))}/{len(verification)}`",
                f"- DeepSeek OK: `{decision.get('deepseek_ok')}`",
                f"- Committee report: `{committee.get('report_path') or '(not generated)'}`",
                "",
                "## Provider Health",
                "",
                *[
                    f"- `{item.get('provider')}`: {'OK' if item.get('ok') else 'ERROR'}; {'selected' if item.get('selected') else 'optional'}; {item.get('diagnosis') or str(item.get('model_count')) + ' model(s)'}"
                    for item in health
                ],
            ]
        ).rstrip() + "\n"

    def _format_status(
        self,
        record: AutopilotRecord,
        health: List[Dict[str, Any]],
        verification: List[Dict[str, Any]],
        committee: Dict[str, Any],
        decision: Dict[str, Any],
        stage_plan: Optional[Dict[str, Any]] = None,
    ) -> str:
        lines = [
            "# Phoenix Autopilot Cycle",
            "",
            f"Cycle: {record.cycle_id}",
            f"Stage: {record.stage}",
            f"Target: {record.target_version}",
            f"Decision: {record.status}",
            f"Summary: {record.summary}",
            "",
            f"Verification: {sum(1 for item in verification if item.get('ok'))}/{len(verification)} passed",
            f"DeepSeek required: {decision.get('deepseek_required')}",
            f"DeepSeek OK: {decision.get('deepseek_ok')}",
            f"Committee OK: {decision.get('committee_ok')}",
            "",
            "Records:",
            f"- {record.verification_path}",
            f"- {record.committee_review_path}",
            f"- {record.state_path}",
        ]
        if record.report_path:
            lines.append(f"- {record.report_path}")
        if stage_plan:
            lines.extend(
                [
                    "",
                    "Stage plan:",
                    f"- Plan: {stage_plan.get('plan_id')}",
                    f"- Status: {stage_plan.get('status')}",
                    f"- Next action: {stage_plan.get('next_action')}",
                    f"- Path: {stage_plan.get('plan_path')}",
                ]
            )
        failed_health = [item for item in health if not item.get("ok")]
        if failed_health:
            lines.extend(["", "Provider issues:"])
            for item in failed_health:
                lines.append(f"- {item.get('provider')}: {item.get('diagnosis') or item.get('error')}")
        if committee.get("error"):
            lines.extend(["", "Committee error:", str(committee.get("error"))])
        return "\n".join(lines).rstrip()
