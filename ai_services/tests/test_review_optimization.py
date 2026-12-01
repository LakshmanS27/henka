"""Budget/context regressions use real prepared provider input and LangGraph nodes."""

import copy
import hashlib
import json
from collections import Counter

import httpx
import pytest
from henka_ai import enhance_report
from henka_ai.budgets import BudgetLimits, BudgetManager
from henka_ai.config import ProviderProfile
from henka_ai.flows.investigation import InvestigationState
from henka_ai.providers import create_provider
from henka_ai.providers.base import PreparedRequest
from henka_ai.review import plan_review
from henka_ai.review.context import ContextExceeded, ContextPacker, estimate_input, packet_for
from henka_ai.review.groups import change_groups
from henka_ai.review.policy import get_policy
from henka_contracts import ChangedSymbol, Evidence, Snapshot, Symbol
from langgraph.checkpoint.memory import InMemorySaver


class JSONStore:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return copy.deepcopy(self.data.get(key))

    async def put(self, key, value):
        self.data[key] = copy.deepcopy(value)


def chat(data):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "done",
                                "function": {
                                    "name": "submit_result",
                                    "arguments": json.dumps(data),
                                },
                            }
                        ]
                    }
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40},
        },
    )


def empty_review(request):
    body = json.loads(request.content)
    system = body.get("system") or body["messages"][0]["content"]
    return chat(
        {"decisions": []}
        if "Independently challenge" in system
        else {"summary": "No supported claim in the supplied scope", "findings": []}
    )


def add_change(report, index, *, production=True, source=None, path=None):
    sid, eid = f"s-{index}", f"e-{index}"
    path = path or (
        f"zzz_production/module_{index}.py" if production else f"aaa_tests/test_{index}.py"
    )
    source = source or f"def changed_{index}(value):\n    return value + {index}\n"
    symbol = Symbol(
        id=sid,
        snapshot_id="target",
        path=path,
        qualified_name=f"module_{index}.changed_{index}",
        name=f"changed_{index}",
        kind="function",
        start_line=1,
        end_line=len(source.splitlines()),
        is_test=not production,
    )
    evidence = Evidence(
        id=eid,
        snapshot_id="target",
        commit_sha=report.target_sha,
        blob_sha=hashlib.sha1(source.encode()).hexdigest(),
        path=path,
        symbol_id=sid,
        start_line=1,
        end_line=symbol.end_line,
        kind="definition",
        snippet=source,
        snippet_hash=hashlib.sha256(source.encode()).hexdigest(),
    )
    report.symbols.append(symbol)
    report.evidence.append(evidence)
    report.changed_symbols.append(
        ChangedSymbol(
            id=f"change-{index}",
            target_symbol_id=sid,
            change_kind="added",
            reason="New definition",
            evidence_ids=[eid],
        )
    )
    return symbol, evidence


@pytest.mark.parametrize("window", [4096, 8192])
async def test_small_context_packs_entire_wire_request_and_still_reviews(report, profile, window):
    small = profile.model_copy(update={"context_window_tokens": window})
    dispatched = []

    def handler(request):
        payload = json.loads(request.content)
        output = payload["max_tokens"]
        # These are the exact serialized adapter bytes, including native tools/schema.
        assert len(request.content) + output + small.context_safety_margin_tokens <= window
        dispatched.append(payload)
        return empty_review(request)

    result = await enhance_report(report, profile=small, transport=httpx.MockTransport(handler))
    assert len(dispatched) == 2
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 1
    assert result.metadata["ai"]["coverage"]["items"][0]["status"] == "no-findings"
    assert all(
        c["method"] == "utf8_bytes_conservative"
        for c in result.metadata["ai"]["request_accounting"]
    )


