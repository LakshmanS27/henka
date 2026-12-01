"""Untrusted model output is checked before conversion to shared domain records."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AIContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindingDraft(AIContract):
    title: str = Field(min_length=1, max_length=300)
    category: Literal[
        "contract",
        "functional",
        "api",
        "data",
        "security",
        "performance",
        "reliability",
        "integration",
        "testing",
    ]
    description: str = Field(min_length=1, max_length=6000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)
    affected_symbol_ids: list[str] = Field(default_factory=list, max_length=30)
    impact_path_ids: list[str] = Field(default_factory=list, max_length=20)
    conditions: list[str] = Field(min_length=1, max_length=10)
    recommended_action: str = Field(min_length=1, max_length=2000)
    impact: int | None = Field(default=None, ge=1, le=5)
    likelihood: int | None = Field(default=None, ge=1, le=5)
    scoring_reasons: list[str] = Field(default_factory=list, max_length=10)


class InvestigationOutput(AIContract):
    summary: str = Field(min_length=1, max_length=4000)
    findings: list[FindingDraft] = Field(default_factory=list, max_length=15)
    recommendations: list[str] = Field(default_factory=list, max_length=15)
    unresolved_questions: list[str] = Field(default_factory=list, max_length=15)


class VerificationDecision(AIContract):
    finding_id: str = Field(min_length=1, max_length=128)
    decision: Literal["accepted", "downgraded", "rejected", "unresolved"]
    reason: str = Field(min_length=1, max_length=2000)
    checked_evidence_ids: list[str] = Field(min_length=1, max_length=30)
    follow_up_question: str | None = Field(default=None, max_length=1000)


class VerificationOutput(AIContract):
    decisions: list[VerificationDecision] = Field(default_factory=list, max_length=45)


class AgentRecord(AIContract):
    role: str
    outcome: Literal["completed", "failed", "skipped"]
    reason: str = ""
    finding_count: int = 0
