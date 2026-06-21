from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List

from phoenix_release import PhoenixReleasePreflight


ROOT = Path(__file__).resolve().parent
DEFAULT_COMPILE_MODULES = [
    "release_gate.py",
    "release_v1_1_gate.py",
    "candidate_commit.py",
    "model_committee.py",
    "model_committee_gui.py",
    "model_committee_patch.py",
    "model_committee_patch_engine.py",
    "model_committee_patch_engine_files.py",
    "model_committee_patch_engine_queue.py",
    "model_committee_patch_engine_evidence.py",
    "phoenix_autopilot.py",
    "phoenix_patch_plan.py",
    "phoenix_reliability.py",
    "phoenix_release.py",
    "phoenix_research.py",
    "phoenix_routing.py",
    "phoenix_stage_plan.py",
]
DEFAULT_TEST_MODULES = [
    "tests.test_candidate_commit",
    "tests.test_model_committee_gui",
    "tests.test_model_committee_patch",
    "tests.test_model_committee_patch_engine",
    "tests.test_model_committee_patch_engine_evidence",
    "tests.test_phoenix_autopilot",
    "tests.test_phoenix_patch_plan",
    "tests.test_phoenix_reliability",
    "tests.test_phoenix_release",
    "tests.test_phoenix_research",
    "tests.test_phoenix_routing",
    "tests.test_phoenix_stage_plan",
]


def run_command(args: List[str], cwd: Path = ROOT) -> Dict[str, Any]:
    proc = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, check=False)
    return {
        "command": args,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def run_git(args: List[str], check: bool = False) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if check and completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout or f"git {' '.join(args)} failed").strip())
    return completed


def validate_candidate(version: str, preflight: Dict[str, Any]) -> List[str]:
    blockers: List[str] = []
    if not version.startswith("v"):
        blockers.append("Target version must look like v1.5.")
    if preflight.get("tag_exists"):
        blockers.append(f"Git tag already exists: {version}")
    missing_drafts = [
        item.get("path")
        for item in (preflight.get("draft_paths") or {}).values()
        if not item.get("exists")
    ]
    if missing_drafts:
        blockers.append("Missing draft release files: " + ", ".join(str(item) for item in missing_drafts))
    if not preflight.get("dirty", {}).get("release_relevant"):
        blockers.append("No release-relevant candidate files are dirty; nothing to commit.")
    return blockers


def run_local_verification() -> List[Dict[str, Any]]:
    return [
        run_command([sys.executable, "-m", "py_compile", *DEFAULT_COMPILE_MODULES]),
        run_command([sys.executable, "-m", "unittest", *DEFAULT_TEST_MODULES]),
    ]


def stage_paths(paths: Iterable[str]) -> None:
    clean = [str(path) for path in paths if str(path).strip()]
    if not clean:
        raise RuntimeError("No candidate paths to stage.")
    run_git(["add", "--", *clean], check=True)


def commit_candidate(version: str, message: str = "", verify: bool = True) -> Dict[str, Any]:
    preflight_runner = PhoenixReleasePreflight(ROOT)
    preflight = preflight_runner.evaluate(version)
    candidate_paths = list(preflight.get("dirty", {}).get("release_relevant") or [])
    blockers = validate_candidate(version, preflight)
    if blockers:
        return {
            "status": "blocked",
            "version": version,
            "blockers": blockers,
            "preflight": preflight,
        }

    verification: List[Dict[str, Any]] = []
    if verify:
        verification = run_local_verification()
        failed = [item for item in verification if not item.get("ok")]
        if failed:
            return {
                "status": "blocked",
                "version": version,
                "blockers": ["Local verification failed."],
                "verification": verification,
                "preflight": preflight,
            }

    stage_paths(candidate_paths)
    staged = run_git(["diff", "--cached", "--name-only"], check=True).stdout.splitlines()
    if not staged:
        return {
            "status": "blocked",
            "version": version,
            "blockers": ["No files were staged for candidate commit."],
            "verification": verification,
            "preflight": preflight,
        }
    subject = message.strip() or f"feat: prepare phoenix {version} candidate"
    run_git(["commit", "-m", subject], check=True)
    commit = run_git(["rev-parse", "--short", "HEAD"], check=True).stdout.strip()
    postflight = preflight_runner.evaluate(version)
    return {
        "status": "committed",
        "version": version,
        "commit": commit,
        "message": subject,
        "staged_paths": staged,
        "verification": verification,
        "preflight_before": preflight,
        "preflight_after": postflight,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify and commit a Phoenix release candidate implementation.")
    parser.add_argument("version", help="Version to commit, for example v1.5")
    parser.add_argument("--message", default="", help="Commit message. Defaults to a Phoenix candidate message.")
    parser.add_argument("--no-verify", action="store_true", help="Skip local compile and unittest verification.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = commit_candidate(args.version.strip(), message=args.message, verify=not args.no_verify)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "committed" else 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