async def test_large_report_selects_production_groups_not_common_hash_order(report, profile):
    report.symbols.clear()
    report.evidence.clear()
    report.changed_symbols.clear()
    for index in range(80):
        add_change(report, index, production=False)
        add_change(report, 1000 + index, production=True)
    # An enormous unrelated immutable evidence collection must not enter group prompts.
    for index in range(1500):
        report.evidence.append(
            report.evidence[0].model_copy(update={"id": f"unrelated-{index}", "symbol_id": None})
        )
    before_bytes = len(report.model_dump_json().encode())
    seen_paths = []

    def handler(request):
        body = json.loads(request.content)
        assert len(request.content) < 8192
        context = json.loads(body["messages"][1]["content"])["repository_context"]
        for change in context["changes"]:
            seen_paths.append(change["after"]["path"])
        return empty_review(request)

    result = await enhance_report(
        report, profile=profile, review_policy="quick", transport=httpx.MockTransport(handler)
    )
    coverage = result.metadata["ai"]["coverage"]
    assert before_bytes > 500000
    assert seen_paths and all(path.startswith("zzz_production/") for path in seen_paths)
    assert coverage["groups_total"] == 160
    assert coverage["groups_reviewed"] > 0
    assert coverage["groups_deferred"] > 0
    assert coverage["changed_symbols_reviewed"] < coverage["changed_symbols_total"]
    assert not result.metadata["ai"]["complete"]
    assert result.metadata["ai"]["budget"]["model_calls"] <= 4


def test_changed_body_line_100_is_kept_in_mandatory_paired_hunks(report):
    old = [
        "def discount(value):",
        *[f"    unchanged_{i} = {i}" for i in range(1, 120)],
        "    return value",
    ]
    new = old.copy()
    new[100] = "    return value / 100  # changed-contract"
    report.snapshots.append(Snapshot(id="base", commit_sha=report.base_sha, label="base"))
    base = report.symbols[0].model_copy(
        update={"id": "s-base", "snapshot_id": "base", "end_line": len(old)}
    )
    report.symbols[0].end_line = len(new)
    report.symbols.append(base)
    for eid, sid, snapshot, sha, lines in (
        ("e-base", "s-base", "base", report.base_sha, old),
        ("e1", "s1", "target", report.target_sha, new),
    ):
        source = "\n".join(lines)
        evidence = report.evidence[0].model_copy(
            update={
                "id": eid,
                "symbol_id": sid,
                "snapshot_id": snapshot,
                "commit_sha": sha,
                "end_line": len(lines),
                "snippet": source,
                "snippet_hash": hashlib.sha256(source.encode()).hexdigest(),
            }
        )
        if eid == "e1":
            report.evidence[0] = evidence
        else:
            report.evidence.append(evidence)
    report.changed_symbols[0].base_symbol_id = "s-base"
    report.changed_symbols[0].evidence_ids = ["e-base", "e1"]
    packet = packet_for(report, change_groups(report)[0], lines=1, related=False)
    assert "changed-contract" in packet["changes"][0]["after"]["evidence"]["source"]
    assert "unchanged_100" in packet["changes"][0]["before"]["evidence"]["source"]
    assert len(packet["changes"][0]["after"]["evidence"]["source"].splitlines()) < 8
    assert packet["scope"]["mandatory_changed_hunks_complete"]


async def test_irreducible_large_changed_hunk_is_deferred_not_header_reviewed(report, profile):
    source = "def discount(value):\n" + "\n".join(
        f"    value += {i}  # changed behavior" for i in range(300)
    )
    report.evidence[0].snippet = source
    report.evidence[0].snippet_hash = hashlib.sha256(source.encode()).hexdigest()
    report.evidence[0].end_line = 301
    report.symbols[0].end_line = 301
    calls = []
    result = await enhance_report(
        report,
        profile=profile.model_copy(update={"context_window_tokens": 4096}),
        transport=httpx.MockTransport(lambda req: calls.append(req)),
    )
    assert not calls
    assert not result.metadata["ai"]["complete"]
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 0
    assert result.metadata["ai"]["coverage"]["items"][0]["status"] == "deferred"


async def test_evidence_truncation_diagnostic_prevents_complete_coverage(report, profile):
    report.metadata["incomplete_changes"] = [
        {
            "path": "pricing.py",
            "stage": "evidence",
            "reason": "Changed hunk was clipped",
            "change_id": "c1",
        }
    ]
    result = await enhance_report(
        report,
        profile=profile,
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Incomplete changed hunk must not dispatch")
        ),
    )
    assert not result.metadata["ai"]["complete"]
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 0


async def test_full_payload_count_includes_schema_and_native_tools(profile):
    provider = create_provider(profile)
    request = provider.prepare(
        system="rules",
        messages=[{"role": "user", "content": "small source"}],
        schema={
            "type": "object",
            "properties": {"claim": {"type": "string", "enum": ["x" * 5000]}},
        },
        tools=[],
        max_output_tokens=128,
    )
    assert estimate_input(request, profile).tokens > 5000
    with pytest.raises(ContextExceeded):
        ContextPacker(profile.model_copy(update={"context_window_tokens": 4096})).fits(request, 128)


