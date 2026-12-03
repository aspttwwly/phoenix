"""Public commands for discussion-only agent conversations."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from web.api.collaboration_models import Identifier, Text, VersionedRequest

ConversationRole = Literal["planner", "implementer", "reviewer", "acceptor"]


class AgentSessionRequest(VersionedRequest):
    role: ConversationRole
    profile_id: Identifier


class AgentMessageRequest(VersionedRequest):
    session_id: Identifier
    text: Text


class AgentRecoveryRequest(VersionedRequest):
    profile_id: Identifier
    reason: Text


class AgentCancelRequest(VersionedRequest):
    reason: str = Field(default="", max_length=20000)


class AgentUnknownResolutionRequest(VersionedRequest):
    decision: Literal["abandon"] = "abandon"
    reason: Text
