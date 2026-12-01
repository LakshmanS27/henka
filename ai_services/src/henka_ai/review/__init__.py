"""Budgeted change-group review planning and explicit coverage."""

from __future__ import annotations

from typing import Any

from henka_contracts import AnalysisReport

from henka_ai.budgets import BudgetLimits, BudgetManager
from henka_ai.config import ProviderProfile
from henka_ai.review.groups import change_groups
from henka_ai.review.policy import bounded_profile, get_policy, output_limit


def plan_review(
    report: AnalysisReport,
    *,
    profile: ProviderProfile,
    review_policy: str = "standard",
    budget: BudgetLimits | None = None,
    critic_profile: ProviderProfile | None = None,
    embedding_profile: ProviderProfile | None = None,
) -> dict[str, Any]:
    policy = get_policy(review_policy)
    limits = policy.limits(budget)
    profile = bounded_profile(profile, policy)
    groups = change_groups(report)
    output = output_limit(profile, policy)
    input_cap = min(
        profile.max_input_tokens_per_request or profile.context_window_tokens,
        profile.context_window_tokens - output - profile.context_safety_margin_tokens,
    )
    # Every planned group leaves capacity for an analyst and an independent critic.
    selected_count = min(
        len(groups),
        policy.max_groups,
        limits.model_calls // 2,
        limits.output_tokens // (2 * output),
        limits.input_tokens // (2 * max(1, min(input_cap, 8192))),
    )
    selected = groups[:selected_count]
    calls = 2 * len(selected)
    cost_profiles = [
        profile,
        critic_profile or profile,
        *([embedding_profile] if embedding_profile else []),
    ]
    priced = all(
        p.input_price_per_million is not None and p.output_price_per_million is not None
        for p in cost_profiles
    )
    highest_price = profile.model_copy(
        update={
            "input_price_per_million": max(p.input_price_per_million or 0 for p in cost_profiles),
            "output_price_per_million": max(p.output_price_per_million or 0 for p in cost_profiles),
        }
    )
    cost = (
        min(
            limits.max_cost_usd,
            BudgetManager.price(highest_price, limits.input_tokens, limits.output_tokens),
        )
        if priced
        else None
    )
    return {
        "version": 1,
        "policy": review_policy,
        "groups": groups,
        "selected_group_ids": [g["id"] for g in selected],
        "candidate_group_ids": [g["id"] for g in groups[: policy.max_groups * 4]],
        "coverage": {
            "total_groups": len(groups),
            "selected_groups": len(selected),
            "deferred_groups": len(groups) - len(selected),
            "changed_symbols": len(report.changed_symbols),
        },
        "limits": limits.model_dump(mode="json"),
        "estimate": {
            "min_model_calls": 0,
            "max_model_calls": limits.model_calls,
            "planned_model_calls": calls,
            "input_tokens_upper_bound": limits.input_tokens,
            "output_tokens_upper_bound": limits.output_tokens,
            "estimated_cost_upper_usd": cost,
            "budget_ceiling_usd": limits.max_cost_usd,
            "token_count_method": "tokenizer_serialized_estimate"
            if profile.token_counting == "tiktoken"
            else "utf8_bytes_conservative",
            "context_limit": profile.context_window_tokens,
            "context_limit_source": "deployment_profile",
            "not_provider_usage": True,
        },
    }