async def test_configured_anthropic_count_endpoint_counts_prepared_native_request(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only")
    profile = ProviderProfile(
        id="anthropic",
        provider="anthropic",
        model="configured-model",
        token_counting="provider",
        allow_cloud_egress=True,
        input_price_per_million=1,
        output_price_per_million=2,
        pricing_version="fixture",
    )
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        assert request.url.path == "/v1/messages/count_tokens"
        assert seen[-1]["tools"][0]["name"] == "submit_result"
        assert "max_tokens" not in seen[-1]
        return httpx.Response(200, json={"input_tokens": 123})

    provider = create_provider(profile, transport=httpx.MockTransport(handler))
    prepared = provider.prepare(
        system="rules",
        messages=[{"role": "user", "content": "source"}],
        schema={"type": "object"},
        tools=[],
        max_output_tokens=128,
    )
    count = await ContextPacker(profile).measure(
        prepared, 128, provider=provider, budget=BudgetManager()
    )
    assert count.tokens == 123
    assert count.method == "provider_count_endpoint"
    assert not count.conservative
    assert len(seen) == 1


def test_cold_tokenizer_cannot_download_during_sync_planning(profile, monkeypatch):
    from tiktoken.registry import ENCODINGS

    monkeypatch.delitem(ENCODINGS, "o200k_base", raising=False)
    profile = profile.model_copy(
        update={"provider": "openai", "model": "gpt-4o", "token_counting": "tiktoken"}
    )
    counted = estimate_input(
        PreparedRequest(path="/chat/completions", payload={"model": "gpt-4o", "messages": []}),
        profile,
    )
    assert counted.method == "utf8_bytes_tokenizer_not_preloaded"


async def test_structured_cache_reuses_analyst_but_revalidates_with_fresh_critic(
    report, profile, draft
):
    cache, calls = JSONStore(), Counter()

    def handler(request):
        body = json.loads(request.content)
        if "Independently challenge" in body["messages"][0]["content"]:
            calls["critic"] += 1
            finding = json.loads(body["messages"][1]["content"])["findings"][0]
            return chat(
                {
                    "decisions": [
                        {
                            "finding_id": finding["id"],
                            "decision": "accepted",
                            "reason": "Conditional consequence supported by cited source",
                            "checked_evidence_ids": ["e1"],
                        }
                    ]
                }
            )
        calls["analyst"] += 1
        return chat({"summary": "Changed contract", "findings": [draft]})

    options = dict(profile=profile, cache_store=cache, transport=httpx.MockTransport(handler))
    first = await enhance_report(report, **options)
    second = await enhance_report(report, **options)
    assert calls == Counter(analyst=1, critic=2)
    assert second.metadata["ai"]["review_cache"]["hits"] == 1
    assert first.findings[0].status == second.findings[0].status == "supported-risk"
    assert second.metadata["ai"]["budget"]["model_calls"] == 1
    # Same served alias with a new deployment revision cannot reuse stale analysis.
    await enhance_report(
        report,
        **(options | {"profile": profile.model_copy(update={"model_revision": "new-weights"})}),
    )
    assert calls["analyst"] == 2


async def test_cache_ttl_and_fabricated_refs_become_cache_misses(report, profile):
    cache = JSONStore()
    options = dict(profile=profile, cache_store=cache, transport=httpx.MockTransport(empty_review))
    await enhance_report(report, **options)
    assert cache.data
    for value in cache.data.values():
        value["created_at"] = 0
    expired = await enhance_report(report, **options)
    assert expired.metadata["ai"]["review_cache"]["hits"] == 0
    for value in cache.data.values():
        value["created_at"] = __import__("time").time()
        value["seen_evidence"] = ["ref:evidence:invented"]
    corrupt = await enhance_report(report, **options)
    assert corrupt.metadata["ai"]["review_cache"]["hits"] == 0


async def test_external_payload_store_keeps_report_out_of_checkpoints(report, profile):
    saver, payloads = InMemorySaver(), JSONStore()
    options = dict(
        profile=profile,
        checkpointer=saver,
        thread_id="refs",
        payload_store=payloads,
        transport=httpx.MockTransport(empty_review),
    )
    first = await enhance_report(report, **options)
    item = await saver.aget_tuple({"configurable": {"thread_id": "refs"}})
    state = item.checkpoint["channel_values"]
    assert state["report"] == {}
    assert len(state["report_ref"]) == 64
    assert all(set(packet) == {"ref"} for packet in state["packets"].values())
    assert set(state["result"]) == {"ref"}
    assert len(payloads.data) == 3  # deterministic report, bounded packet, result
    assert await enhance_report(report, resume=True, **options) == first
    json.dumps(
        {key: value for key, value in state.items() if key in InvestigationState.__annotations__}
    )


async def test_protected_critic_capacity_blocks_analyst_retry_from_spending_last_slot(
    report, profile
):
    calls = []

    def unavailable(request):
        calls.append(request)
        return httpx.Response(503)

    result = await enhance_report(
        report,
        profile=profile,
        budget=BudgetLimits(model_calls=2),
        transport=httpx.MockTransport(unavailable),
    )
    assert len(calls) == 1
    assert result.metadata["ai"]["budget"]["model_calls"] == 1
    assert result.metadata["ai"]["budget"]["unknown_usage"]
    assert not result.metadata["ai"]["complete"]


def test_policy_caps_are_real_defaults_and_explicit_limits_only_reduce(report, profile):
    assert get_policy("deep").limits().input_tokens == 120000
    assert get_policy("deep").limits().output_tokens == 24000
    assert get_policy("quick").limits(BudgetLimits(model_calls=24)).model_calls == 4
    plan = plan_review(report, profile=profile, review_policy="quick")
    assert plan["estimate"]["not_provider_usage"]
    assert plan["estimate"]["max_model_calls"] == 4


async def test_context_deferred_candidate_does_not_consume_quick_review_quota(report, profile):
    report.evidence[0].snippet = "def discount(value):\n" + "\n".join(
        f"    value += {i}  # new behavior" for i in range(300)
    )
    report.evidence[0].snippet_hash = hashlib.sha256(
        report.evidence[0].snippet.encode()
    ).hexdigest()
    report.evidence[0].end_line = report.symbols[0].end_line = 301
    add_change(report, 2)
    add_change(report, 3)
    result = await enhance_report(
        report, profile=profile, review_policy="quick", transport=httpx.MockTransport(empty_review)
    )
    coverage = result.metadata["ai"]["coverage"]
    assert coverage["groups_selected"] == coverage["groups_reviewed"] == 2
    assert coverage["groups_deferred"] == 1
    assert coverage["changed_symbols_reviewed"] == 2
    assert result.metadata["ai"]["budget"]["model_calls"] == 4
    assert any(
        item["status"] == "deferred" and "context_window" in item["reason"]
        for item in coverage["items"]
    )


async def test_unadvertised_model_tool_request_is_rejected(report, profile):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "hidden",
                                    "function": {
                                        "name": "search_repository",
                                        "arguments": '{"query":"discount"}',
                                    },
                                }
                            ]
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    result = await enhance_report(report, profile=profile, transport=httpx.MockTransport(handler))
    assert len(calls) == 1
    assert result.metadata["ai"]["agents"][0]["reason"] == "unadvertised_tool_call"
    assert not result.metadata["ai"]["tool_audit"]


