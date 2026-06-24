from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from model_committee import load_config
from phoenix_autopilot import PhoenixAutopilot, load_autopilot_config

ROOT = Path(__file__).resolve().parent
TAG = "v1.1"
STAGE_PLAN_ID = "v1.1-autonomous-rd-loop"


def run_git(args: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout or f"git {' '.join(args)} failed").strip())
    return completed


def ensure_tag_available() -> None:
    existing = run_git(["tag", "--list", TAG], check=True).stdout.strip()
    if existing:
        raise RuntimeError(f"Git tag already exists: {TAG}")


def find_deepseek_models(config: dict[str, Any]) -> list[str]:
    providers = config.get("providers", {})
    aliases: list[str] = []
    for alias, model in config.get("models", {}).items():
        provider_id = str(model.get("provider") or "")
        marker = f"{alias} {provider_id} {model.get('model', '')} {providers.get(provider_id, {}).get('base_url', '')}".lower()
        if "deepseek" in marker:
            aliases.append(alias)
    return aliases


def release_config(committee_config: dict[str, Any]) -> dict[str, Any]:
    config = load_autopilot_config(ROOT / "autopilot_config.json")
    deepseek_models = find_deepseek_models(committee_config)
    if not deepseek_models:
        raise RuntimeError("No DeepSeek model alias is configured.")
    config.update(
        {
            "active_stage": TAG,
            "target_version": TAG,
            "stage_plan_id": STAGE_PLAN_ID,
            "allow_remote_calls": True,
            "require_deepseek": True,
            "allow_git_commit": False,
            "allow_git_tag": False,
            "deepseek_key_file": "deepseek_api_key.txt",
            "deepseek_provider_ids": ["deepseek_main"],
            "models": deepseek_models[:1],
        }
    )
    return config


def require_gate_passed(result: dict[str, Any]) -> None:
    decision = result.get("decision") or {}
    records = result.get("records") or {}
    if (
        decision.get("status") == "PASS"
        and decision.get("verification_ok")
        and decision.get("deepseek_ok")
        and decision.get("committee_ok")
    ):
        return
    print(
        json.dumps(
            {"decision": decision, "records": records, "runtime_errors": result.get("runtime_errors")},
            ensure_ascii=False,
            indent=2,
        )
    )
    raise RuntimeError("v1.1 release gate did not pass. No release docs, commit, or tag were created.")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def promote_release_docs(result: dict[str, Any]) -> list[Path]:
    cycle_id = str(result.get("cycle_id") or "")
    decision = result.get("decision") or {}
    records = result.get("records") or {}
    verification_path = str(records.get("verification_path") or "")
    review_path = str(records.get("committee_review_path") or "")
    report_path = str(records.get("report_path") or "")

    release_text = read_text(ROOT / "docs" / "releases" / "v1.1-draft.md")
    verification_text = read_text(ROOT / "docs" / "verification" / "v1.1-draft.md")
    review_text = read_text(ROOT / "docs" / "committee_reviews" / "v1.1-draft.md")

    release_text = release_text.replace("Status: candidate.", "Status: released.")
    release_text = release_text.replace("Tag: pending live DeepSeek gate.", f"Tag: `{TAG}`")
    release_text += (
        "\n\n## Release Gate\n\n"
        f"- Cycle: `{cycle_id}`\n"
        f"- Decision: `{decision.get('status')}`\n"
        f"- Verification OK: `{decision.get('verification_ok')}`\n"
        f"- DeepSeek OK: `{decision.get('deepseek_ok')}`\n"
        f"- Committee OK: `{decision.get('committee_ok')}`\n"
        f"- Verification record: `{verification_path}`\n"
        f"- Committee review record: `{review_path}`\n"
        f"- Committee report: `{report_path}`\n"
    )

    verification_text = verification_text.replace(
        "Status: local verification passed; live DeepSeek gate pending.",
        "Status: released; local verification and live DeepSeek gate passed.",
    )
    verification_text += (
        "\n\n## Live Release Gate\n\n"
        f"- Cycle: `{cycle_id}`\n"
        f"- Decision: `{decision.get('status')}`\n"
        f"- DeepSeek OK: `{decision.get('deepseek_ok')}`\n"
        f"- Generated verification record: `{verification_path}`\n"
    )

    review_text = review_text.replace("Status: local candidate review.", "Status: released after live DeepSeek gate.")
    review_text += (
        "\n\n## Live DeepSeek Gate\n\n"
        f"- Cycle: `{cycle_id}`\n"
        f"- Decision: `{decision.get('status')}`\n"
        f"- Committee OK: `{decision.get('committee_ok')}`\n"
        f"- DeepSeek OK: `{decision.get('deepseek_ok')}`\n"
        f"- Generated review record: `{review_path}`\n"
        f"- Full report: `{report_path}`\n"
    )

    version_log = read_text(ROOT / "VERSION_LOG.md")
    version_log = version_log.replace(
        "| v1.1 | Candidate | 2026-06-20 | `(pending)` | Self-Iteration Practical Layer: no-write git checkpoint preview, Autopilot runtime-error visibility, resilient local record/loop/stage-plan writes, and explicit Phoenix self-review context. | `docs/verification/v1.1-draft.md` | `docs/committee_reviews/v1.1-draft.md` |",
        "| v1.1 | Released | 2026-06-20 | `v1.1` | Self-Iteration Practical Layer: no-write git checkpoint preview, Autopilot runtime-error visibility, resilient local record/loop/stage-plan writes, and explicit Phoenix self-review context. | `docs/verification/v1.1.md` | `docs/committee_reviews/v1.1-final.md` |",
    )
    version_log = version_log.replace(
        "- v1.1 local implementation and tests are passing; live DeepSeek release gate is still required before tag/release.",
        f"- v1.1 released after live DeepSeek gate `{cycle_id}`.",
    )

    outputs = [
        ROOT / "docs" / "releases" / "v1.1.md",
        ROOT / "docs" / "verification" / "v1.1.md",
        ROOT / "docs" / "committee_reviews" / "v1.1-final.md",
        ROOT / "VERSION_LOG.md",
    ]
    write_text(outputs[0], release_text)
    write_text(outputs[1], verification_text)
    write_text(outputs[2], review_text)
    write_text(outputs[3], version_log)
    return outputs


def commit_and_tag(paths: Iterable[Path]) -> None:
    rel_paths = [str(path.relative_to(ROOT).as_posix()) for path in paths]
    run_git(["add", "--", *rel_paths], check=True)
    diff = run_git(["diff", "--cached", "--quiet"])
    if diff.returncode == 0:
        raise RuntimeError("No release documentation changes were staged.")
    run_git(["commit", "-m", "feat: release phoenix v1.1 self-iteration layer"], check=True)
    run_git(["tag", "-a", TAG, "-m", "Phoenix v1.1: Self-Iteration Practical Layer"], check=True)


def main() -> int:
    try:
        ensure_tag_available()
        committee_config = load_config(ROOT / "committee_config.json")
        config = release_config(committee_config)
        runner = PhoenixAutopilot(ROOT, committee_config, ROOT / "committee_config.json", config)
        result = runner.run_cycle()
        require_gate_passed(result)
        changed = promote_release_docs(result)
        commit_and_tag(changed)
        print(
            json.dumps(
                {"status": "released", "tag": TAG, "cycle_id": result.get("cycle_id")}, ensure_ascii=False, indent=2
            )
        )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
