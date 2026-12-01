"""Read-only source admission preview; forecasting performs no model requests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from henka_contracts import AnalysisLimits, AnalysisReport

from henka_backend.api.schemas import (
    InvestigationCreate,
    InvestigationPreview,
    PathExclusion,
    PreviewChange,
    ReviewForecast,
)
from henka_backend.application.errors import ApplicationError
from henka_backend.application.providers import configured_profile
from henka_backend.bootstrap.settings import Settings


def preview_source(request: InvestigationCreate, path: Path) -> dict[str, Any]:
    from henka_analysis.snapshots.git import GitRepository

    limits = AnalysisLimits(max_depth=request.max_depth, max_nodes=request.max_nodes)
    try:
        if request.source_mode == "working-tree":
            from henka_analysis import preview_working_tree

            preview = preview_working_tree(
                path,
                base=request.base,
                untracked_paths=request.untracked_paths,
                limits=limits,
                comparison=request.comparison,
            )
            return {
                "base_sha": preview["base_sha"],
                "target_sha": preview["head_sha"],
                "capture_hash": preview["capture_hash"],
                "changed_files": preview["changed_files"],
                "excluded_paths": preview.get("exclusions", []),
                "untracked_candidates": preview.get("untracked_candidates", []),
                "scope_warnings": preview.get("scope", {}).get("warnings", []),
            }
        if request.untracked_paths:
            raise ApplicationError(
                "invalid_source_selection",
                "Untracked files can only be selected for working changes",
                422,
            )
        reader = GitRepository(path, timeout=30)
        base, target = reader.resolve(request.base), reader.resolve(request.target)
        effective_base = (
            reader.merge_base(base, target) if request.comparison == "merge-base" else base
        )
        changes, excluded = [], []
        for item in reader.changed_files(effective_base, target):
            supported = item["path"].endswith(".py")
            changes.append(
                {
                    "path": item["path"],
                    "status": item["status"],
                    "tracked": True,
                    "selected": supported,
                }
            )
            if not supported:
                excluded.append(
                    {
                        "path": item["path"],
                        "reason": "Unsupported file type; Python structural analysis only",
                    }
                )
        return {
            "base_sha": base,
            "target_sha": target,
            "capture_hash": None,
            "changed_files": changes,
            "excluded_paths": excluded,
            "untracked_candidates": [],
            "scope_warnings": [
                "This preview lists changed paths; dependency resolution and test discovery occur during investigation."
            ],
        }
    except (ValueError, OSError) as exc:
        if getattr(exc, "code", None) == "sparse_worktree_unsupported":
            raise ApplicationError(
                "sparse_worktree_unsupported",
                "Working changes require a full Git checkout. Sparse or skip-worktree files cannot be captured reliably; use committed revisions or a full checkout.",
                422,
            ) from exc
        raise ApplicationError(
            "source_preview_failed",
            "Source changes could not be previewed consistently. Check the revisions and selected paths, then retry.",
            422,
        ) from exc


def review_forecast(
    request: InvestigationCreate,
    settings: Settings,
    source: dict[str, Any],
    *,
    cached_report: AnalysisReport | None = None,
) -> ReviewForecast:
    selected = sum(item.get("selected", True) for item in source["changed_files"])
    coverage: Literal["bounded", "scope-limited", "no-changes", "unknown"] = (
        "no-changes"
        if not source["changed_files"]
        else "scope-limited"
        if source["excluded_paths"]
        else "bounded"
    )
    if request.mode == "deterministic":
        return ReviewForecast(
            basis="diff-metadata",
            estimated_input_tokens=0,
            estimated_output_tokens=0,
            estimated_cost_usd=0,
            estimated_model_calls=0,
            coverage=coverage,
            limitations=[
                "Deterministic mode makes no model calls. Structural coverage is established during analysis."
            ],
        )
    profile_id = request.provider_profile_id or settings.default_provider_profile
    if not profile_id:
        return ReviewForecast(
            basis="unavailable",
            coverage=coverage,
            limitations=["Select a configured provider profile to preview token and cost limits."],
        )
    try:
        from henka_ai.review import plan_review
        from henka_ai.review.policy import bounded_profile, get_policy, output_limit

        profile = configured_profile(profile_id, settings)
        policy = get_policy(request.review_policy)
        effective_profile = bounded_profile(profile, policy)
        output_per_call = output_limit(profile, policy)
        input_cap = min(
            effective_profile.max_input_tokens_per_request or profile.context_window_tokens,
            profile.context_window_tokens - output_per_call - profile.context_safety_margin_tokens,
        )
        if cached_report is not None:
            planned = plan_review(
                cached_report, profile=profile, review_policy=request.review_policy
            )
            estimate = planned["estimate"]
            return ReviewForecast(
                basis="cached-analysis",
                estimated_input_tokens=estimate["input_tokens_upper_bound"],
                estimated_output_tokens=estimate["output_tokens_upper_bound"],
                estimated_cost_usd=estimate.get("estimated_cost_upper_usd"),
                estimated_model_calls=estimate["max_model_calls"],
                context_window_tokens=profile.context_window_tokens,
                max_packet_input_tokens=max(0, input_cap),
                coverage=coverage,
                cache_available=True,
                limitations=[
                    "Upper bounds use cached immutable analysis and current review policy; actual cache hits and usage are determined at execution."
                ],
            )
        budget = policy.limits(None)
        calls = budget.model_calls if selected else 0
        input_tokens = min(budget.input_tokens, calls * max(0, input_cap))
        output_tokens = min(budget.output_tokens, calls * output_per_call)
        cost = None
        if (
            profile.input_price_per_million is not None
            and profile.output_price_per_million is not None
        ):
            cost = min(
                budget.max_cost_usd,
                (
                    input_tokens * profile.input_price_per_million
                    + output_tokens * profile.output_price_per_million
                )
                / 1_000_000,
            )
        warnings = [
            "Pre-index budget ceiling, not predicted usage. Actual impact paths, evidence packets, token counts, and coverage are established during investigation."
        ]
        if cost is None:
            warnings.append(
                "Monetary cost is unavailable for this profile; token, context, call, and time limits still apply."
            )
        return ReviewForecast(
            basis="diff-metadata",
            estimated_input_tokens=input_tokens,
            estimated_output_tokens=output_tokens,
            estimated_cost_usd=cost,
            estimated_model_calls=calls,
            context_window_tokens=profile.context_window_tokens,
            max_packet_input_tokens=max(0, input_cap),
            coverage=coverage,
            limitations=warnings,
        )
    except (ImportError, ValueError, KeyError, TypeError) as exc:
        return ReviewForecast(
            basis="unavailable",
            coverage=coverage,
            limitations=[
                f"Provider or review planning is unavailable ({type(exc).__name__}); no inference was performed."
            ],
        )


def build_preview(
    request: InvestigationCreate,
    settings: Settings,
    source: dict[str, Any],
    cached_report: AnalysisReport | None = None,
) -> InvestigationPreview:
    return InvestigationPreview(
        source_mode=request.source_mode,
        review_policy=request.review_policy,
        base_sha=source["base_sha"],
        target_sha=source["target_sha"],
        capture_hash=source["capture_hash"],
        changed_files=[PreviewChange.model_validate(item) for item in source["changed_files"]],
        excluded_paths=[PathExclusion.model_validate(item) for item in source["excluded_paths"]],
        untracked_candidates=source["untracked_candidates"],
        forecast=review_forecast(request, settings, source, cached_report=cached_report),
        provider_profile_id=request.provider_profile_id or settings.default_provider_profile,
        scope_warnings=source["scope_warnings"],
    )