async def test_high_context_model_uses_policy_bounded_critic_reservation(report, profile):
    wide = profile.model_copy(
        update={
            "context_window_tokens": 128000,
            "input_price_per_million": 1.0,
            "output_price_per_million": 2.0,
            "pricing_version": "fixture",
        }
    )
    result = await enhance_report(
        report,
        profile=wide,
        budget=BudgetLimits(input_tokens=60000, max_cost_usd=0.1),
        transport=httpx.MockTransport(empty_review),
    )
    assert result.metadata["ai"]["budget"]["model_calls"] == 2
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 1
    assert result.metadata["ai"]["complete"]
    assert all(item["input_tokens"] <= 8192 for item in result.metadata["ai"]["request_accounting"])
    assert result.metadata["ai"]["budget"]["priced_cost_subtotal_usd"] < 0.1


async def test_quick_has_room_for_realistic_nonempty_claim_and_independent_review(
    report, profile, draft
):
    draft["description"] = (
        "A consumer may interpret the changed return differently under nondefault inputs. " * 8
    )
    requests = []

    def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["max_tokens"] == 1024
        assert (
            len(request.content) + payload["max_tokens"] + profile.context_safety_margin_tokens
            <= profile.context_window_tokens
        )
        if "Independently challenge" in payload["messages"][0]["content"]:
            context = json.loads(payload["messages"][1]["content"])
            finding = context["findings"][0]
            assert finding["description"] == draft["description"]
            return chat(
                {
                    "decisions": [
                        {
                            "finding_id": finding["id"],
                            "decision": "accepted",
                            "reason": "Conditional contract risk is supported by the visible source",
                            "checked_evidence_ids": ["e1"],
                        }
                    ]
                }
            )
        return chat({"summary": "Changed contract", "findings": [draft]})

    result = await enhance_report(
        report, profile=profile, review_policy="quick", transport=httpx.MockTransport(handler)
    )
    assert len(requests) == 2
    assert result.findings[0].verification_status == "validated"
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 1
    assert result.metadata["ai"]["budget"]["output_tokens_accounted"] <= 4096


