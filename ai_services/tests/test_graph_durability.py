"""Exercise real LangGraph checkpoints and the independent durable reservation ledger."""

import copy
import json
import time
from collections import Counter

import httpx
import pytest
from henka_ai import enhance_report
from henka_ai.budgets import BudgetExceeded, BudgetLimits, BudgetManager
from henka_ai.flows.investigation import (
    GraphRuntime,
    InvestigationState,
    merge_budget,
    merge_map,
    merge_set,
)
from henka_ai.providers.base import Usage
from langgraph.checkpoint.memory import InMemorySaver


class MemoryLedger:
    def __init__(self):
        self.identity = None
        self.state = None
        self.saves = []

    async def bind(self, identity):
        if self.identity and self.identity != identity:
            raise ValueError("Identity mismatch")
        self.identity = identity

    async def load(self):
        return copy.deepcopy(self.state)

    async def save(self, state):
        self.state = copy.deepcopy(state)
        self.saves.append(copy.deepcopy(state))


def response(data):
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
            "usage": {"prompt_tokens": 100, "completion_tokens": 30},
        },
    )


def empty_review(request):
    body = json.loads(request.content)
    system = body.get("system") or body["messages"][0]["content"]
    return response(
        {"decisions": []}
        if "Independently challenge" in system
        else {"summary": "Evidence inspected", "findings": []}
    )


async def test_checkpoint_resume_after_node_crash_does_not_repeat_completed_analyst(
    report, profile, monkeypatch
):
    saver, ledger, calls = InMemorySaver(), MemoryLedger(), Counter()
    original_investigate, original_verify = GraphRuntime.investigate, GraphRuntime.verify
    fail = True

    async def investigate(self, state, stage="analyst", role=None):
        calls[stage] += 1
        return await original_investigate(self, state, stage, role)

    async def verify(self, state, **kwargs):
        nonlocal fail
        if fail:
            fail = False
            raise RuntimeError("Simulated worker process failure")
        return await original_verify(self, state, **kwargs)

    monkeypatch.setattr(GraphRuntime, "investigate", investigate)
    monkeypatch.setattr(GraphRuntime, "verify", verify)
    options = dict(
        profile=profile,
        checkpointer=saver,
        thread_id="resume-test",
        budget_store=ledger,
        transport=httpx.MockTransport(empty_review),
    )
    with pytest.raises(RuntimeError, match="process failure"):
        await enhance_report(report, **options)
    assert ledger.state["model_calls"] == 1
    deadline = ledger.state["expires_at"]
    result = await enhance_report(report, resume=True, **options)
    assert calls["analyst"] == 1
    assert result.metadata["ai"]["budget"]["model_calls"] == 2
    assert ledger.state["expires_at"] == deadline
    assert result.metadata["ai"]["complete"]
    again = await enhance_report(report, resume=True, **options)
    assert again == result
    checkpoint = await saver.aget_tuple({"configurable": {"thread_id": "resume-test"}})
    state = checkpoint.checkpoint["channel_values"]
    json.dumps({k: v for k, v in state.items() if k in InvestigationState.__annotations__})
    assert state["version"] == 2
    assert list(state["seen_evidence"].values()) == [["e1"]]


async def test_resume_refuses_changed_source_policy_and_state_version(report, profile):
    saver, ledger = InMemorySaver(), MemoryLedger()
    options = dict(
        profile=profile,
        checkpointer=saver,
        thread_id="identity",
        budget_store=ledger,
        transport=httpx.MockTransport(empty_review),
    )
    await enhance_report(report, **options)
    with pytest.raises(ValueError, match="Identity mismatch"):
        await enhance_report(report, mode="multi", resume=True, **options)
    with pytest.raises(ValueError, match="explicitly resume"):
        await enhance_report(report, **options)


