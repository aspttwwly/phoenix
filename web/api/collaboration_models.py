"""Strict request contracts for the manual collaboration workflow."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=20000)]
Identifier = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
ShortText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=512)]
Version = Annotated[int, Field(strict=True, ge=0)]


class CollaborationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VersionedRequest(CollaborationRequest):
    expected_version: Version


class ProjectCreateRequest(CollaborationRequest):
    name: ShortText
    description: str = Field(default="", max_length=20000)


class GoalContent(CollaborationRequest):
    objective: Text
    success_criteria: list[Text] = Field(min_length=1, max_length=100)
    constraints: list[Text] = Field(default_factory=list, max_length=100)


class GoalRevisionRequest(VersionedRequest):
    content: GoalContent


class TaskCreateRequest(CollaborationRequest):
    project_id: Identifier
    title: ShortText
    description: str = Field(default="", max_length=20000)


class PlanContent(CollaborationRequest):
    objective: Text
    allowed_paths: list[Text] = Field(min_length=1, max_length=200)
    forbidden_paths: list[Text] = Field(default_factory=list, max_length=200)
    acceptance_criteria: list[Text] = Field(min_length=1, max_length=100)
    steps: list[Text] = Field(default_factory=list, max_length=100)


class PlanRevisionRequest(VersionedRequest):
    content: PlanContent


class ApprovalRequest(VersionedRequest):
    subject_type: Literal["goal", "plan"]
    revision_id: Identifier
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=20000)


class MessageRequest(VersionedRequest):
    role: Literal["planner", "implementer", "reviewer", "acceptor"]
    text: Text


class ReportArtifact(CollaborationRequest):
    label: ShortText
    reference: Text
    sha256: Annotated[str, StringConstraints(pattern=r"^[A-Fa-f0-9]{64}$")] | None = None


class ReportImportRequest(VersionedRequest):
    kind: Literal["implementation", "review", "acceptance", "research"]
    text: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200000)]
    source: str = Field(default="manual", max_length=20000)
    declared_verdict: Literal["pass", "rework", "needs_decision", "unverified"] = "unverified"
    subject_report_id: Identifier | None = None
    artifacts: list[ReportArtifact] = Field(default_factory=list, max_length=100)


class TaskActionRequest(VersionedRequest):
    action: Literal[
        "begin_manual_work",
        "submit_for_review",
        "request_rework",
        "submit_for_acceptance",
        "archive",
        "adopt_current_goal",
        "engineering_accept",
    ]
    reason: str = Field(default="", max_length=20000)
    completion_kind: Literal["manual_record", "negative_research", "stopped"] | None = None


class InboxCreateRequest(CollaborationRequest):
    text: Text
    project_id: Identifier | None = None


class InboxPromoteRequest(VersionedRequest):
    project_id: Identifier
