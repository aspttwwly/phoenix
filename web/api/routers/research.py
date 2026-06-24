"""Research API router — manage research projects and memory."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from web.api.auth import verify_api_key
from web.api.deps import get_research_store
from web.api.models import EvidenceCreate, HypothesisCreate, ResearchProjectCreate

router = APIRouter(tags=["research"])


@router.get("/projects")
async def list_projects(
    _key: str | None = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """List all research projects."""
    store = get_research_store()
    projects = store.list_projects()
    return [
        {"project_id": p.get("project_id", ""), "name": p.get("name", ""), "description": p.get("description", "")}
        for p in projects
    ]


@router.post("/projects")
async def create_project(
    project: ResearchProjectCreate,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Create a new research project."""
    store = get_research_store()
    project_id = store.create_project(project.name, project.description)
    return {"status": "created", "project_id": project_id}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get full details of a research project."""
    store = get_research_store()
    project = store.load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project {project_id} not found")
    return project


@router.post("/projects/{project_id}/hypotheses")
async def add_hypothesis(
    project_id: str,
    hypothesis: HypothesisCreate,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Add a hypothesis to a research project."""
    store = get_research_store()
    record_id = store.add_hypothesis(project_id, hypothesis.claim, confidence=hypothesis.confidence)
    return {"status": "added", "record_id": record_id}


@router.post("/projects/{project_id}/evidence")
async def add_evidence(
    project_id: str,
    evidence: EvidenceCreate,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Add evidence to a research project."""
    store = get_research_store()
    record_id = store.add_evidence(project_id, evidence.finding, supports=evidence.supports)
    return {"status": "added", "record_id": record_id}
