"""Pydantic request/response models for the Phoenix API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

# ── Run models ───────────────────────────────────────────────────────


class RunRequest(BaseModel):
    """Request body to start a new committee run."""

    task: str = Field(..., description="The task description or prompt")
    mode: str = Field("review", description="Run mode: review, plan, or debug")
    model_aliases: list[str] | None = Field(None, description="Model aliases to use (None = all configured)")
    files: list[str] | None = Field(None, description="File paths to attach as context")
    dry_run: bool = Field(False, description="If true, show routing but don't call models")


class ModelCallResultResponse(BaseModel):
    """Single model call result within a run."""

    alias: str
    provider: str
    model: str
    role_id: str
    role_name: str
    ok: bool
    error: str = ""
    elapsed_seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    output: str = ""


class CostSummaryResponse(BaseModel):
    """Cost summary for a run."""

    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    per_model: dict[str, Any] = {}


class RunResponse(BaseModel):
    """Response for a completed committee run."""

    run_id: str
    mode: str
    task: str
    dry_run: bool
    elapsed_seconds: float
    models: list[str]
    results: list[ModelCallResultResponse]
    report_path: str
    cost_summary: CostSummaryResponse
    routing: list[dict[str, Any]] = []


class RunListItem(BaseModel):
    """Compact run summary for list views."""

    run_id: str
    mode: str
    task: str
    dry_run: bool
    elapsed_seconds: float
    models: list[str]
    success_count: int
    failure_count: int
    total_cost_usd: float
    total_tokens: int


# ── Report models ────────────────────────────────────────────────────


class ReportEntry(BaseModel):
    """Structured report index entry."""

    run_id: str
    timestamp: datetime | None = None
    task: str
    mode: str
    models: list[str]
    dry_run: bool
    elapsed_seconds: float
    total_cost_usd: float
    total_tokens: int
    success_count: int
    failure_count: int
    report_path: str | None = None
    committee_json_path: str


class ReportSearchRequest(BaseModel):
    """Search parameters for report index."""

    query: str = ""
    mode: str = ""
    dry_run: bool | None = None


# ── Metrics models ───────────────────────────────────────────────────


class RunMetricsResponse(BaseModel):
    """Aggregate run metrics."""

    total_runs: int
    successful_runs: int
    failed_runs: int
    dry_run_count: int
    success_rate: float
    avg_elapsed_seconds: float
    total_elapsed_seconds: float
    total_tokens: int
    avg_tokens_per_run: int
    total_cost_usd: float
    avg_cost_per_run: float


class ModelMetricsResponse(BaseModel):
    """Per-model metrics."""

    alias: str
    model: str
    provider: str
    call_count: int
    success_count: int
    failure_count: int
    success_rate: float
    avg_elapsed_seconds: float
    total_tokens: int
    total_cost_usd: float


class ModeMetricsResponse(BaseModel):
    """Per-mode metrics."""

    mode: str
    run_count: int
    avg_elapsed_seconds: float
    avg_tokens: int
    avg_cost_usd: float


class DashboardSummaryResponse(BaseModel):
    """Complete dashboard summary."""

    runs: RunMetricsResponse
    models: list[ModelMetricsResponse]
    modes: list[ModeMetricsResponse]


# ── Config models ────────────────────────────────────────────────────


class ProviderConfig(BaseModel):
    """Provider configuration."""

    type: str = "openai_compatible"
    base_url: str = ""
    api_key: str = ""
    api_key_env: str = ""
    api_key_file: str = ""
    timeout_seconds: int = 120
    local: bool = False


class ModelConfig(BaseModel):
    """Model configuration."""

    provider: str
    model: str
    roles: list[str] = []
    temperature: float = 0.2
    max_tokens: int = 2048
    tags: list[str] = []


class RoleConfig(BaseModel):
    """Role configuration."""

    name: str
    prompt: str = ""


# ── Patch models ─────────────────────────────────────────────────────


class PatchProposeRequest(BaseModel):
    """Request to generate a patch proposal."""

    target_files: list[str]
    requirement: str
    model_aliases: list[str] | None = None
    context_files: list[str] | None = None


class PatchReviewRequest(BaseModel):
    """Request to review a patch proposal."""

    diff: str
    model_aliases: list[str] | None = None


class PatchApplyRequest(BaseModel):
    """Request to apply a patch."""

    session_id: str


# ── Autopilot models ─────────────────────────────────────────────────


class AutopilotStartRequest(BaseModel):
    """Request to start an autopilot loop."""

    stage_plan_id: str | None = None
    model_aliases: list[str] | None = None
    max_cycles: int = 5


class AutopilotStatusResponse(BaseModel):
    """Current autopilot status."""

    running: bool
    current_cycle: int = 0
    max_cycles: int = 0
    stage_plan_id: str = ""
    last_action: str = ""
    execution_available: bool = False
    message: str = ""


# ── Research models ──────────────────────────────────────────────────


class ResearchProjectCreate(BaseModel):
    """Request to create a research project."""

    name: str
    description: str = ""


class HypothesisCreate(BaseModel):
    """Request to add a hypothesis."""

    claim: str
    confidence: str = "low"


class EvidenceCreate(BaseModel):
    """Request to add evidence."""

    finding: str
    supports: str = ""


# ── WebSocket models ─────────────────────────────────────────────────


class WSMessage(BaseModel):
    """WebSocket message format."""

    type: str  # "progress", "status", "error", "complete"
    stage: str = ""
    status: str = ""
    message: str = ""
    data: dict[str, Any] = {}
