"""Policy boundary for the durable, provider-independent LangGraph investigation."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx
from henka_contracts import AnalysisReport
from langgraph.checkpoint.base import BaseCheckpointSaver

from henka_ai.budgets import BudgetLimits, BudgetStore
from henka_ai.config import ProviderProfile, load_profiles
from henka_ai.prompts import PROMPT_VERSION
from henka_ai.review.policy import get_policy
from henka_ai.review.stores import PayloadStore, ReviewCacheStore
from henka_ai.verification import validate_evidence


def execution_identity(
    report: AnalysisReport,
    *,
    profile: ProviderProfile,
    mode: str,
    critic_profile: ProviderProfile | None = None,
    embedding_profile: ProviderProfile | None = None,
    local_only: bool = False,
    budget: BudgetLimits | None = None,
    review_policy: str = "standard",
) -> str:
    """Bind a checkpoint to immutable source, policy, models, prices and workflow schema."""
    payload = {
        "graph_version": 2,
        "review_policy": review_policy,
        "prompt_version": PROMPT_VERSION,
        "report": report.model_dump(mode="json"),
        "profile": profile.model_dump(mode="json"),
        "critic_profile": (critic_profile or profile).model_dump(mode="json"),
        "embedding_profile": embedding_profile.model_dump(mode="json")
        if embedding_profile
        else None,
        "mode": mode,
        "local_only": local_only,
        "budget": get_policy(review_policy).limits(budget).model_dump(mode="json"),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def enhance_report(
    report: AnalysisReport,
    *,
    profile: ProviderProfile | str | None = None,
    mode: Literal["single", "multi"] = "single",
    profiles: dict[str, ProviderProfile] | None = None,
    critic_profile: str | None = None,
    embedding_profile: ProviderProfile | str | None = None,
    local_only: bool = False,
    cancelled: Callable[[], bool] | None = None,
    budget: BudgetLimits | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    thread_id: str | None = None,
    resume: bool = False,
    budget_store: BudgetStore | None = None,
    check_active: Callable[[], Awaitable[None]] | None = None,
    review_policy: Literal["quick", "standard", "deep"] = "standard",
    cache_store: ReviewCacheStore | None = None,
    payload_store: PayloadStore | None = None,
    working_capture: dict | None = None,
) -> AnalysisReport:
    """Enhance a deterministic report. Invalid policy/config fails before any model call.

    Provider outages preserve the report with explicit AI partial metadata. This function
    never writes files, executes repository code, mutates input, or changes providers.
    """
    if mode not in {"single", "multi"}:
        raise ValueError("mode must be single or multi")
    get_policy(review_policy)
    configured = profiles if profiles is not None else load_profiles()
    if isinstance(profile, ProviderProfile):
        selected = profile
    else:
        profile_id = profile or os.environ.get("HENKA_AI_DEFAULT_PROFILE")
        if not profile_id or profile_id not in configured:
            raise ValueError("Select a configured AI provider profile")
        selected = configured[profile_id]
    selected.check_egress()
    if local_only and selected.provider != "local":
        raise ValueError("Repository data policy permits local inference only")
    reviewer = configured.get(critic_profile) if critic_profile else None
    if critic_profile and reviewer is None:
        raise ValueError("Critic profile is not configured")
    if reviewer:
        reviewer.check_egress()
        if (local_only or selected.local_only) and reviewer.provider != "local":
            raise ValueError("Local-only data cannot be sent to a cloud critic")
    embedding_selection = embedding_profile or os.environ.get("HENKA_AI_EMBEDDING_PROFILE")
    embedder = (
        embedding_selection
        if isinstance(embedding_selection, ProviderProfile)
        else configured.get(embedding_selection)
        if embedding_selection
        else None
    )
    if embedding_selection and embedder is None:
        raise ValueError("Embedding provider profile is not configured")
    if embedder:
        embedder.check_egress()
        if embedder.provider == "anthropic":
            raise ValueError("Embeddings require a local or OpenAI-compatible profile")
        if (local_only or selected.local_only) and embedder.provider != "local":
            raise ValueError("Local-only data cannot be sent to a cloud embedding provider")
    errors = validate_evidence(report)
    if errors:
        raise ValueError("AI input provenance validation failed: " + "; ".join(errors[:3]))
    from henka_ai.flows.investigation import run_graph

    identity = execution_identity(
        report,
        profile=selected,
        mode=mode,
        critic_profile=reviewer,
        embedding_profile=embedder,
        local_only=local_only,
        budget=budget,
        review_policy=review_policy,
    )
    if budget_store:
        await budget_store.bind(identity)
    return await run_graph(
        report,
        selected,
        mode=mode,
        critic_profile=reviewer,
        embedding_profile=embedder,
        budget=budget,
        cancelled=cancelled,
        transport=transport,
        checkpointer=checkpointer,
        thread_id=thread_id,
        resume=resume,
        budget_store=budget_store,
        check_active=check_active,
        identity=identity,
        review_policy=review_policy,
        cache_store=cache_store,
        payload_store=payload_store,
        working_capture=working_capture,
    )
