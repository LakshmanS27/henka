from __future__ import annotations

from datetime import datetime
from typing import Literal

from henka_contracts import AnalysisReport, ImpactPath, Relationship, Symbol
from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", from_attributes=True, json_schema_serialization_defaults_required=True
    )


class RepositoryCreate(Schema):
    path: str = Field(min_length=1, max_length=4096)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    data_policy: Literal["local_only", "cloud_allowed"] = "local_only"


class RepositoryView(Schema):
    id: str
    name: str
    path: str
    data_policy: str
    created_at: datetime


class InvestigationCreate(Schema):
    repository_id: str = Field(min_length=1, max_length=36)
    base: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)
    comparison: Literal["direct", "merge-base"] = "direct"
    mode: Literal["deterministic", "single-agent", "multi-agent"] = "deterministic"
    provider_profile_id: str | None = Field(default=None, max_length=120)
    max_depth: int = Field(default=3, ge=1, le=10)
    max_nodes: int = Field(default=1000, ge=1, le=10000)
    source_mode: Literal["committed", "working-tree"] = "committed"
    untracked_paths: list[str] = Field(default_factory=list, max_length=100)
    review_policy: Literal["quick", "standard", "deep"] = "standard"
    expected_capture_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class InvestigationView(Schema):
    id: str
    repository_id: str
    repository_name: str
    base: str
    target: str
    comparison: str
    mode: str
    provider_profile_id: str | None = None
    source_mode: Literal["committed", "working-tree"] = "committed"
    review_policy: Literal["quick", "standard", "deep"] = "standard"
    workspace_hash: str | None = None
    capture_hash: str | None = None
    input_hash: str | None = None
    status: str
    stage: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    error: str | None = None
    summary: str | None = None
    finding_count: int = 0
    risk_band: str | None = None
    report: AnalysisReport | None = None


class Page[T](Schema):
    items: list[T]
    next_cursor: str | None = None


class ProviderView(Schema):
    id: str
    provider: str
    model: str
    local: bool
    configured: bool
    context_window_tokens: int | None = None
    max_output_tokens: int | None = None
    supports_tools: bool = False
    structured_output: str | None = None


class PreviewChange(Schema):
    path: str
    status: str
    tracked: bool = True
    selected: bool = True


class PathExclusion(Schema):
    path: str
    reason: str


class ReviewForecast(Schema):
    basis: Literal["diff-metadata", "cached-analysis", "unavailable"]
    estimated_input_tokens: int | None = None
    estimated_output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    estimated_model_calls: int | None = None
    context_window_tokens: int | None = None
    max_packet_input_tokens: int | None = None
    coverage: Literal["bounded", "scope-limited", "no-changes", "unknown"] = "unknown"
    cache_available: bool = False
    limitations: list[str] = Field(default_factory=list)


class InvestigationPreview(Schema):
    source_mode: Literal["committed", "working-tree"]
    review_policy: Literal["quick", "standard", "deep"]
    base_sha: str
    target_sha: str
    changed_files: list[PreviewChange]
    excluded_paths: list[PathExclusion] = Field(default_factory=list)
    untracked_candidates: list[str] = Field(default_factory=list)
    capture_hash: str | None = None
    forecast: ReviewForecast
    provider_profile_id: str | None = None
    scope_warnings: list[str] = Field(default_factory=list)


class GraphView(Schema):
    nodes: list[Symbol]
    edges: list[Relationship]
    paths: list[ImpactPath]
    truncated: bool
    snapshot_id: str | None = None


class ErrorBody(Schema):
    code: str
    message: str


class HealthView(Schema):
    status: str
    version: str
    database: str | None = None
