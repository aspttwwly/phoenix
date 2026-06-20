from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List

from model_committee import load_config
from phoenix_autopilot import PhoenixAutopilot, load_autopilot_config


ROOT = Path(__file__).resolve().parent
LOCAL_ONLY_DIRTY_PATHS = {
    "autopilot_config.json",
    "committee_config.json",
    "committee_config.local.json",
    "deepseek_api_key.txt",
}
RUNTIME_DIRTY_PREFIXES = (
    ".model_committee_backups/",
    "captures/",
    "chat_sessions/",
    "patch_sessions/",
    "provider_health/",
    "runs/",
    "stage_plans/",
)
RELEASE_RELEVANT_SUFFIXES = (
    ".bat",
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".ts",
    ".tsx",
    ".yaml",
    ".yml",
)


def run_git(args: List[str], check: bool = False) -> subprocess.CompletedProcess[str]:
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


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def normalize_status_path(raw: str) -> str:
    path = raw[3:].strip()
    if " -> " in path:
        path = path.split(" -> ", 1)[1].strip()
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    return path.replace("\\", "/")


def is_release_relevant_dirty_path(path: str) -> bool:
    if not path:
        return False
    if path in LOCAL_ONLY_DIRTY_PATHS:
        return False
    if path.startswith(RUNTIME_DIRTY_PREFIXES):
        return False
    suffix = Path(path).suffix.lower()
    return suffix in RELEASE_RELEVANT_SUFFIXES


def ensure_release_workspace_ready(version: str) -> None:
    status = run_git(["status", "--porcelain=v1", "--untracked-files=all"], check=True).stdout.splitlines()
    dirty = sorted(
        {
            normalize_status_path(line)
            for line in status
            if is_release_relevant_dirty_path(normalize_status_path(line))
        }
    )
    if dirty:
        formatted = "\n".join(f"- {path}" for path in dirty)
        raise RuntimeError(
            "Release workspace has uncommitted candidate files. "
            "Commit the candidate implementation before running the release gate.\n"
            f"Relevant dirty paths:\n{formatted}"
        )


def find_deepseek_models(config: Dict[str, Any]) -> List[str]:
    providers = config.get("providers", {})
    aliases: List[str] = []
    for alias, model in config.get("models", {}).items():
        provider_id = str(model.get("provider") or "")
        marker = f"{alias} {provider_id} {model.get('model', '')} {providers.get(provider_id, {}).get('base_url', '')}".lower()
        if "deepseek" in marker:
            aliases.append(alias)
    return aliases