async def test_truncated_output_is_terminal_without_identical_retry_or_false_coverage(
    report, profile
):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"summary":"unfinished'}, "finish_reason": "length"}
                ],
                "usage": {"prompt_tokens": 500, "completion_tokens": 1024},
            },
        )

    result = await enhance_report(
        report, profile=profile, review_policy="quick", transport=httpx.MockTransport(handler)
    )
    assert len(requests) == 1
    assert requests[0]["max_tokens"] == 1024
    assert result.metadata["ai"]["agents"][0]["reason"] == "output_token_limit"
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 0
    assert not result.metadata["ai"]["complete"]
    assert result.metadata["ai"]["budget"]["output_tokens_accounted"] == 1024


async def test_near_limit_schema_repair_keeps_source_and_uses_only_compact_error_hints(
    report, profile
):
    source = "def discount(total):\n    # " + "bounded immutable context " * 12 + "\n    return 5\n"
    report.evidence[0].snippet = source
    report.evidence[0].snippet_hash = hashlib.sha256(source.encode()).hexdigest()
    report.evidence[0].end_line = report.symbols[0].end_line = 3
    analyst_calls = 0
    original_packet = None
    requests = []

    def handler(request):
        nonlocal analyst_calls, original_packet
        payload = json.loads(request.content)
        requests.append(payload)
        context = json.loads(payload["messages"][1]["content"])
        assert (
            len(request.content) + payload["max_tokens"] + profile.context_safety_margin_tokens
            <= profile.context_window_tokens
        )
        if "Independently challenge" in payload["messages"][0]["content"]:
            return chat({"decisions": []})
        analyst_calls += 1
        assert len(request.content) <= 4096
        packet = context["repository_context"]
        if analyst_calls == 1:
            original_packet = packet
            assert "return 5" in packet["changes"][0]["after"]["evidence"]["source"]
            return chat({"summary": 42, "findings": [], "secret": "DO_NOT_ECHO_INVALID_OUTPUT"})
        assert packet == original_packet
        correction = context["format_correction"]
        assert any(
            issue["path"] == "summary" and issue["type"] == "string_type"
            for issue in correction["issues"]
        )
        assert "DO_NOT_ECHO_INVALID_OUTPUT" not in request.content.decode()
        assert len(json.dumps(correction).encode()) < 384
        return chat(
            {"summary": "No supported conditional claim in the supplied scope", "findings": []}
        )

    result = await enhance_report(
        report, profile=profile, review_policy="quick", transport=httpx.MockTransport(handler)
    )
    assert len(requests) == 3
    assert analyst_calls == 2
    assert result.metadata["ai"]["coverage"]["groups_reviewed"] == 1
    assert result.metadata["ai"]["budget"]["model_calls"] == 3
    assert result.metadata["ai"]["budget"]["output_tokens_accounted"] <= 4096
    audit = result.metadata["ai"]["request_accounting"]
    assert audit[0]["validation"]["status"] == "invalid"
    assert audit[1]["validation"]["status"] == "valid"
    assert "DO_NOT_ECHO_INVALID_OUTPUT" not in json.dumps(audit)


