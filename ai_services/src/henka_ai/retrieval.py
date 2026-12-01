"""Optional embedding discovery over immutable evidence, never dependency proof."""

from __future__ import annotations

import asyncio
import hashlib
import math
import time
from dataclasses import dataclass

import httpx
from henka_contracts import AnalysisReport, UsageRecord

from henka_ai.budgets import BudgetManager
from henka_ai.config import ProviderProfile
from henka_ai.providers.base import HTTPProvider, PreparedRequest, ProviderError, Usage
from henka_ai.review.context import ContextPacker
from henka_ai.security import redact


class EmbeddingProvider(HTTPProvider):
    """A separate configured embedding profile uses an OpenAI-compatible endpoint."""

    def __init__(
        self,
        profile: ProviderProfile,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        usage: list[UsageRecord] | None = None,
    ):
        super().__init__(profile, transport=transport)
        self.usage = usage

    async def embed(self, texts: list[str], *, budget: BudgetManager) -> list[list[float]]:
        if self.profile.provider == "anthropic":
            raise ValueError(
                "This embedding adapter requires an OpenAI-compatible embedding endpoint"
            )
        if not texts or len(texts) > 32 or any(len(t) > 4000 for t in texts):
            raise ValueError("Embedding input is limited to 32 texts of 4000 characters")
        self.profile.check_egress()
        payload = {"model": self.profile.model, "input": [redact(t) for t in texts]}
        counted = ContextPacker(self.profile).fits(
            PreparedRequest(path="/embeddings", payload=payload), 0
        )
        key = self.profile.credential()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        async with budget.semaphore:
            reservation = await budget.reserve(
                self.profile,
                counted.tokens,
                0,
                role="embedding",
                accounting={
                    "role": "embedding",
                    "input_tokens": counted.tokens,
                    "method": counted.method,
                    "conservative": counted.conservative,
                    "context_window_tokens": self.profile.context_window_tokens,
                    "max_output_tokens": 0,
                    "safety_margin_tokens": self.profile.context_safety_margin_tokens,
                },
            )
            started = time.monotonic()
            try:
                response, request_id = await asyncio.wait_for(
                    self._post("/embeddings", payload, headers),
                    timeout=min(self.profile.timeout_seconds, budget.remaining_seconds),
                )
            except BaseException:
                await budget.settle(self.profile, reservation, None)
                if self.usage is not None:
                    self.usage.append(
                        UsageRecord(
                            provider=self.profile.provider,
                            model=self.profile.model,
                            role="embedding",
                            status="unknown_usage",
                            duration_seconds=time.monotonic() - started,
                        )
                    )
                    await budget.record_usage(reservation, self.usage[-1].model_dump(mode="json"))
                raise
            usage_payload = response.get("usage")
            measured = (
                usage_payload.get("prompt_tokens") if isinstance(usage_payload, dict) else None
            )
            if not isinstance(measured, int) or isinstance(measured, bool) or measured < 0:
                measured = None
            cost = await budget.settle(
                self.profile,
                reservation,
                Usage(input_tokens=measured, output_tokens=0) if measured is not None else None,
            )
            if self.usage is not None:
                self.usage.append(
                    UsageRecord(
                        provider=self.profile.provider,
                        model=self.profile.model,
                        role="embedding",
                        request_id=request_id,
                        input_tokens=measured,
                        output_tokens=0,
                        estimated_cost_usd=cost,
                        status="unknown_usage" if measured is None else "completed",
                        duration_seconds=time.monotonic() - started,
                    )
                )
                await budget.record_usage(reservation, self.usage[-1].model_dump(mode="json"))
            budget.checkpoint()
        try:
            items = sorted(response["data"], key=lambda item: item["index"])
            if len(items) != len(texts) or [item["index"] for item in items] != list(
                range(len(texts))
            ):
                raise ValueError("Embedding index mismatch")
            vectors = [[float(value) for value in item["embedding"]] for item in items]
            dimension = len(vectors[0])
            if dimension < 1 or dimension > 8192 or any(len(v) != dimension for v in vectors):
                raise ValueError("Embedding dimension mismatch")
            if any(not math.isfinite(value) for vector in vectors for value in vector):
                raise ValueError("Embedding contains non-finite values")
            return vectors
        except (KeyError, TypeError, ValueError) as error:
            raise ProviderError("invalid_embedding_response") from error


@dataclass(frozen=True)
class SemanticMatch:
    evidence_id: str
    similarity: float
    relationship: str = "semantic_candidate"


class SemanticIndex:
    """Small in-memory reference index; pgvector can persist the same identities later."""

    def __init__(self, provider: EmbeddingProvider, *, max_items: int = 256):
        if not 1 <= max_items <= 1024:
            raise ValueError("max_items must be between 1 and 1024")
        self.provider, self.max_items = provider, max_items
        self.entries: list[tuple[str, str, list[float]]] = []
        self.truncated = False
        self.dimension: int | None = None

    async def build(self, report: AnalysisReport, *, budget: BudgetManager) -> None:
        self.entries = []
        self.dimension = None
        evidence = sorted(report.evidence, key=lambda e: e.id)[: self.max_items]
        self.truncated = len(evidence) < len(report.evidence)
        batch_size = min(
            16,
            max(
                1,
                (
                    self.provider.profile.context_window_tokens
                    - self.provider.profile.context_safety_margin_tokens
                    - 256
                )
                // 1200,
            ),
        )
        for start in range(0, len(evidence), batch_size):
            batch = evidence[start : start + batch_size]
            vectors = await self.provider.embed([e.snippet[:1000] for e in batch], budget=budget)
            if self.dimension is not None and any(len(v) != self.dimension for v in vectors):
                raise ProviderError("embedding_dimension_changed")
            self.dimension = len(vectors[0])
            for item, vector in zip(batch, vectors, strict=True):
                cache_key = hashlib.sha256(
                    (item.snapshot_id + item.snippet_hash + self.provider.profile.model).encode()
                ).hexdigest()
                self.entries.append((item.id, cache_key, vector))

    async def search(
        self, query: str, *, budget: BudgetManager, limit: int = 5
    ) -> list[SemanticMatch]:
        if not query.strip() or len(query) > 1000 or not 1 <= limit <= 20:
            raise ValueError("Provide a non-empty query up to 1000 characters and limit 1–20")
        if not self.entries:
            return []
        query_vector = (await self.provider.embed([query], budget=budget))[0]
        if len(query_vector) != self.dimension:
            raise ProviderError("embedding_dimension_changed")
        scored = [
            SemanticMatch(eid, _cosine(query_vector, vector)) for eid, _, vector in self.entries
        ]
        return sorted(scored, key=lambda item: (-item.similarity, item.evidence_id))[:limit]


def _cosine(left: list[float], right: list[float]) -> float:
    denominator = math.sqrt(sum(v * v for v in left) * sum(v * v for v in right))
    return (
        sum(a * b for a, b in zip(left, right, strict=True)) / denominator if denominator else 0.0
    )
