"""Patch Lab API router — propose, review, apply, verify, rollback."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from review_result import aggregate_review_results, review_report_instructions, review_subject_hash
from web.api.auth import verify_api_key
from web.api.deps import get_committee_runner
from web.api.models import PatchApplyRequest, PatchProposeRequest, PatchReviewRequest

router = APIRouter(tags=["patch"])


@router.post("/propose")
async def propose_patch(
    request: PatchProposeRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Generate a patch proposal.

    Uses the CommitteeRunner to analyze target files and produce a
    structured patch.  This is a simplified API entry point — the full
    Patch Lab workflow (with manifest, review, approval gates) is
    available via the Tkinter GUI.
    """
    runner = get_committee_runner()
    # Build a task description for the committee
    task = f"Review and propose changes to: {', '.join(request.target_files)}\n\nRequirement: {request.requirement}"
    payload = runner.run(
        task=task,
        mode="plan",
        model_aliases=request.model_aliases,
        files=request.target_files + (request.context_files or []),
        dry_run=False,
    )
    return {
        "status": "proposed",
        "run_id": payload["run_id"],
        "results": [
            {"alias": r["alias"], "ok": r["ok"], "output": r.get("output", "")} for r in payload.get("results", [])
        ],
        "report_path": payload["report_path"],
    }


@router.post("/review")
async def review_patch(
    request: PatchReviewRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Review a patch proposal using the committee."""
    if not request.diff.strip():
        raise HTTPException(status_code=422, detail={"code": "empty_diff", "message": "A non-empty diff is required."})
    runner = get_committee_runner()
    subject_hash = review_subject_hash({"kind": "patch_proposal", "diff": request.diff})
    evidence = {f"diff:{subject_hash}": "Exact submitted diff; this is a source review, not executed test evidence."}
    task = (
        "Review the following patch proposal for correctness and safety. "
        "Patch review does not authorize applying the patch or establish that tests passed.\n\n"
        f"```diff\n{request.diff}\n```\n\n"
        + review_report_instructions(subject_hash, evidence)
    )
    expected_participants = runner.expected_review_participants(request.model_aliases)
    payload = runner.run(
        task=task,
        mode="review",
        model_aliases=request.model_aliases,
        dry_run=False,
    )
    summary = aggregate_review_results(
        payload.get("results"),
        expected_subject_hash=subject_hash,
        evidence_refs=evidence,
        required_aliases=request.model_aliases or payload.get("models") or (),
        required_participants=expected_participants,
        dry_run=payload.get("dry_run") is not False,
    )
    return {"status": "reviewed", "run_id": payload.get("run_id", ""), **summary}


@router.post("/apply")
async def apply_patch(
    request: PatchApplyRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Apply a patch from a patch session.

    Note: Full apply workflow (with approval gates) should go through the
    GUI.  This endpoint provides a simplified apply for external tools.
    """
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "message": "Patch apply is not implemented by this API."},
    )


@router.post("/verify")
async def verify_patch(
    session_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Verify a patch session."""
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "message": "Patch verification is not implemented by this API."},
    )


@router.post("/rollback")
async def rollback_patch(
    session_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Rollback a patch session."""
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "message": "Patch rollback is not implemented by this API."},
    )