def release_config(version: str, committee_config: Dict[str, Any]) -> Dict[str, Any]:
    config = load_autopilot_config(ROOT / "autopilot_config.json")
    deepseek_models = find_deepseek_models(committee_config)
    if not deepseek_models:
        raise RuntimeError("No DeepSeek model alias is configured.")
    config.update(
        {
            "active_stage": version,
            "target_version": version,
            "stage_plan_id": f"{version}-autonomous-rd-loop",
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


def require_gate_passed(result: Dict[str, Any]) -> None:
    decision = result.get("decision") or {}
    if (
        decision.get("status") == "PASS"
        and decision.get("verification_ok")
        and decision.get("deepseek_ok")
        and decision.get("committee_ok")
    ):
        return
    print(
        json.dumps(
            {
                "decision": decision,
                "records": result.get("records"),
                "runtime_errors": result.get("runtime_errors"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    raise RuntimeError("Release gate did not pass. No official docs, commit, or tag were created.")


def ensure_draft_exists(version: str) -> None:
    required = [
        ROOT / "docs" / "releases" / f"{version}-draft.md",
        ROOT / "docs" / "verification" / f"{version}-draft.md",
        ROOT / "docs" / "committee_reviews" / f"{version}-draft.md",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("Missing draft release files: " + ", ".join(missing))


def ensure_tag_available(version: str) -> None:
    existing = run_git(["tag", "--list", version], check=True).stdout.strip()
    if existing:
        raise RuntimeError(f"Git tag already exists: {version}")


def promote_text(version: str, kind: str, text: str, result: Dict[str, Any]) -> str:
    cycle_id = str(result.get("cycle_id") or "")
    decision = result.get("decision") or {}
    records = result.get("records") or {}
    text = text.replace(f"Phoenix {version} Candidate Notes", f"Phoenix {version} Release Notes")
    text = text.replace(f"Phoenix {version} Candidate Verification", f"Phoenix {version} Verification")
    text = text.replace(f"Phoenix {version} Candidate Committee Review", f"Phoenix {version} Committee Review")
    text = text.replace("Status: candidate.", "Status: released.")
    text = text.replace("Status: local candidate review.", "Status: released after live DeepSeek gate.")
    text = text.replace("Status: local candidate verification passed; live DeepSeek gate pending.", "Status: released; local verification and live DeepSeek gate passed.")
    text = text.replace("Status: local candidate verification pending final full run.", "Status: released; local verification and live DeepSeek gate passed.")
    text = text.replace("Tag: pending live DeepSeek gate.", f"Tag: `{version}`")
    text = text.replace("- Live DeepSeek release gate: pending.", "- Live DeepSeek release gate: PASS.")
    text = text.replace("- Live DeepSeek release gate: pending", "- Live DeepSeek release gate: PASS")
    text = text.replace("- Live DeepSeek gate and committee acceptance for official " + version + " release.", "")
    text = text.replace("- Live DeepSeek acceptance.", "- Live DeepSeek acceptance: PASS.")
    text = text.replace("- Run live DeepSeek release gate.", "- Live DeepSeek release gate: PASS.")
    text = text.replace("- Run live DeepSeek acceptance.", "- Live DeepSeek acceptance: PASS.")
    text = text.replace("- Run full local verification.", "- Full local verification: PASS.")
    text = text.replace("- Promote draft evidence to official " + version + " release files.", "")
    text = text.replace("- Create git commit and tag `" + version + "` after the release gate passes.", "")
    text = text.replace("- Commit and tag `" + version + "` only after the live gate passes.", "")

    section = "Release Gate"
    if kind == "verification":
        section = "Live Release Gate"
    elif kind == "review":
        section = "Live DeepSeek Gate"

    return (
        text.rstrip()
        + f"\n\n## {section}\n\n"
        + f"- Cycle: `{cycle_id}`\n"
        + f"- Decision: `{decision.get('status')}`\n"
        + f"- Verification OK: `{decision.get('verification_ok')}`\n"
        + f"- DeepSeek OK: `{decision.get('deepseek_ok')}`\n"
        + f"- Committee OK: `{decision.get('committee_ok')}`\n"
        + f"- Verification record: `{records.get('verification_path')}`\n"
        + f"- Committee review record: `{records.get('committee_review_path')}`\n"
        + f"- Committee report: `{records.get('report_path')}`\n"
    )


def promote_version_log(version: str, cycle_id: str) -> Path:
    path = ROOT / "VERSION_LOG.md"
    lines = read_text(path).splitlines()
    updated: List[str] = []
    replaced = False
    for line in lines:
        if line.startswith(f"| {version} | Candidate |"):
            parts = line.split("|")
            if len(parts) >= 8:
                parts[2] = " Released "
                parts[4] = f" `{version}` "
                parts[6] = f" `docs/verification/{version}.md` "
                parts[7] = f" `docs/committee_reviews/{version}-final.md` "
                line = "|".join(parts)
                replaced = True
        updated.append(line)
    if not replaced:
        raise RuntimeError(f"VERSION_LOG.md does not contain a candidate row for {version}.")
    updated.append(f"- {version} released after live DeepSeek gate `{cycle_id}`.")
    write_text(path, "\n".join(updated))
    return path


def promote_release_docs(version: str, result: Dict[str, Any]) -> List[Path]:
    ensure_draft_exists(version)
    cycle_id = str(result.get("cycle_id") or "")
    outputs = [
        ROOT / "docs" / "releases" / f"{version}.md",
        ROOT / "docs" / "verification" / f"{version}.md",
        ROOT / "docs" / "committee_reviews" / f"{version}-final.md",
    ]
    write_text(outputs[0], promote_text(version, "release", read_text(ROOT / "docs" / "releases" / f"{version}-draft.md"), result))
    write_text(outputs[1], promote_text(version, "verification", read_text(ROOT / "docs" / "verification" / f"{version}-draft.md"), result))
    write_text(outputs[2], promote_text(version, "review", read_text(ROOT / "docs" / "committee_reviews" / f"{version}-draft.md"), result))
    outputs.append(promote_version_log(version, cycle_id))
    return outputs


def commit_and_tag(version: str, paths: Iterable[Path]) -> None:
    rel_paths = [str(path.relative_to(ROOT).as_posix()) for path in paths]
    run_git(["add", "--", *rel_paths], check=True)
    diff = run_git(["diff", "--cached", "--quiet"])
    if diff.returncode == 0:
        raise RuntimeError("No release documentation changes were staged.")
    subject = f"feat: release phoenix {version}"
    run_git(["commit", "-m", subject], check=True)
    message = f"Phoenix {version}: Release gate accepted"
    run_git(["tag", "-a", version, "-m", message], check=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a Phoenix live DeepSeek release gate.")
    parser.add_argument("version", help="Version tag to release, for example v1.2")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    version = str(args.version).strip()
    if not version.startswith("v"):
        print("ERROR: version must look like v1.2", file=sys.stderr)
        return 1
    try:
        ensure_release_workspace_ready(version)
        ensure_tag_available(version)
        committee_config = load_config(ROOT / "committee_config.json")
        config = release_config(version, committee_config)
        runner = PhoenixAutopilot(ROOT, committee_config, ROOT / "committee_config.json", config)
        result = runner.run_cycle()
        require_gate_passed(result)
        changed = promote_release_docs(version, result)
        commit_and_tag(version, changed)
        print(json.dumps({"status": "released", "tag": version, "cycle_id": result.get("cycle_id")}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
