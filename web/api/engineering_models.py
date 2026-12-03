"""Strict public commands for the manually triggered engineering workflow."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, model_validator

from web.api.collaboration_models import CollaborationRequest, Identifier, Text, VersionedRequest


class PrepareWorkspacePayload(CollaborationRequest):
    adapter_id: Literal["recoverable_sample_v1", "research_integrity_pilot_v1", "mr_ex01_v1", "mr_ex02_v1", "mr_ex03_v1"]


class CreateProposalPayload(CollaborationRequest):
    patch_text: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200000)]
    base_delivery_id: Identifier
    source: Text = "manual"
    linked_finding_ids: list[Identifier] = Field(default_factory=list, max_length=200)


class ProposalDecisionPayload(CollaborationRequest):
    proposal_id: Identifier
    reason: Text


class ApplyProposalPayload(CollaborationRequest):
    proposal_id: Identifier


class ExperimentPayload(CollaborationRequest):
    method_id: Literal["fixed_prices_costs_v1"]
    reason: Text


class DeliveryPayload(CollaborationRequest):
    delivery_id: Identifier


class BacktestPayload(DeliveryPayload):
    experiment_id: Identifier


class ModelAssessmentPayload(DeliveryPayload):
    profile_id: Identifier


class FindingResponse(CollaborationRequest):
    finding_id: Identifier
    status: Literal["fixed", "disputed", "needs_decision"]
    explanation: Text
    resolution_kind: Literal["code_change", "additional_evidence"] = "code_change"


class ReworkPayload(CollaborationRequest):
    review_id: Identifier
    reason: Text
    finding_responses: list[FindingResponse] = Field(default_factory=list, max_length=200)


class RollbackPayload(DeliveryPayload):
    reason: Text


class ModelProposalPayload(CollaborationRequest):
    profile_id: Identifier
    instruction: Text


class EngineeringUnknownResolutionRequest(VersionedRequest):
    reason: Text


_PAYLOADS = {
    "prepare_workspace": PrepareWorkspacePayload,
    "create_proposal": CreateProposalPayload,
    "approve_proposal": ProposalDecisionPayload,
    "reject_proposal": ProposalDecisionPayload,
    "apply_proposal": ApplyProposalPayload,
    "register_experiment": ExperimentPayload,
    "run_tests": DeliveryPayload,
    "run_backtest": BacktestPayload,
    "request_review": ModelAssessmentPayload,
    "request_rework": ReworkPayload,
    "request_acceptance": ModelAssessmentPayload,
    "rollback": RollbackPayload,
    "request_model_proposal": ModelProposalPayload,
}


class EngineeringCommandRequest(VersionedRequest):
    action: Literal[
        "prepare_workspace", "create_proposal", "approve_proposal", "reject_proposal", "apply_proposal",
        "register_experiment", "run_tests", "run_backtest", "request_review", "request_rework",
        "request_acceptance", "rollback", "request_model_proposal",
    ]
    payload: dict[str, Any]

    @model_validator(mode="after")
    def validate_action_payload(self) -> EngineeringCommandRequest:
        original = self.payload
        self.payload = _PAYLOADS[self.action].model_validate(original).model_dump()
        if self.action == "request_rework":
            # Keep legacy command identities stable when the new optional
            # classification was not explicitly supplied by the owner.
            for before, after in zip(original.get("finding_responses", []), self.payload["finding_responses"]):
                if "resolution_kind" not in before:
                    after.pop("resolution_kind", None)
        return self