async def test_durable_reservations_and_deadline_are_not_reset_after_crash(profile):
    store = MemoryLedger()
    limits = BudgetLimits(input_tokens=1000, output_tokens=1000, model_calls=2, tool_calls=1)
    first = BudgetManager(limits, store=store)
    await first.initialize()
    await first.reserve(profile, 700, 400)
    await first.tool()
    deadline = store.state["expires_at"]
    restored = BudgetManager(limits, store=store)
    await restored.initialize()
    assert restored.state.unknown_usage
    assert restored.input_tokens == 700
    assert restored.state.model_calls == restored.state.tool_calls == 1
    assert restored.state.expires_at == deadline
    with pytest.raises(BudgetExceeded, match="Input-token"):
        await restored.reserve(profile, 400, 100)
    with pytest.raises(BudgetExceeded, match="Tool-call"):
        await restored.tool()
    # Unknown reservations are never refunded during process recovery.
    assert restored.snapshot()["input_tokens_accounted"] == 700
    store.state["expires_at"] = time.time() - 1
    expired = BudgetManager(limits, store=store)
    await expired.initialize()
    with pytest.raises(BudgetExceeded, match="deadline"):
        await expired.reserve(profile, 1, 1)


async def test_settlement_persists_known_usage_and_unknown_holds_monetary_reservation(profile):
    priced = profile.model_copy(
        update={"input_price_per_million": 1000.0, "output_price_per_million": 1000.0}
    )
    store = MemoryLedger()
    limits = BudgetLimits(max_cost_usd=1.0)
    first = BudgetManager(limits, store=store)
    await first.initialize()
    reservation = await first.reserve(priced, 400, 400)
    assert store.state["cost_usd"] == pytest.approx(0.8)
    restored = BudgetManager(limits, store=store)
    await restored.initialize()
    with pytest.raises(BudgetExceeded, match="Monetary"):
        await restored.reserve(priced, 150, 150)
    await restored.settle(priced, reservation, Usage(input_tokens=50, output_tokens=20))
    settled = BudgetManager(limits, store=store)
    await settled.initialize()
    assert settled.input_tokens == 50
    assert settled.state.cost_usd == pytest.approx(0.07)
    with pytest.raises(ValueError, match="already settled"):
        await settled.settle(priced, reservation, Usage(input_tokens=0, output_tokens=0))


async def test_reservation_is_durable_before_request_and_failed_save_prevents_egress(
    report, profile
):
    ledger = MemoryLedger()
    calls = []

    def handler(request):
        latest = f"call-{ledger.state['model_calls']:04d}"
        assert ledger.state["reservations"][latest]["status"] == "reserved"
        calls.append(request)
        return empty_review(request)

    await enhance_report(
        report, profile=profile, budget_store=ledger, transport=httpx.MockTransport(handler)
    )
    assert len(calls) == 2

    class BrokenLedger(MemoryLedger):
        async def save(self, state):
            if state["model_calls"]:
                raise RuntimeError("Database unavailable")
            await super().save(state)

    with pytest.raises(RuntimeError, match="Database unavailable"):
        await enhance_report(
            report,
            profile=profile,
            budget_store=BrokenLedger(),
            transport=httpx.MockTransport(handler),
        )
    assert len(calls) == 2


async def test_followup_is_one_conditional_graph_pass_and_new_claims_are_independently_verified(
    report, profile, draft
):
    critic_calls = 0
    investigations = 0

    def handler(request):
        nonlocal critic_calls, investigations
        body = json.loads(request.content)
        if "Independently challenge" in body["messages"][0]["content"]:
            critic_calls += 1
            findings = json.loads(body["messages"][1]["content"])["findings"]
            return response(
                {
                    "decisions": [
                        {
                            "finding_id": f["id"],
                            "decision": "unresolved",
                            "reason": "One source is insufficient",
                            "checked_evidence_ids": ["e1"],
                            "follow_up_question": "Check callers",
                        }
                        for f in findings
                    ]
                }
            )
        investigations += 1
        claim = dict(draft)
        if investigations > 1:
            claim["title"] = "Second conditional consequence"
        return response({"summary": "checked", "findings": [claim]})

    result = await enhance_report(report, profile=profile, transport=httpx.MockTransport(handler))
    assert investigations == critic_calls == 2
    assert result.metadata["ai"]["reinvestigation_passes"] == 1
    assert len(result.findings) == 2
    assert all(f.verification_status == "unresolved" for f in result.findings)
    audit = result.metadata["ai"]["verification_audit"]
    assert len(audit) == 3
    by_title = {finding.title: finding.id for finding in result.findings}
    assert Counter(item["finding_id"] for item in audit) == Counter(
        {by_title[draft["title"]]: 2, by_title["Second conditional consequence"]: 1}
    )


