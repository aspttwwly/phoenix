"""HTTP API router for Phoenix Research Studio (/api/collaboration/studio/*)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from collaboration.store import CollaborationStore
from web.api.collaboration_auth import CollaborationPrincipal, get_collaboration_owner
from web.api.collaboration_models import CollaborationRequest, Identifier, ShortText, Text
from web.api.deps import get_project_root
from web.api.routers.collaboration import (
    CollaborationWriteContext,
    collaboration_call,
    collaboration_write_context,
    get_collaboration_store,
)

router = APIRouter(tags=["studio"])


def get_studio_service(store: CollaborationStore = Depends(get_collaboration_store)) -> Any:
    from collaboration.studio_service import StudioService

    return collaboration_call(StudioService, store, get_project_root())


class StudioCreateQuestRequest(CollaborationRequest):
    template_id: ShortText | None = None
    title: str | None = Field(default=None, max_length=200)
    domain: str | None = Field(default=None, max_length=60)
    objective: str | None = Field(default=None, max_length=4000)
    acceptance_criteria: list[str] | None = None
    hard_constraints: list[str] | None = None
    freedom_space: list[str] | None = None
    cross_domain_lenses: list[str] | None = None
    verifier_id: ShortText | None = None
    verifier_config: dict[str, Any] | None = None
    gates: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=80)
    project_title: str | None = Field(default=None, max_length=200)
    stage_index: int | None = Field(default=None, ge=1, le=99)
    stage_milestone: str | None = Field(default=None, max_length=240)
    origin_platform: str | None = Field(default=None, max_length=80)
    origin_title: str | None = Field(default=None, max_length=200)
    origin_summary: str | None = Field(default=None, max_length=2000)


class StudioUpdateQuestRequest(CollaborationRequest):
    title: str | None = Field(default=None, max_length=200)
    domain: str | None = Field(default=None, max_length=60)
    objective: str | None = Field(default=None, max_length=4000)
    acceptance_criteria: list[str] | None = None
    hard_constraints: list[str] | None = None
    freedom_space: list[str] | None = None
    cross_domain_lenses: list[str] | None = None
    verifier_id: ShortText | None = None
    verifier_config: dict[str, Any] | None = None
    gates: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=80)
    project_title: str | None = Field(default=None, max_length=200)
    stage_index: int | None = Field(default=None, ge=1, le=99)
    stage_milestone: str | None = Field(default=None, max_length=240)
    origin_platform: str | None = Field(default=None, max_length=80)
    origin_title: str | None = Field(default=None, max_length=200)
    origin_summary: str | None = Field(default=None, max_length=2000)
    unfreeze: bool = False
    revision_reason: str | None = Field(default=None, max_length=500)
    actor: str | None = Field(default=None, max_length=80)
    lineage_stage_default: int | None = Field(default=None, ge=1, le=4)


class StudioProjectLifecycleRequest(CollaborationRequest):
    lifecycle_state: Literal["active", "concluded"]
    closure_outcome: Literal["", "falsified_terminated", "completed"] = ""
    closed_at: str | None = Field(default=None, max_length=64)
    closure_reason: str = Field(default="", max_length=1000)


class StudioPacketRequest(CollaborationRequest):
    role: Literal["diverge", "refine", "review", "examiner"] = "diverge"
    target_route_id: Identifier = "antigravity-gemini-4-neon"
    focus_note: str = Field(default="", max_length=2000)


class StudioImportProposalsRequest(CollaborationRequest):
    raw_text: str = Field(min_length=2, max_length=120000)
    source_label: ShortText = "Gemini 4 Neon · Antigravity"
    route_id: Identifier | None = None
    requested_model: str | None = Field(default=None, max_length=120)
    actual_model: str | None = Field(default=None, max_length=120)
    auto_verify: bool = True


class StudioGuidanceRequest(CollaborationRequest):
    route_id: Identifier
    role: Literal["diverge", "refine"] = "diverge"
    focus_note: str = Field(default="", max_length=2000)
    auto_verify: bool = True
    deterministic: bool = False
    seed: int | None = Field(default=None, ge=0, le=2147483647)


class StudioAutoLoopRequest(CollaborationRequest):
    diverger_route_ids: list[Identifier] = Field(min_length=1, max_length=6)
    reviewer_route_id: Identifier | None = None
    max_rounds: int | None = Field(default=None, ge=1, le=6)
    focus_note: str = Field(default="", max_length=2000)
    deterministic: bool = False
    seed: int | None = Field(default=None, ge=0, le=2147483647)
    prefix_affinity: bool = True


class StudioDeepSeekProbeRequest(CollaborationRequest):
    route_id: Identifier = "dsh-deepseek-flash"
    deterministic: bool = True
    seed: int = Field(default=42, ge=0, le=2147483647)
    quest_id: str | None = Field(default=None, max_length=80)


class StudioRejectDefinitionRequest(CollaborationRequest):
    reason: Text
    reviewer: ShortText = "local_owner"


class StudioSelectCandidateRequest(CollaborationRequest):
    selected: bool = True


class StudioForkCandidateRequest(CollaborationRequest):
    name: str = Field(default="", max_length=160)
    hypothesis_addendum: str = Field(default="", max_length=2000)
    mechanism_addendum: str = Field(default="", max_length=2000)
    failure_conditions: str = Field(default="", max_length=1000)
    reopen_condition: str = Field(default="", max_length=800)
    trunk_id: str = Field(default="", max_length=64)
    trunk_label: str = Field(default="", max_length=80)
    round_index: int | None = Field(default=None, ge=1, le=999)
    spec: dict[str, Any] | None = None
    spec_patch: dict[str, Any] | None = None
    auto_verify: bool = True


class StudioCreateCandidateRequest(CollaborationRequest):
    name: str = Field(min_length=1, max_length=160)
    hypothesis: str = Field(default="", max_length=2000)
    mechanism: str = Field(default="", max_length=2000)
    failure_conditions: str = Field(default="", max_length=1000)
    cross_domain_lens: str = Field(default="", max_length=120)
    trunk_id: str = Field(default="", max_length=64)
    trunk_label: str = Field(default="", max_length=80)
    round_index: int = Field(default=1, ge=1, le=999)
    parent_candidate_id: str = Field(default="", max_length=80)
    source_platform: str = Field(default="", max_length=80)
    spec: dict[str, Any] | None = None
    verdict_hint: str = Field(default="", max_length=32)
    auto_verify: bool = True


class StudioShadowLockRequest(CollaborationRequest):
    candidate_ids: list[Identifier] = Field(min_length=1, max_length=6)
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    label: str = Field(default="", max_length=120)


class StudioModelLifecycleRequest(CollaborationRequest):
    model_key: str = Field(min_length=1, max_length=80)
    status: Literal["active", "probation", "retired"]
    assigned_roles: list[Literal["diverge", "refine", "audit", "sentinel", "delivery"]] | None = None
    display_name: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=500)


class StudioModelCanaryRequest(CollaborationRequest):
    target_key: str = Field(default="typesafe-jev-sentinel", max_length=80)


class StudioCreateMemoryRequest(CollaborationRequest):
    kind: Literal["knowledge_card", "finding", "failure"] = "knowledge_card"
    domain: str = Field(default="general", max_length=60)
    quest_id: str | None = Field(default=None, max_length=80)
    title: ShortText
    summary: Text
    conclusion: str = Field(default="", max_length=120)
    scope: str = Field(default="", max_length=1000)
    reopen_conditions: str = Field(default="", max_length=1500)
    source_domain: str = Field(default="", max_length=120)
    target_domain: str = Field(default="", max_length=120)
    isomorphic_mapping: str = Field(default="", max_length=2000)
    failure_boundary: str = Field(default="", max_length=1500)
    tags: list[str] = Field(default_factory=list, max_length=12)
    evidence_ref: str = Field(default="", max_length=500)


class StudioGenerateExamRequest(CollaborationRequest):
    examiner_route_id: Identifier = "codex-astra-discussion"
    focus_note: str = Field(default="", max_length=2000)


class StudioSubmitAnswerRequest(CollaborationRequest):
    user_answer: str = Field(min_length=4, max_length=12000)
    examiner_route_id: Identifier | None = None


class StudioJevKeyRequest(CollaborationRequest):
    api_key: str | None = Field(default=None, max_length=512)
    clear: bool = False
    persist_windows_env: bool = True


class StudioJevEvaluateRequest(CollaborationRequest):
    model: str = Field(default="jev-latest", max_length=60)
    state: Any
    questions: dict[str, Any]
    timeout_seconds: float = Field(default=25.0, ge=3.0, le=60.0)


class StudioFactoryBackfillRequest(CollaborationRequest):
    max_candidates: int = Field(default=12, ge=1, le=20)


class StudioFactoryStageRequest(CollaborationRequest):
    stage: Literal["optimized", "blind"]
    optimizer_engine: str | None = Field(default=None, max_length=80)
    sealed_pool_name: str | None = Field(default=None, max_length=80)
    sealed_pool_sha256: str | None = Field(default=None, max_length=80)
    eval_window: str | None = Field(default=None, max_length=80)
    lookback_windows: str | None = Field(default=None, max_length=60)
    opt_objective: str | None = Field(default=None, max_length=24)
    cagr_pct: float | None = None
    sharpe: float | None = None
    max_drawdown: float | None = None
    calmar: float | None = None
    net_pnl_1_5x: float | None = None
    closed_trades: int | None = Field(default=None, ge=0)
    param_dof: int | None = Field(default=None, ge=0, le=50)
    artifact_ref: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=1000)
    allow_audit_override: bool = False
    override_reason: str | None = Field(default=None, max_length=300)


class StudioFactoryPromoteRequest(CollaborationRequest):
    promote: bool = True
    note: str = Field(default="", max_length=400)


class StudioFactoryBaselineRequest(CollaborationRequest):
    baseline_id: str | None = Field(default=None, max_length=64)
    strategy_uid: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    style_scope: Literal["osc", "left_osc", "left_trend", "right_trend", "all"] = "all"
    enabled: bool = True
    source_system: str | None = Field(default=None, max_length=80)
    live_run_id: str | None = Field(default=None, max_length=80)
    live_release_id: str | None = Field(default=None, max_length=80)
    as_of: str | None = Field(default=None, max_length=24)
    cost_basis: str | None = Field(default=None, max_length=24)
    includes_idle_etf: bool | None = None
    eval_basis: str | None = Field(default=None, max_length=40)
    beat_rule: Literal["sharpe", "return", "calmar", "strict_all"] = "sharpe"
    cagr_pct: float | None = None
    sharpe: float | None = None
    max_drawdown: float | None = None
    calmar: float | None = None
    dd_tolerance: float | None = Field(default=0.03, ge=0.0, le=20.0)
    release_history: list[dict[str, Any]] | None = None
    notes: str | None = Field(default=None, max_length=800)


class StudioFactoryBaselineTrackImportRequest(CollaborationRequest):
    records: list[dict[str, Any]] | None = None
    csv_text: str | None = Field(default=None, max_length=500000)
    source_candidate_id: str | None = Field(default=None, max_length=80)
    default_segment: Literal["STRICT_WFO_OOS", "PAPER_SHADOW", "LIVE_REAL", "IN_SAMPLE_REPLAY"] = "STRICT_WFO_OOS"
    default_release_id: str | None = Field(default="", max_length=80)
    merge_mode: Literal["replace", "append"] = "replace"


class StudioExchangeExportRequest(CollaborationRequest):
    candidate_id: str | None = Field(default=None, max_length=80)
    target_platform: str = Field(default="alibaba_bermuda_shared", max_length=80)
    include_pitfalls: bool = True
    include_consensus: bool = True
    custom_question: str = Field(default="", max_length=4000)
    stop_directives: str = Field(default="", max_length=4000)
    day_number: int | None = Field(default=None, ge=1, le=365)
    persist: bool = True
    save_to_local_dir: bool = False
    local_bermuda_dir: str = Field(default="", max_length=500)
    include_atmosphere_csv: bool = True
    include_zip: bool = False


class StudioExchangeExportFileRequest(StudioExchangeExportRequest):
    format: Literal["md", "json", "docx", "xlsx", "pptx", "pdf"] = "md"


class StudioExchangePreviewRequest(CollaborationRequest):
    raw_text: str = Field(min_length=1, max_length=300000)
    source_platform: str = Field(default="alibaba_bermuda", max_length=80)
    filename: str = Field(default="", max_length=200)
    day_number: int = Field(default=1, ge=1, le=365)


class StudioExchangeUploadFileItem(CollaborationRequest):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=36000000)


class StudioExchangeConsensusItem(CollaborationRequest):
    tag: str = Field(default="", max_length=24)
    title: str = Field(default="", max_length=160)
    card_type: str = Field(default="", max_length=40)
    node_ref: str = Field(default="", max_length=80)
    trunk_label: str = Field(default="", max_length=80)
    round_index: int = Field(default=1, ge=1, le=999)
    status_hint: str = Field(default="auto", max_length=24)
    parent_candidate_id: str = Field(default="", max_length=80)
    reopen_condition: str = Field(default="", max_length=800)
    source_filename: str = Field(default="", max_length=200)
    source_format: str = Field(default="", max_length=24)
    text: str = Field(default="", max_length=40000)


class StudioConsensusParseFilesRequest(CollaborationRequest):
    files: list[StudioExchangeUploadFileItem] = Field(min_length=1, max_length=30)
    day_number: int = Field(default=1, ge=1, le=365)


class StudioExchangeUploadPreviewRequest(CollaborationRequest):
    files: list[StudioExchangeUploadFileItem] = Field(default_factory=list, max_length=30)
    raw_text: str = Field(default="", max_length=300000)
    consensus_items: list[StudioExchangeConsensusItem] = Field(default_factory=list, max_length=30)
    source_platform: str = Field(default="alibaba_bermuda", max_length=80)
    day_number: int = Field(default=1, ge=1, le=365)


class StudioExchangeUploadImportRequest(StudioExchangeUploadPreviewRequest):
    parent_candidate_id: str = Field(default="", max_length=80)
    parent_checkpoint_id: str = Field(default="", max_length=80)
    verdict_state: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=500)
    auto_create_candidate: bool = True
    auto_verify: bool = True
    sync_consensus_memories: bool = True


class StudioExchangeMathAuditRequest(CollaborationRequest):
    raw_text: str = Field(default="", max_length=120000)
    latex_list: list[str] = Field(default_factory=list, max_length=40)
    candidate_id: str = Field(default="", max_length=80)
    extra_bounds: dict[str, list[float]] | None = None


class StudioExchangeReadinessRequest(CollaborationRequest):
    day_number: int = Field(default=1, ge=1, le=365)
    scope: Literal["ledger", "draft", "both"] = "both"
    checkpoint_ids: list[str] = Field(default_factory=list, max_length=20)
    candidate_id: str | None = Field(default=None, max_length=80)
    raw_text: str = Field(default="", max_length=300000)
    consensus_items: list[StudioExchangeConsensusItem] = Field(default_factory=list, max_length=30)
    files: list[StudioExchangeUploadFileItem] = Field(default_factory=list, max_length=20)
    extra_instruction: str = Field(default="", max_length=4000)
    local_bermuda_dir: str = Field(default="", max_length=500)
    include_pending_branches: bool = True
    include_local_workspace_files: bool = True


class StudioExchangeOrganizeTempRequest(StudioExchangeReadinessRequest):
    manual_assignments: dict[str, str] = Field(default_factory=dict)
    dry_run: bool = False


class StudioExchangeAiReviewRequest(StudioExchangeReadinessRequest):
    route_id: str = Field(min_length=1, max_length=120)
    reasoning_effort: str | None = Field(default=None, max_length=24)
    timeout_seconds: int | None = Field(default=None, ge=30, le=600)


class StudioExchangeImportRequest(CollaborationRequest):
    raw_text: str = Field(min_length=1, max_length=300000)
    source_platform: str = Field(default="alibaba_bermuda", max_length=80)
    filename: str = Field(default="", max_length=200)
    day_number: int = Field(default=1, ge=1, le=365)
    parent_candidate_id: str = Field(default="", max_length=80)
    parent_checkpoint_id: str = Field(default="", max_length=80)
    verdict_state: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=500)
    auto_create_candidate: bool = True
    auto_verify: bool = True


class StudioExchangeVerdictRequest(CollaborationRequest):
    verdict_state: Literal[
        "CONFIRMED",
        "THEORY_FALSIFIED",
        "EMPIRICAL_UNEXPLAINED",
        "DEFINITION_DRIFT",
        "PENDING_VERIFICATION",
    ]
    note: str = Field(default="", max_length=500)


class StudioDebateSeatRequest(CollaborationRequest):
    route_id: str = Field(min_length=1, max_length=120)
    platform_id: str = Field(default="", max_length=60)
    label: str = Field(default="", max_length=80)
    reasoning_effort: str | None = Field(default=None, max_length=24)


class StudioStartDebateRequest(CollaborationRequest):
    topic: str = Field(min_length=1, max_length=2000)
    proposers: list[StudioDebateSeatRequest] = Field(min_length=1, max_length=3)
    examiner: StudioDebateSeatRequest | None = None
    arbiter: StudioDebateSeatRequest | None = None
    max_rounds: int = Field(default=3, ge=1, le=10)
    pause_every_rounds: int = Field(default=1, ge=0, le=10)
    auto_verify_specs: bool = True
    stop_on_go: bool = False


class StudioDebatePauseRequest(CollaborationRequest):
    cancel: bool = False


class StudioDebateResumeRequest(CollaborationRequest):
    owner_note: str = Field(default="", max_length=6000)
    additional_rounds: int = Field(default=0, ge=0, le=10)
    resume: bool = True


class StudioDebateExportRequest(CollaborationRequest):
    format: Literal["md", "json", "csv", "docx", "png", "gif", "py", "zip"] = "zip"
    save_to_local: bool = True
    include_preview_media: bool = False


class StudioSaveDiaryRequest(CollaborationRequest):
    markdown: str = Field(min_length=1, max_length=400000)


class StudioAppendDiaryRequest(CollaborationRequest):
    day_label: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=160)
    bermuda_done: str = Field(default="", max_length=12000)
    we_done: str = Field(default="", max_length=12000)
    data_and_math: str = Field(default="", max_length=12000)
    ideas_and_conclusions: str = Field(default="", max_length=12000)
    next_targets: str = Field(default="", max_length=8000)
    auto_draft: bool = False
    persist: bool = True


@router.get("/bootstrap")
async def studio_bootstrap(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.bootstrap)


@router.get("/quests")
async def list_studio_quests(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    quests = collaboration_call(service.list_quests)
    projects = collaboration_call(service.list_projects, quests=quests)
    return {"quests": quests, "projects": projects}


@router.post("/projects/{project_id}/lifecycle")
async def update_studio_project_lifecycle(
    project_id: str,
    request: StudioProjectLifecycleRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    project = collaboration_call(
        service.update_project_lifecycle,
        project_id,
        lifecycle_state=request.lifecycle_state,
        closure_outcome=request.closure_outcome,
        closed_at=request.closed_at,
        closure_reason=request.closure_reason,
        actor=context.actor,
    )
    projects = collaboration_call(service.list_projects)
    return {"project": project, "projects": projects}


@router.post("/quests")
async def create_studio_quest(
    request: StudioCreateQuestRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {
        "quest": collaboration_call(
            service.create_quest,
            **request.model_dump(exclude_none=True),
            actor=context.actor,
        )
    }


@router.get("/quests/{quest_id}")
async def get_studio_quest(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_quest_detail, quest_id)


@router.patch("/quests/{quest_id}")
async def update_studio_quest(
    quest_id: str,
    request: StudioUpdateQuestRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"quest": collaboration_call(service.update_quest, quest_id, request.model_dump(exclude_none=True))}


@router.post("/quests/{quest_id}/freeze")
async def freeze_studio_quest(
    quest_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"quest": collaboration_call(service.freeze_quest, quest_id)}


@router.post("/quests/{quest_id}/guidance-packet")
async def export_studio_guidance_packet(
    quest_id: str,
    request: StudioPacketRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.export_guidance_packet,
        quest_id,
        role=request.role,
        target_route_id=request.target_route_id,
        focus_note=request.focus_note,
    )


@router.post("/quests/{quest_id}/import-proposals")
async def import_studio_proposals(
    quest_id: str,
    request: StudioImportProposalsRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.import_proposals,
        quest_id,
        raw_text=request.raw_text,
        source_label=request.source_label,
        route_id=request.route_id,
        requested_model=request.requested_model,
        actual_model=request.actual_model,
        auto_verify=request.auto_verify,
    )


@router.post("/quests/{quest_id}/guide")
async def run_studio_guidance(
    quest_id: str,
    request: StudioGuidanceRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.run_single_guidance,
        quest_id,
        route_id=request.route_id,
        role=request.role,
        focus_note=request.focus_note,
        auto_verify=request.auto_verify,
        deterministic=request.deterministic,
        seed=request.seed,
    )


@router.post("/quests/{quest_id}/auto-loop", status_code=202)
async def start_studio_auto_loop(
    quest_id: str,
    request: StudioAutoLoopRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {
        "run": collaboration_call(
            service.start_auto_loop,
            quest_id,
            diverger_route_ids=request.diverger_route_ids,
            reviewer_route_id=request.reviewer_route_id,
            max_rounds=request.max_rounds,
            focus_note=request.focus_note,
            deterministic=request.deterministic,
            seed=request.seed,
            prefix_affinity=request.prefix_affinity,
        )
    }


@router.get("/runs/{run_id}")
async def get_studio_run(
    run_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"run": collaboration_call(service.get_run, run_id)}


@router.post("/runs/{run_id}/cancel")
async def cancel_studio_run(
    run_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"run": collaboration_call(service.cancel_run, run_id)}


@router.post("/quests/{quest_id}/candidates/{candidate_id}/verify")
async def verify_studio_candidate(
    quest_id: str,
    candidate_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"candidate": collaboration_call(service.verify_candidate, quest_id, candidate_id)}


@router.post("/quests/{quest_id}/candidates/{candidate_id}/jev-sentinel")
async def run_studio_candidate_jev_sentinel(
    quest_id: str,
    candidate_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"candidate": collaboration_call(service.run_jev_sentinel_for_candidate, quest_id, candidate_id)}


@router.post("/quests/{quest_id}/candidates/{candidate_id}/reject-definition")
async def reject_studio_candidate_definition(
    quest_id: str,
    candidate_id: str,
    request: StudioRejectDefinitionRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {
        "candidate": collaboration_call(
            service.reject_candidate_definition,
            quest_id,
            candidate_id,
            reason=request.reason,
            reviewer=request.reviewer,
        )
    }


@router.get("/quests/{quest_id}/shadow")
async def list_studio_shadow_tracks(
    quest_id: str,
    _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"tracks": collaboration_call(service.shadow_tracks, quest_id)}


@router.post("/quests/{quest_id}/shadow/lock")
async def lock_studio_shadow_track(
    quest_id: str,
    request: StudioShadowLockRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {
        "track": collaboration_call(
            service.shadow_lock,
            quest_id,
            candidate_ids=list(request.candidate_ids),
            start_date=request.start_date,
            label=request.label,
        )
    }


@router.post("/quests/{quest_id}/shadow/{track_id}/refresh")
async def refresh_studio_shadow_track(
    quest_id: str,
    track_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"track": collaboration_call(service.shadow_refresh, quest_id, track_id)}


@router.post("/quests/{quest_id}/shadow/{track_id}/sync-data")
async def sync_studio_shadow_data(
    quest_id: str,
    track_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.shadow_sync_data, quest_id, track_id)


@router.get("/models/live")
async def get_studio_live_models(
    refresh: bool = Query(default=False),
    allow_network: bool = Query(default=True),
    _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.live_models, force_refresh=refresh, allow_network=allow_network)


@router.post("/models/refresh")
async def refresh_studio_live_models(
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.live_models, force_refresh=True, allow_network=True)


@router.get("/models/governance")
async def get_studio_model_governance(
    quest_id: str | None = Query(default=None, max_length=80),
    _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_model_governance, quest_id=quest_id)


@router.get("/lineage")
async def get_studio_lineage(
    quest_id: str | None = Query(default=None, max_length=80),
    scope: Literal["all", "quest"] = Query(default="all"),
    _owner: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_lineage_graph, quest_id=quest_id, scope=scope)


@router.post("/models/lifecycle")
async def update_studio_model_lifecycle(
    request: StudioModelLifecycleRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    record = collaboration_call(
        service.update_model_lifecycle,
        request.model_key,
        status=request.status,
        assigned_roles=request.assigned_roles,
        display_name=request.display_name,
        notes=request.notes,
    )
    return {"model": record}


@router.post("/quests/{quest_id}/models/canary")
async def run_studio_model_canary(
    quest_id: str,
    request: StudioModelCanaryRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.run_model_canary, quest_id, target_key=request.target_key)


@router.post("/quests/{quest_id}/candidates/{candidate_id}/select")
async def select_studio_candidate(
    quest_id: str,
    candidate_id: str,
    request: StudioSelectCandidateRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {
        "candidate": collaboration_call(
            service.toggle_select_candidate,
            quest_id,
            candidate_id,
            selected=request.selected,
        )
    }


@router.post("/quests/{quest_id}/candidates/manual")
async def create_studio_manual_candidate(
    quest_id: str,
    request: StudioCreateCandidateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.create_manual_candidate,
        quest_id,
        name=request.name,
        hypothesis=request.hypothesis,
        mechanism=request.mechanism,
        failure_conditions=request.failure_conditions,
        cross_domain_lens=request.cross_domain_lens,
        trunk_id=request.trunk_id,
        trunk_label=request.trunk_label,
        round_index=request.round_index,
        parent_candidate_id=request.parent_candidate_id,
        source_platform=request.source_platform,
        spec=request.spec,
        verdict_hint=request.verdict_hint,
        auto_verify=request.auto_verify,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/candidates/{candidate_id}/fork")
async def fork_studio_candidate(
    quest_id: str,
    candidate_id: str,
    request: StudioForkCandidateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.fork_or_reopen_candidate,
        quest_id,
        candidate_id,
        name=request.name,
        hypothesis_addendum=request.hypothesis_addendum,
        mechanism_addendum=request.mechanism_addendum,
        failure_conditions=request.failure_conditions,
        reopen_condition=request.reopen_condition,
        trunk_id=request.trunk_id,
        trunk_label=request.trunk_label,
        round_index=request.round_index,
        spec=request.spec,
        spec_patch=request.spec_patch,
        auto_verify=request.auto_verify,
        actor=context.actor,
    )


@router.get("/quests/{quest_id}/blueprint")
async def export_studio_blueprint(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.export_blueprint, quest_id)


@router.get("/quests/{quest_id}/factory")
async def get_studio_factory_overview(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"factory": collaboration_call(service.get_factory_overview, quest_id)}


@router.post("/quests/{quest_id}/factory/backfill-returns")
async def backfill_studio_factory_returns(
    quest_id: str,
    request: StudioFactoryBackfillRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.backfill_factory_returns, quest_id, max_candidates=request.max_candidates)


@router.post("/quests/{quest_id}/factory/pipeline/{candidate_id}/stage")
async def record_studio_factory_stage(
    quest_id: str,
    candidate_id: str,
    request: StudioFactoryStageRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    payload = request.model_dump(exclude_none=True)
    stage = payload.pop("stage")
    return collaboration_call(
        service.record_factory_pipeline_stage,
        quest_id,
        candidate_id,
        stage=stage,
        payload=payload,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/factory/pipeline/{candidate_id}/promote")
async def promote_studio_factory_candidate(
    quest_id: str,
    candidate_id: str,
    request: StudioFactoryPromoteRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.promote_factory_candidate,
        quest_id,
        candidate_id,
        promote=request.promote,
        note=request.note,
        actor=context.actor,
    )


@router.get("/quests/{quest_id}/factory/pipeline/{candidate_id}/handoff")
async def export_studio_factory_handoff(
    quest_id: str,
    candidate_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.export_candidate_handoff, quest_id, candidate_id)


@router.get("/quests/{quest_id}/factory/compare/{candidate_id}")
async def compare_studio_factory_candidate(
    quest_id: str,
    candidate_id: str,
    baseline_id: str | None = Query(default=None, max_length=64),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.compare_factory_candidate_baselines,
        quest_id,
        candidate_id,
        baseline_id=baseline_id,
    )


@router.get("/factory/baselines/discover-m600")
async def discover_studio_factory_m600_baselines(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.discover_factory_m600_baselines)


@router.get("/factory/baselines")
async def list_studio_factory_baselines(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"baselines": collaboration_call(service.list_factory_baselines)}


@router.post("/factory/baselines")
async def upsert_studio_factory_baseline(
    request: StudioFactoryBaselineRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.upsert_factory_baseline,
        request.model_dump(exclude_none=True),
        actor=context.actor,
    )


@router.post("/factory/baselines/{baseline_id}/import-track")
async def import_studio_factory_baseline_track(
    baseline_id: str,
    request: StudioFactoryBaselineTrackImportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.import_factory_baseline_track,
        baseline_id,
        request.model_dump(exclude_none=True),
        actor=context.actor,
    )


@router.delete("/factory/baselines/{baseline_id}")
async def delete_studio_factory_baseline(
    baseline_id: str,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.delete_factory_baseline, baseline_id)


@router.get("/memories")
async def list_studio_memories(
    domain: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    quest_id: str | None = Query(default=None),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"memories": collaboration_call(service.list_memories, domain=domain, kind=kind, quest_id=quest_id)}


@router.post("/memories")
async def create_studio_memory(
    request: StudioCreateMemoryRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"memory": collaboration_call(service.create_memory, **request.model_dump())}


@router.post("/memories/import-inverse")
async def import_inverse_studio_memories(
    quest_id: str | None = Query(default=None),
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.import_inverse_memories, quest_id=quest_id)


@router.post("/quests/{quest_id}/exams")
async def generate_studio_exam(
    quest_id: str,
    request: StudioGenerateExamRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.generate_learning_exam,
        quest_id,
        examiner_route_id=request.examiner_route_id,
        focus_note=request.focus_note,
    )


@router.post("/quests/{quest_id}/exams/{exam_id}/submit")
async def submit_studio_exam_answer(
    quest_id: str,
    exam_id: str,
    request: StudioSubmitAnswerRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.submit_learning_answer,
        quest_id,
        exam_id,
        user_answer=request.user_answer,
        examiner_route_id=request.examiner_route_id,
    )


@router.get("/jev/status")
async def get_studio_jev_status(
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
) -> dict[str, Any]:
    from runners.jev_client import jev_status

    return {"jev": collaboration_call(jev_status)}


@router.post("/jev/key")
async def configure_studio_jev_key(
    request: StudioJevKeyRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
) -> dict[str, Any]:
    from runners.jev_client import clear_jev_api_key, save_jev_api_key

    if request.clear:
        return {"jev": collaboration_call(clear_jev_api_key, persist_windows_env=request.persist_windows_env)}
    return {
        "jev": collaboration_call(
            save_jev_api_key,
            request.api_key or "",
            persist_windows_env=request.persist_windows_env,
        )
    }


@router.post("/jev/evaluate")
async def evaluate_studio_jev(
    request: StudioJevEvaluateRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
) -> dict[str, Any]:
    from runners.jev_client import evaluate_jev

    return {
        "result": collaboration_call(
            evaluate_jev,
            state=request.state,
            questions=request.questions,
            model=request.model,
            timeout_seconds=request.timeout_seconds,
        )
    }


@router.get("/deepseek/telemetry")
async def get_studio_deepseek_telemetry(
    quest_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=20, ge=1, le=100),
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_deepseek_telemetry, quest_id=quest_id, limit=limit)


@router.post("/deepseek/probe-cache")
async def probe_studio_deepseek_cache(
    request: StudioDeepSeekProbeRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.probe_deepseek_prefix_cache,
        route_id=request.route_id,
        deterministic=request.deterministic,
        seed=request.seed,
        quest_id=request.quest_id,
    )


@router.get("/quests/{quest_id}/exchange")
async def get_studio_exchange_ledger(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.list_research_exchange, quest_id)


@router.post("/quests/{quest_id}/exchange/export")
async def export_studio_exchange_packet(
    quest_id: str,
    request: StudioExchangeExportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.export_research_exchange,
        quest_id,
        candidate_id=request.candidate_id,
        target_platform=request.target_platform,
        include_pitfalls=request.include_pitfalls,
        include_consensus=request.include_consensus,
        custom_question=request.custom_question,
        stop_directives=request.stop_directives,
        day_number=request.day_number,
        persist=request.persist,
        save_to_local_dir=request.save_to_local_dir,
        local_bermuda_dir=request.local_bermuda_dir,
        include_atmosphere_csv=request.include_atmosphere_csv,
        include_zip=request.include_zip,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/export-bundle")
async def export_studio_exchange_bundle(
    quest_id: str,
    request: StudioExchangeExportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.export_research_exchange,
        quest_id,
        candidate_id=request.candidate_id,
        target_platform=request.target_platform,
        include_pitfalls=request.include_pitfalls,
        include_consensus=request.include_consensus,
        custom_question=request.custom_question,
        stop_directives=request.stop_directives,
        day_number=request.day_number,
        persist=request.persist,
        save_to_local_dir=True,
        local_bermuda_dir=request.local_bermuda_dir,
        include_atmosphere_csv=request.include_atmosphere_csv,
        include_zip=True,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/export-file")
async def export_studio_exchange_file(
    quest_id: str,
    request: StudioExchangeExportFileRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.export_research_exchange_file,
        quest_id,
        fmt=request.format,
        candidate_id=request.candidate_id,
        target_platform=request.target_platform,
        include_pitfalls=request.include_pitfalls,
        include_consensus=request.include_consensus,
        custom_question=request.custom_question,
        stop_directives=request.stop_directives,
        day_number=request.day_number,
        persist=request.persist,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/preview-import")
async def preview_studio_exchange_import(
    quest_id: str,
    request: StudioExchangePreviewRequest,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.preview_research_exchange_import,
        quest_id,
        raw_text=request.raw_text,
        source_platform=request.source_platform,
        filename=request.filename,
        day_number=request.day_number,
    )


@router.post("/quests/{quest_id}/exchange/parse-consensus-files")
async def parse_studio_consensus_files(
    quest_id: str,
    request: StudioConsensusParseFilesRequest,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.parse_consensus_files,
        quest_id,
        files=[f.model_dump() for f in request.files],
        day_number=request.day_number,
    )


@router.post("/quests/{quest_id}/exchange/upload-preview")
async def preview_studio_exchange_upload(
    quest_id: str,
    request: StudioExchangeUploadPreviewRequest,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.preview_research_exchange_upload,
        quest_id,
        files=[f.model_dump() for f in request.files],
        raw_text=request.raw_text,
        consensus_items=[c.model_dump() for c in request.consensus_items],
        source_platform=request.source_platform,
        day_number=request.day_number,
    )


@router.post("/quests/{quest_id}/exchange/upload-import")
async def import_studio_exchange_upload(
    quest_id: str,
    request: StudioExchangeUploadImportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.import_research_exchange_upload,
        quest_id,
        files=[f.model_dump() for f in request.files],
        raw_text=request.raw_text,
        consensus_items=[c.model_dump() for c in request.consensus_items],
        source_platform=request.source_platform,
        day_number=request.day_number,
        parent_candidate_id=request.parent_candidate_id,
        parent_checkpoint_id=request.parent_checkpoint_id,
        verdict_state=request.verdict_state,
        note=request.note,
        auto_create_candidate=request.auto_create_candidate,
        auto_verify=request.auto_verify,
        sync_consensus_memories=request.sync_consensus_memories,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/math-audit")
async def audit_studio_exchange_math(
    quest_id: str,
    request: StudioExchangeMathAuditRequest,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.audit_research_equations,
        quest_id,
        raw_text=request.raw_text,
        latex_list=request.latex_list,
        candidate_id=request.candidate_id,
        extra_bounds=request.extra_bounds,
    )


@router.post("/quests/{quest_id}/exchange/import")
async def import_studio_exchange_derivation(
    quest_id: str,
    request: StudioExchangeImportRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.import_research_exchange,
        quest_id,
        raw_text=request.raw_text,
        source_platform=request.source_platform,
        filename=request.filename,
        day_number=request.day_number,
        parent_candidate_id=request.parent_candidate_id,
        parent_checkpoint_id=request.parent_checkpoint_id,
        verdict_state=request.verdict_state,
        note=request.note,
        auto_create_candidate=request.auto_create_candidate,
        auto_verify=request.auto_verify,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/{checkpoint_id}/verdict")
async def update_studio_exchange_verdict(
    quest_id: str,
    checkpoint_id: str,
    request: StudioExchangeVerdictRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.update_research_exchange_verdict,
        quest_id,
        checkpoint_id,
        verdict_state=request.verdict_state,
        note=request.note,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/exchange/readiness-check")
async def check_studio_exchange_readiness(
    quest_id: str,
    request: StudioExchangeReadinessRequest,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.inspect_research_exchange_readiness,
        quest_id,
        day_number=request.day_number,
        scope=request.scope,
        checkpoint_ids=request.checkpoint_ids,
        candidate_id=request.candidate_id,
        raw_text=request.raw_text,
        consensus_items=[item.model_dump() for item in request.consensus_items],
        files=[item.model_dump() for item in request.files],
        extra_instruction=request.extra_instruction,
        local_bermuda_dir=request.local_bermuda_dir,
        include_pending_branches=request.include_pending_branches,
        include_local_workspace_files=request.include_local_workspace_files,
    )


@router.post("/quests/{quest_id}/exchange/organize-temp")
async def organize_studio_exchange_temp(
    quest_id: str,
    request: StudioExchangeOrganizeTempRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.organize_bermuda_temp_files,
        quest_id,
        day_number=request.day_number,
        scope=request.scope,
        checkpoint_ids=request.checkpoint_ids,
        candidate_id=request.candidate_id,
        raw_text=request.raw_text,
        consensus_items=[item.model_dump() for item in request.consensus_items],
        files=[item.model_dump() for item in request.files],
        extra_instruction=request.extra_instruction,
        local_bermuda_dir=request.local_bermuda_dir,
        include_pending_branches=request.include_pending_branches,
        include_local_workspace_files=request.include_local_workspace_files,
        manual_assignments=request.manual_assignments,
        dry_run=request.dry_run,
    )


@router.post("/quests/{quest_id}/exchange/ai-review")
async def review_studio_exchange_with_model(
    quest_id: str,
    request: StudioExchangeAiReviewRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.review_research_exchange_with_model,
        quest_id,
        route_id=request.route_id,
        day_number=request.day_number,
        scope=request.scope,
        checkpoint_ids=request.checkpoint_ids,
        candidate_id=request.candidate_id,
        raw_text=request.raw_text,
        consensus_items=[item.model_dump() for item in request.consensus_items],
        files=[item.model_dump() for item in request.files],
        extra_instruction=request.extra_instruction,
        local_bermuda_dir=request.local_bermuda_dir,
        include_pending_branches=request.include_pending_branches,
        include_local_workspace_files=request.include_local_workspace_files,
        reasoning_effort=request.reasoning_effort,
        timeout_seconds=request.timeout_seconds,
        actor=context.actor,
    )


@router.get("/quests/{quest_id}/diary")
async def get_studio_research_diary(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(service.get_research_diary, quest_id)


@router.put("/quests/{quest_id}/diary")
async def save_studio_research_diary(
    quest_id: str,
    request: StudioSaveDiaryRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.save_research_diary,
        quest_id,
        markdown=request.markdown,
        actor=context.actor,
    )


@router.post("/quests/{quest_id}/diary/append")
async def append_studio_research_diary(
    quest_id: str,
    request: StudioAppendDiaryRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.append_research_diary_entry,
        quest_id,
        day_label=request.day_label,
        title=request.title,
        bermuda_done=request.bermuda_done,
        we_done=request.we_done,
        data_and_math=request.data_and_math,
        ideas_and_conclusions=request.ideas_and_conclusions,
        next_targets=request.next_targets,
        auto_draft=request.auto_draft,
        persist=request.persist,
        actor=context.actor,
    )


@router.get("/quests/{quest_id}/debates")
async def list_studio_debates(
    quest_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"debates": collaboration_call(service.list_debates, quest_id)}


@router.post("/quests/{quest_id}/debates")
async def start_studio_debate(
    quest_id: str,
    request: StudioStartDebateRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    debate = collaboration_call(
        service.start_debate,
        quest_id,
        topic=request.topic,
        proposers=[s.model_dump() for s in request.proposers],
        examiner=request.examiner.model_dump() if request.examiner else None,
        arbiter=request.arbiter.model_dump() if request.arbiter else None,
        max_rounds=request.max_rounds,
        pause_every_rounds=request.pause_every_rounds,
        auto_verify_specs=request.auto_verify_specs,
        stop_on_go=request.stop_on_go,
        actor=context.actor,
    )
    return {"debate": debate}


@router.get("/debates/{debate_id}")
async def get_studio_debate(
    debate_id: str,
    _principal: CollaborationPrincipal = Depends(get_collaboration_owner),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"debate": collaboration_call(service.get_debate, debate_id)}


@router.post("/debates/{debate_id}/pause")
async def pause_studio_debate(
    debate_id: str,
    request: StudioDebatePauseRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return {"debate": collaboration_call(service.pause_or_cancel_debate, debate_id, cancel=request.cancel)}


@router.post("/debates/{debate_id}/resume")
async def resume_studio_debate(
    debate_id: str,
    request: StudioDebateResumeRequest,
    context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    debate = collaboration_call(
        service.interject_and_resume_debate,
        debate_id,
        owner_note=request.owner_note,
        additional_rounds=request.additional_rounds,
        resume=request.resume,
        actor=context.actor,
    )
    return {"debate": debate}


@router.post("/debates/{debate_id}/export")
async def export_studio_debate(
    debate_id: str,
    request: StudioDebateExportRequest,
    _context: CollaborationWriteContext = Depends(collaboration_write_context),
    service: Any = Depends(get_studio_service),
) -> dict[str, Any]:
    return collaboration_call(
        service.export_debate_artifact,
        debate_id,
        export_format=request.format,
        save_to_local=request.save_to_local,
        include_preview_media=request.include_preview_media,
    )
