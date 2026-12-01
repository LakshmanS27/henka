import json

import httpx
import pytest
from henka_ai import enhance_report
from henka_ai.budgets import BudgetLimits
from henka_ai.config import ProviderProfile


def chat(data):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "result",
                                "function": {
                                    "name": "submit_result",
                                    "arguments": json.dumps(data),
                                },
                            }
                        ]
                    }
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        },
    )


def embedding_response(body):
    return httpx.Response(
        200,
        json={
            "data": [{"index": i, "embedding": [1.0, 0.0]} for i, _ in enumerate(body["input"])],
            "usage": {"prompt_tokens": 10},
        },
    )


def search_call():
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "search1",
                                "function": {
                                    "name": "semantic_search",
                                    "arguments": '{"query":"discount consumer contract"}',
                                },
                            }
                        ]
                    }
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 30},
        },
    )


async def test_pipeline_semantic_tool_returns_real_evidence_and_shared_usage(
    report, profile, draft, monkeypatch
):
    monkeypatch.setenv("HENKA_AI_EMBEDDING_PROFILE", "embedding")
    embedder = ProviderProfile(id="embedding", provider="local", model="embedding-model")
    requests = []
    chat_count = 0

    def handler(request):
        nonlocal chat_count
        body = json.loads(request.content)
        requests.append((request.url.path, body["model"]))
        if request.url.path.endswith("/embeddings"):
            assert body["model"] == "embedding-model"
            return embedding_response(body)
        chat_count += 1
        if chat_count < 3:
            assert any(t["function"]["name"] == "semantic_search" for t in body["tools"])
        if chat_count == 1:
            return search_call()
        if chat_count == 2:
            result = json.loads(body["messages"][-1]["content"])
            assert result["evidence_ids"] == ["e1"]
            assert result["items"][0]["relationship"] == "semantic_candidate"
            assert result["items"][0]["evidence"]["snippet"] == report.evidence[0].snippet
            return chat({"summary": "Changed return contract", "findings": [draft]})
        finding = json.loads(body["messages"][1]["content"])["findings"][0]
        return chat(
            {
                "decisions": [
                    {
                        "finding_id": finding["id"],
                        "decision": "accepted",
                        "reason": "Conditional consequence is grounded in cited source, not semantic similarity alone.",
                        "checked_evidence_ids": ["e1"],
                    }
                ]
            }
        )

    result = await enhance_report(
        report,
        profile=profile,
        profiles={"embedding": embedder},
        local_only=True,
        transport=httpx.MockTransport(handler),
    )
    assert result.metadata["ai"]["semantic_retrieval"]["ready"]
    assert result.metadata["ai"]["semantic_retrieval"]["indexed_evidence_count"] == 1
    assert result.metadata["ai"]["budget"]["model_calls"] == 5
    assert result.metadata["ai"]["budget"]["tool_calls"] == 1
    assert len([entry for entry in result.usage if entry.role == "embedding"]) == 2
    assert result.findings[0].status == "supported-risk"
    assert result.relationships == report.relationships
    assert len(requests) == 5


async def test_local_only_rejects_cloud_embedding_before_source_egress(
    report, profile, monkeypatch
):
    monkeypatch.setenv("HENKA_AI_EMBEDDING_PROFILE", "cloud-embedding")
    embedder = ProviderProfile(
        id="cloud-embedding",
        provider="openai",
        model="embedding-model",
        allow_cloud_egress=True,
        input_price_per_million=1,
        output_price_per_million=0,
        pricing_version="fixture",
    )
    calls = []
    with pytest.raises(ValueError, match="cloud embedding"):
        await enhance_report(
            report,
            profile=profile,
            profiles={embedder.id: embedder},
            local_only=True,
            transport=httpx.MockTransport(lambda request: calls.append(request)),
        )
    assert not calls


async def test_small_global_budget_prioritizes_analyst_and_critic_over_embeddings(
    report, profile, monkeypatch
):
    monkeypatch.setenv("HENKA_AI_EMBEDDING_PROFILE", "embedding")
    embedder = ProviderProfile(id="embedding", provider="local", model="embedding-model")
    requests = []

    def handler(request):
        requests.append(request.url.path)
        if request.url.path.endswith("/embeddings"):
            return embedding_response(json.loads(request.content))
        body = json.loads(request.content)
        return chat(
            {"decisions": []}
            if "Independently challenge" in body["messages"][0]["content"]
            else {"summary": "No additional claim", "findings": []}
        )

    result = await enhance_report(
        report,
        profile=profile,
        profiles={embedder.id: embedder},
        budget=BudgetLimits(model_calls=2),
        transport=httpx.MockTransport(handler),
    )
    assert result.metadata["ai"]["complete"]
    assert not any(path.endswith("/embeddings") for path in requests)
    assert result.metadata["ai"]["budget"]["model_calls"] == 2
    assert len(requests) == 2
    assert len(result.usage) == 2


async def test_semantic_is_disabled_without_configuration(report, profile, monkeypatch):
    monkeypatch.delenv("HENKA_AI_EMBEDDING_PROFILE", raising=False)
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(request.url.path)
        assert not any(tool["function"]["name"] == "semantic_search" for tool in body["tools"])
        return chat(
            {"decisions": []}
            if "Independently challenge" in body["messages"][0]["content"]
            else {"summary": "No additional risks", "findings": []}
        )

    result = await enhance_report(report, profile=profile, transport=httpx.MockTransport(handler))
    assert requests == ["/v1/chat/completions", "/v1/chat/completions"]
    assert not result.metadata["ai"]["semantic_retrieval"]["enabled"]