async def test_unknown_usage_retains_tokens_and_usage_on_resume(report, profile, monkeypatch):
    saver, store = InMemorySaver(), MemoryLedger()
    original = GraphRuntime.investigate
    first = True

    async def interrupted(self, state, stage="analyst", role=None):
        nonlocal first
        if first:
            first = False
            await self.budget.reserve(profile, 700, 400, role=role or "investigator")
            raise RuntimeError("Interrupted after sending request")
        return await original(self, state, stage, role)

    monkeypatch.setattr(GraphRuntime, "investigate", interrupted)
    options = dict(
        profile=profile,
        checkpointer=saver,
        thread_id="unknown",
        budget_store=store,
        transport=httpx.MockTransport(empty_review),
    )
    with pytest.raises(RuntimeError, match="Interrupted"):
        await enhance_report(report, **options)
    result = await enhance_report(report, resume=True, **options)
    assert result.metadata["ai"]["budget"]["model_calls"] == 3
    assert result.metadata["ai"]["budget"]["unknown_usage"]
    assert result.metadata["ai"]["budget"]["input_tokens_accounted"] == 900
    assert result.usage[0].status == "unknown_usage"


def test_reducers_are_stable_and_idempotent():
    assert merge_set(["b", "a"], ["a", "c"]) == ["a", "b", "c"]
    assert merge_map({"b": 2}, {"a": 1}) == {"a": 1, "b": 2}
    state = {"revision": 9, "model_calls": 3}
    assert merge_budget(state, {"revision": 8}) == state
    assert merge_budget(state, state) == state


async def test_followup_can_resolve_original_claim_without_duplicate_publication(
    report, profile, draft
):
    critic_calls = 0

    def handler(request):
        nonlocal critic_calls
        body = json.loads(request.content)
        if "Independently challenge" in body["messages"][0]["content"]:
            critic_calls += 1
            findings = json.loads(body["messages"][1]["content"])["findings"]
            assert len(findings) == 1
            return response(
                {
                    "decisions": [
                        {
                            "finding_id": findings[0]["id"],
                            "decision": "accepted" if critic_calls == 2 else "unresolved",
                            "reason": "Grounded source interpretation",
                            "checked_evidence_ids": ["e1"],
                            "follow_up_question": "Review caller evidence"
                            if critic_calls == 1
                            else None,
                        }
                    ]
                }
            )
        return response({"summary": "changed", "findings": [draft]})

    result = await enhance_report(report, profile=profile, transport=httpx.MockTransport(handler))
    assert critic_calls == 2
    assert len(result.findings) == 1
    assert result.findings[0].verification_status == "validated"
    assert result.findings[0].status == "supported-risk"
    assert [item["decision"] for item in result.metadata["ai"]["verification_audit"]] == [
        "unresolved",
        "accepted",
    ]


async def test_ambient_tracing_cannot_export_source(report, profile, monkeypatch):
    from langsmith import Client

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "private-test-key")

    trace_calls = []

    def denied(*args, **kwargs):
        trace_calls.append((args, kwargs))
        raise AssertionError("Tracing attempted to export private source")

    monkeypatch.setattr(Client, "create_run", denied)
    monkeypatch.setattr(Client, "update_run", denied)
    result = await enhance_report(
        report,
        profile=profile,
        transport=httpx.MockTransport(empty_review),
    )
    assert result.metadata["ai"]["complete"]
    assert trace_calls == []


