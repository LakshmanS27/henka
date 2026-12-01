"""Infrastructure-independent schemas shared by the CLI, workers, and AI layer."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.0"
ANALYZER_VERSION = "0.1.0"


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", validate_assignment=True, json_schema_serialization_defaults_required=True
    )


class AnalysisMode(StrEnum):
    DETERMINISTIC = "deterministic"
    SINGLE_AGENT = "single-agent"
    MULTI_AGENT = "multi-agent"


class ResolutionState(StrEnum):
    RESOLVED_STATIC = "resolved_static"
    CANDIDATE = "candidate"
    UNRESOLVED = "unresolved"


class FindingStatus(StrEnum):
    CONFIRMED = "confirmed"
    SUPPORTED_RISK = "supported-risk"
    HYPOTHESIS = "hypothesis"
    UNRESOLVED = "unresolved"
    REJECTED = "rejected"


class AnalysisLimits(Contract):
    max_depth: int = Field(default=3, ge=1, le=10)
    max_files: int = Field(default=5000, ge=1, le=20000)
    max_file_bytes: int = Field(default=500_000, ge=1024, le=5_000_000)
    max_total_bytes: int = Field(default=50_000_000, ge=1024, le=200_000_000)
    max_nodes: int = Field(default=1000, ge=1, le=10000)
    max_edges: int = Field(default=5000, ge=1, le=50000)
    max_consumers: int = Field(default=100, ge=1, le=1000)
    timeout_seconds: float = Field(default=120, gt=0, le=1800)


class AnalysisRequest(Contract):
    repo: str = Field(min_length=1, max_length=4096)
    base: str = Field(default="main", min_length=1, max_length=256)
    target: str = Field(default="HEAD", min_length=1, max_length=256)
    comparison: Literal["direct", "merge-base"] = "direct"
    source_mode: Literal["committed", "working-tree"] = "committed"
    untracked_paths: list[str] = Field(default_factory=list, max_length=100)
    mode: AnalysisMode = AnalysisMode.DETERMINISTIC
    limits: AnalysisLimits = Field(default_factory=AnalysisLimits)
    source_roots: list[str] = Field(default_factory=lambda: [".", "src"], max_length=20)


class SourceLocation(Contract):
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    start_column: int = Field(default=0, ge=0)
    end_column: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def ordered_span(self) -> SourceLocation:
        if self.end_line < self.start_line:
            raise ValueError("end_line must not precede start_line")
        return self


class Snapshot(Contract):
    id: str
    commit_sha: str
    tree_sha: str = ""
    label: Literal["base", "target"]
    kind: Literal["git", "workspace"] = "git"
    content_hash: str | None = None
    base_commit_sha: str | None = None
    file_count: int = 0
    parsed_count: int = 0
    skipped_files: list[str] = Field(default_factory=list)


class Symbol(Contract):
    id: str
    snapshot_id: str
    path: str
    qualified_name: str
    name: str
    kind: Literal["module", "function", "async_function", "class", "method", "async_method"]
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    signature: str = ""
    syntax_hash: str = ""
    is_test: bool = False
    parent_id: str | None = None
    docstring: str | None = None


class Evidence(Contract):
    id: str
    snapshot_id: str
    commit_sha: str
    source_kind: Literal["git", "workspace"] = "git"
    blob_sha: str
    path: str
    symbol_id: str | None = None
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    kind: str
    snippet: str
    snippet_hash: str
    description: str = ""
    source_tool: str = "ast"
    reliability: Literal["observed", "inferred", "candidate"] = "observed"
    redacted: bool = False


class Relationship(Contract):
    id: str
    snapshot_id: str
    source_id: str
    target_id: str | None = None
    target_name: str = ""
    relation: Literal["calls", "imports", "inherits", "contains", "references", "tests"]
    resolution: ResolutionState
    resolution_method: str
    evidence_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class FileChange(Contract):
    status: Literal["added", "modified", "deleted", "renamed", "type_changed"]
    old_path: str | None = None
    new_path: str | None = None
    additions: int = 0
    deletions: int = 0


class ChangedSymbol(Contract):
    id: str
    base_symbol_id: str | None = None
    target_symbol_id: str | None = None
    change_kind: Literal["added", "modified", "deleted", "renamed"]
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


class ImpactPath(Contract):
    id: str
    snapshot_id: str
    changed_symbol_id: str
    consumer_symbol_id: str
    symbol_ids: list[str]
    relationship_ids: list[str]
    depth: int = Field(ge=1)
    resolution: ResolutionState = ResolutionState.RESOLVED_STATIC


class TestAssessment(Contract):
    id: str
    symbol_id: str
    path: str
    name: str
    relation_method: str
    status: Literal["identified", "inspected", "recommended", "collected", "executed"] = "inspected"
    assertions: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    related_symbol_ids: list[str] = Field(default_factory=list)
    recommended_scenarios: list[str] = Field(default_factory=list)
    execution_artifact_id: str | None = None


class Finding(Contract):
    id: str
    title: str = Field(min_length=1, max_length=300)
    category: str
    status: FindingStatus = FindingStatus.SUPPORTED_RISK
    confidence: Literal["high", "medium", "low"] = "medium"
    description: str = Field(min_length=1, max_length=12000)
    conditions: list[str] = Field(default_factory=list, max_length=30)
    recommended_action: str = Field(min_length=1, max_length=4000)
    affected_symbol_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    impact_path_ids: list[str] = Field(default_factory=list)
    impact: int | None = Field(default=None, ge=1, le=5)
    likelihood: int | None = Field(default=None, ge=1, le=5)
    risk_score: int | None = Field(default=None, ge=1, le=25)
    risk_band: Literal["low", "moderate", "high", "critical", "unknown"] = "unknown"
    scoring_reasons: list[str] = Field(default_factory=list)
    source: Literal["deterministic", "ai"] = "deterministic"
    verification_status: Literal["pending", "validated", "downgraded", "rejected", "unresolved"] = (
        "pending"
    )
    verification_notes: list[str] = Field(default_factory=list)


class Scope(Contract):
    analyzed_files: int = 0
    skipped_files: list[str] = Field(default_factory=list)
    parse_errors: list[str] = Field(default_factory=list)
    unresolved_calls: int = 0
    candidate_calls: int = 0
    truncated: bool = False
    stop_reasons: list[str] = Field(default_factory=list)
    frontier_count: int = 0
    languages: list[str] = Field(default_factory=lambda: ["python"])


class UsageRecord(Contract):
    provider: str
    model: str
    role: str = "investigator"
    request_id: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0)
    duration_seconds: float = Field(default=0, ge=0)
    attempt: int = Field(default=1, ge=1)
    status: str = "completed"


class AnalysisReport(Contract):
    schema_version: str = SCHEMA_VERSION
    analyzer_version: str = ANALYZER_VERSION
    id: str
    repository_path: str
    base_ref: str
    target_ref: str
    base_sha: str
    target_sha: str
    effective_base_sha: str
    comparison: Literal["direct", "merge-base"] = "direct"
    mode: AnalysisMode = AnalysisMode.DETERMINISTIC
    source_mode: Literal["committed", "working-tree"] = "committed"
    workspace_hash: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    summary: str
    snapshots: list[Snapshot] = Field(default_factory=list)
    changed_files: list[FileChange] = Field(default_factory=list)
    changed_symbols: list[ChangedSymbol] = Field(default_factory=list)
    symbols: list[Symbol] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    impact_paths: list[ImpactPath] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    tests: list[TestAssessment] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    scope: Scope = Field(default_factory=Scope)
    usage: list[UsageRecord] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ToolResult(Contract):
    schema_version: str = SCHEMA_VERSION
    tool_call_id: str
    snapshot_id: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    truncated: bool = False
    next_cursor: str | None = None
    limitations: list[str] = Field(default_factory=list)
    error: str | None = None
