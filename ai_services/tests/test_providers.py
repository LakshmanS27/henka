import json

import httpx
import pytest
from henka_ai.config import ProviderProfile, load_profiles, public_profiles
from henka_ai.providers import ProviderError, create_provider

SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


@pytest.mark.parametrize("kind", ["openai", "anthropic", "local"])
async def test_provider_contract_final_output_usage_and_credentials(kind, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_SECRET", "credential-never-logged")
    profile = ProviderProfile(
        id="test",
        provider=kind,
        model="fixture",
        api_key_env="TEST_PROVIDER_SECRET",
        allow_cloud_egress=True,
        input_price_per_million=1,
        output_price_per_million=2,
        pricing_version="fixture",
    )

    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == "fixture"
        if kind == "anthropic":
            assert request.url.path == "/v1/messages"
            assert request.headers["x-api-key"] == "credential-never-logged"
            assert body["tool_choice"]["name"] == "submit_result"
            return httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "submit_result",
                            "input": {"summary": "ok"},
                        }
                    ],
                    "usage": {"input_tokens": 15, "output_tokens": 7},
                    "stop_reason": "tool_use",
                },
                headers={"request-id": "req1"},
            )
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer credential-never-logged"
        assert body["tool_choice"]["function"]["name"] == "submit_result"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "t1",
                                    "function": {
                                        "name": "submit_result",
                                        "arguments": '{"summary":"ok"}',
                                    },
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 15, "completion_tokens": 7},
            },
            headers={"x-request-id": "req1"},
        )

    response = await create_provider(profile, transport=httpx.MockTransport(handler)).generate(
        system="system",
        messages=[{"role": "user", "content": "data"}],
        schema=SCHEMA,
        tools=[],
        max_output_tokens=200,
    )
    assert response.data == {"summary": "ok"}
    assert response.usage.input_tokens == 15
    assert response.usage.output_tokens == 7
    assert response.usage.request_id == "req1"
    assert response.tool_calls == []


@pytest.mark.parametrize("kind", ["openai", "anthropic", "local"])
async def test_provider_contract_tool_calls(kind, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    profile = ProviderProfile(
        id="test",
        provider=kind,
        model="fixture",
        allow_cloud_egress=True,
        input_price_per_million=1,
        output_price_per_million=1,
        pricing_version="fixture",
    )

    def handler(request):
        if kind == "anthropic":
            return httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "call1",
                            "name": "get_evidence",
                            "input": {"evidence_id": "e1"},
                        }
                    ],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "call1",
                                    "function": {
                                        "name": "get_evidence",
                                        "arguments": '{"evidence_id":"e1"}',
                                    },
                                }
                            ]
                        }
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    response = await create_provider(profile, transport=httpx.MockTransport(handler)).generate(
        system="s",
        messages=[{"role": "user", "content": "data"}],
        schema=SCHEMA,
        tools=[
            {
                "name": "get_evidence",
                "description": "read",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
        max_output_tokens=200,
    )
    assert response.data is None
    assert response.tool_calls[0].name == "get_evidence"
    assert response.tool_calls[0].arguments == {"evidence_id": "e1"}


async def test_provider_errors_hide_response_body(profile):
    provider = create_provider(
        profile, transport=httpx.MockTransport(lambda r: httpx.Response(429, text="source-secret"))
    )
    with pytest.raises(ProviderError) as exc:
        await provider.generate(
            system="s", messages=[], schema=SCHEMA, tools=[], max_output_tokens=200
        )
    assert exc.value.retryable
    assert "source-secret" not in str(exc.value)


async def test_local_json_mode_without_tool_support():
    profile = ProviderProfile(
        id="local",
        provider="local",
        model="fixture",
        supports_tools=False,
        structured_output="json_object",
    )

    def handler(request):
        payload = json.loads(request.content)
        assert "tools" not in payload
        assert payload["response_format"] == {"type": "json_object"}
        assert '"summary"' in payload["messages"][0]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"summary":"ok"}'}}]})

    result = await create_provider(profile, transport=httpx.MockTransport(handler)).generate(
        system="s", messages=[], schema=SCHEMA, tools=[], max_output_tokens=200
    )
    assert result.data == {"summary": "ok"}
    assert result.usage.input_tokens is None


async def test_cloud_policy_before_network(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "key")
    called = False

    def handler(request):
        nonlocal called
        called = True
        return httpx.Response(200)

    provider = create_provider(
        ProviderProfile(id="cloud", provider="openai", model="test"),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="Cloud inference is disabled"):
        await provider.generate(
            system="s", messages=[], schema=SCHEMA, tools=[], max_output_tokens=200
        )
    assert not called


def test_profiles_public_config_never_exposes_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-expose")
    monkeypatch.setenv(
        "HENKA_AI_PROFILES", json.dumps([{"id": "cloud", "provider": "openai", "model": "fixture"}])
    )
    profiles = load_profiles()
    result = public_profiles(profiles)
    assert result == [
        {
            "id": "cloud",
            "provider": "openai",
            "model": "fixture",
            "local": False,
            "supports_tools": True,
            "context_window_tokens": 8192,
            "max_input_tokens_per_request": None,
            "max_output_tokens": 2048,
            "token_counting": "utf8",
            "configured": True,
        }
    ]
    assert "do-not-expose" not in json.dumps(result)
    assert "api_key_env" not in json.dumps(result)


def test_profiles_validate_duplicate_ids_and_endpoint_secrets(monkeypatch):
    monkeypatch.setenv(
        "HENKA_AI_PROFILES",
        '[{"id":"x","provider":"local","model":"m"},{"id":"x","provider":"local","model":"m"}]',
    )
    with pytest.raises(ValueError, match="unique"):
        load_profiles()
    with pytest.raises(ValueError, match="credentials"):
        ProviderProfile(
            id="local", provider="local", model="x", base_url="http://secret:password@localhost/v1"
        )


async def test_no_redirect_following(profile):
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(307, headers={"location": "http://other-host/v1"})

    with pytest.raises(ProviderError, match="http_307"):
        await create_provider(profile, transport=httpx.MockTransport(handler)).generate(
            system="s", messages=[], schema=SCHEMA, tools=[], max_output_tokens=200
        )
    assert len(urls) == 1