async def test_success_without_usage_keeps_conservative_reservation_and_unknown_status(
    report, profile
):
    store = MemoryLedger()

    def handler(request):
        value = empty_review(request)
        payload = value.json()
        del payload["usage"]
        return httpx.Response(200, json=payload)

    result = await enhance_report(
        report, profile=profile, budget_store=store, transport=httpx.MockTransport(handler)
    )
    assert result.metadata["ai"]["budget"]["unknown_usage"]
    assert result.metadata["ai"]["budget"]["input_tokens_accounted"] > 0
    assert result.metadata["ai"]["budget"]["output_tokens_accounted"] == 3072
    assert result.usage[0].status == "unknown_usage"
    assert result.usage[0].input_tokens is None
    assert store.state["reservations"]["call-0001"]["usage"]["status"] == "unknown_usage"


async def test_embedding_without_usage_keeps_conservative_reservation_and_unknown_status(
    report, profile
):
    from henka_ai.retrieval import EmbeddingProvider

    store, usage = MemoryLedger(), []
    budget = BudgetManager(store=store)
    await budget.initialize()
    provider = EmbeddingProvider(
        profile,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
            )
        ),
        usage=usage,
    )
    assert await provider.embed(["source excerpt"], budget=budget) == [[1.0, 0.0]]
    assert usage[0].status == "unknown_usage"
    assert budget.state.unknown_usage
    expected = len(
        json.dumps(
            {"model": profile.model, "input": ["source excerpt"]},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    )
    assert budget.input_tokens == expected
    assert store.state["reservations"]["call-0001"]["input_bound"] == expected
    assert store.state["reservations"]["call-0001"]["usage"]["status"] == "unknown_usage"


async def test_completed_embedding_prepare_is_restored_without_reindexing(
    report, profile, monkeypatch
):
    from henka_ai.config import ProviderProfile

    saver, ledger, calls = InMemorySaver(), MemoryLedger(), Counter()
    embedder = ProviderProfile(id="embedding", provider="local", model="embedding-model")
    original = GraphRuntime.investigate
    fail = True

    async def interrupted(self, state, stage="analyst", role=None):
        nonlocal fail
        if fail:
            fail = False
            assert state["semantic"]["ready"]
            raise RuntimeError("Process interrupted after completed indexing")
        return await original(self, state, stage, role)

    def handler(request):
        if request.url.path.endswith("/embeddings"):
            calls["embedding"] += 1
            return httpx.Response(
                200,
                json={
                    "data": [{"index": 0, "embedding": [1.0, 0.0]}],
                    "usage": {"prompt_tokens": 10},
                },
            )
        calls["chat"] += 1
        return empty_review(request)

    monkeypatch.setattr(GraphRuntime, "investigate", interrupted)
    options = dict(
        profile=profile,
        embedding_profile=embedder,
        checkpointer=saver,
        thread_id="embedding-resume",
        budget_store=ledger,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(RuntimeError, match="completed indexing"):
        await enhance_report(report, **options)
    result = await enhance_report(report, resume=True, **options)
    assert calls == Counter(embedding=1, chat=2)
    assert result.metadata["ai"]["semantic_retrieval"]["ready"]
    assert result.metadata["ai"]["semantic_retrieval"]["indexed_evidence_count"] == 1
    assert result.metadata["ai"]["budget"]["model_calls"] == 3


async def test_resume_rejects_unknown_persisted_state_schema(report, profile):
    saver = InMemorySaver()
    options = dict(
        profile=profile,
        checkpointer=saver,
        thread_id="schema",
        transport=httpx.MockTransport(empty_review),
    )
    await enhance_report(report, **options)
    from langgraph.graph import END, START, StateGraph

    # Use LangGraph's public state update API so channel versions and blobs advance
    # together; changing channel_values without new_versions does not update a saver.
    updater = (
        StateGraph(InvestigationState)
        .add_node("finish", lambda state: {})
        .add_edge(START, "finish")
        .add_edge("finish", END)
        .compile(checkpointer=saver)
    )
    config = {"configurable": {"thread_id": "schema"}}
    await updater.aupdate_state(config, {"version": 999}, as_node="finish")
    assert (await updater.aget_state(config)).values["version"] == 999
    with pytest.raises(ValueError, match="state version"):
        await enhance_report(report, resume=True, **options)