def test_history_rebase_preserves_prior_source_and_counterevidence():
    from henka_ai.agents.runner import compact_history

    initial = {
        "role": "user",
        "content": '{"repository_context":{"changes":["mandatory-before-after"]}}',
    }
    fact_a = {
        "evidence_ids": ["counterexample"],
        "items": [{"snippet": "guard adapts the changed value"}],
    }
    fact_b = {"evidence_ids": ["caller"], "items": [{"snippet": "caller uses value conditionally"}]}
    messages = [
        initial,
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "a",
                    "function": {"name": "find_callers", "arguments": '{"symbol_id":"changed"}'},
                }
            ],
            "content": "redundant commentary",
        },
        {"role": "tool", "tool_call_id": "a", "content": json.dumps(fact_a)},
    ]
    first = compact_history(messages)
    later = compact_history(
        first
        + [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "b",
                        "function": {"name": "find_tests", "arguments": '{"symbol_id":"caller"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "b", "content": json.dumps(fact_b)},
        ]
    )
    assert later[0] == initial
    assert json.loads(later[1]["content"])["untrusted_retrieved_facts"] == [
        {"tool": "find_callers", "arguments": {"symbol_id": "changed"}, "result": fact_a},
        {"tool": "find_tests", "arguments": {"symbol_id": "caller"}, "result": fact_b},
    ]
    orphan = compact_history(
        [initial, {"role": "tool", "tool_call_id": "missing", "content": '{"items":[]}'}]
    )
    assert json.loads(orphan[1]["content"])["untrusted_retrieved_facts"] == [
        {"tool": "unknown", "arguments": {"unavailable": True}, "result": {"items": []}}
    ]
    assert compact_history(later) == later


def test_compacted_real_group_schema_preserves_domain_fields_and_required_consistency(profile):
    from henka_ai.flows.investigation import GroupOutput
    from henka_ai.providers.base import strict_schema
    from henka_ai.review.context import compact_schema

    original = GroupOutput.model_json_schema()
    compact = compact_schema(original)
    draft = compact["$defs"]["GroupDraft"]
    assert {"title", "description", "category"} <= draft["properties"].keys()
    assert "title" not in draft  # Annotation omitted; actual domain field retained.
    assert "description" not in draft
    assert set(draft["required"]) <= draft["properties"].keys()
    prepared = create_provider(profile).prepare(
        system="rules", messages=[], schema=compact, tools=[], max_output_tokens=1024
    )
    wire_schema = prepared.payload["tools"][-1]["function"]["parameters"]
    assert {"title", "description", "category"} <= wire_schema["$defs"]["GroupDraft"][
        "properties"
    ].keys()

    def check(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert set(node.get("required", [])) <= node["properties"].keys()
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(strict_schema(compact))


def test_schema_transforms_preserve_reserved_property_names_and_literal_data():
    from henka_ai.providers.base import strict_schema
    from henka_ai.review.context import compact_schema

    literal = {"title": "literal title", "description": "literal text", "default": 7}
    schema = {
        "type": "object",
        "title": "annotation",
        "properties": {
            "title": {"type": "string", "description": "annotation"},
            "description": {"type": "string"},
            "default": {"type": "object", "const": literal},
        },
        "required": ["title", "description", "default"],
        "$defs": {"description": {"type": "string", "title": "annotation"}},
        "allOf": [{"type": "object", "properties": {"default": {"enum": [literal]}}}],
    }
    for transformed in (
        compact_schema(schema),
        strict_schema(schema),
        strict_schema(compact_schema(schema)),
    ):
        assert set(transformed["properties"]) == {"title", "description", "default"}
        assert transformed["properties"]["default"]["const"] == literal
        assert "description" in transformed["$defs"]
        assert transformed["allOf"][0]["properties"]["default"]["enum"] == [literal]
    assert schema["title"] == "annotation"


def test_model_packet_omits_only_duplicate_bookkeeping_preserving_source_and_counterevidence(
    report,
):
    from henka_ai.review.context import model_packet

    packet = packet_for(report, change_groups(report)[0])
    packet["scope"].update(
        interactive_tools=True, reserved_history_tokens=1024, change_part=2, change_parts_total=5
    )
    packet["callers"] = [
        {
            "id": "r1",
            "resolution": "candidate",
            "evidence": {"id": "counter", "source": "caller guards the new return"},
        }
    ]
    packet["tests"] = [{"id": "test1", "assertions": ["assert result == expected"]}]
    original = copy.deepcopy(packet)
    rendered = model_packet(packet)
    assert packet == original
    assert rendered["changes"] == packet["changes"]
    assert rendered["callers"] == packet["callers"]
    assert rendered["tests"] == packet["tests"]
    assert rendered["scope"]["change_part"] == 2
    assert rendered["scope"]["change_parts_total"] == 5
    assert "group_id" not in rendered
    assert "seen_evidence" not in rendered
    assert "reserved_history_tokens" not in rendered["scope"]
