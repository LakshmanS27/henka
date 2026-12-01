import json

import httpx
import pytest
from henka_ai.budgets import BudgetManager
from henka_ai.providers import ProviderError
from henka_ai.retrieval import EmbeddingProvider, SemanticIndex


async def test_semantic_candidates_retain_evidence_identity(report, profile):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [1.0, 0.0]} for i, _ in enumerate(body["input"])
                ],
                "usage": {"prompt_tokens": 10},
            },
        )

    provider = EmbeddingProvider(profile, transport=httpx.MockTransport(handler))
    budget = BudgetManager()
    index = SemanticIndex(provider)
    await index.build(report, budget=budget)
    matches = await index.search("discount", budget=budget)
    assert matches[0].evidence_id == "e1"
    assert matches[0].similarity == 1
    assert matches[0].relationship == "semantic_candidate"
    assert budget.model_calls == 2
    assert len(requests) == 2
    assert not report.relationships


async def test_invalid_vectors_cannot_enter_index(report, profile):
    provider = EmbeddingProvider(
        profile,
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": ["nan"]}]})
        ),
    )
    with pytest.raises(ProviderError, match="invalid_embedding_response"):
        await SemanticIndex(provider).build(report, budget=BudgetManager())


async def test_dimension_change_rejected(report, profile):
    count = 0

    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0] * count}]})

    index = SemanticIndex(EmbeddingProvider(profile, transport=httpx.MockTransport(handler)))
    budget = BudgetManager()
    await index.build(report, budget=budget)
    with pytest.raises(ProviderError, match="dimension_changed"):
        await index.search("query", budget=budget)
