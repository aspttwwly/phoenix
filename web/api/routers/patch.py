"""Patch Lab API router — propose, review, apply, verify, rollback."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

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
    runner = get_committee_runner()
    task = f"Review the following patch proposal for correctness and safety:\n\n```diff\n{request.diff}\n```"
    payload = runner.run(
        task=task,
        mode="review",
        model_aliases=request.model_aliases,
        dry_run=False,
    )
    reviews = []
    for r in payload.get("results", []):
        reviews.append(
            {
                "alias": r["alias"],
                "ok": r["ok"],
                "verdict": "APPROVE" if r["ok"] else "ISSUES",
                "output": r.get("output", ""),
            }
        )
    return {"status": "reviewed", "run_id": payload["run_id"], "reviews": reviews}


@router.post("/apply")
async def apply_patch(
    request: PatchApplyRequest,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Apply a patch from a patch session.

    Note: Full apply workflow (with approval gates) should go through the
    GUI.  This endpoint provides a simplified apply for external tools.
    """
    # This is a placeholder — full implementation requires ControlledPatchWorkflow
    return {"status": "not_implemented", "message": "Use the GUI for full patch apply workflow"}


@router.post("/verify")
async def verify_patch(
    session_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Verify a patch session."""
    return {"status": "not_implemented", "message": "Use the GUI for full patch verify workflow"}


@router.post("/rollback")
async def rollback_patch(
    session_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Rollback a patch session."""
    return {"status": "not_implemented", "message": "Use the GUI for full patch rollback workflow"}
