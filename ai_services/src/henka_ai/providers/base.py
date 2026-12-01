"""Normalized provider protocol and bounded HTTP transport."""

from __future__ import annotations

import json
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from henka_ai.config import ProviderProfile

MAX_RESPONSE_BYTES = 1_000_000


class ProviderError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False, usage_unknown: bool = False):
        super().__init__(code)
        self.code, self.retryable, self.usage_unknown = code, retryable, usage_unknown


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    arguments: dict[str, Any]


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    request_id: str | None = None


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: dict[str, Any] | None = None
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list, max_length=16)
    usage: Usage = Field(default_factory=Usage)
    stop_reason: str = ""


class PreparedRequest(BaseModel):
    """The exact provider wire input, without credentials or transport state."""

    model_config = ConfigDict(extra="forbid")
    path: str
    payload: dict[str, Any]


class ModelProvider(Protocol):
    profile: ProviderProfile

    def prepare(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> PreparedRequest: ...
    async def generate_prepared(self, request: PreparedRequest) -> ModelResponse: ...
    async def count_input(self, request: PreparedRequest) -> int: ...

    async def generate(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> ModelResponse: ...


def parse_json(value: str) -> dict[str, Any]:
    try:
        data = json.loads(value)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ProviderError("invalid_json", usage_unknown=True) from exc
    if not isinstance(data, dict):
        raise ProviderError("invalid_json_object", usage_unknown=True)
    return data


def transform_schema(schema: Any, *, compact: bool = False, strict: bool = False) -> Any:
    """Traverse schema positions, preserving property names and literal instance data.

    `properties`, `$defs` and similar dictionaries map arbitrary names to schemas;
    those names are never annotation keywords. `const`/`enum` hold data, not schemas.
    """
    mappings = {"properties", "$defs", "definitions", "patternProperties", "dependentSchemas"}
    singles = {
        "items",
        "additionalProperties",
        "contains",
        "propertyNames",
        "unevaluatedProperties",
        "unevaluatedItems",
        "contentSchema",
        "not",
        "if",
        "then",
        "else",
        "additionalItems",
    }
    arrays = {"allOf", "anyOf", "oneOf", "prefixItems"}

    def visit(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key == "default" or (compact and key in {"title", "description"}):
                continue
            if key in mappings and isinstance(value, dict):
                result[key] = {name: visit(child) for name, child in value.items()}
            elif key in arrays and isinstance(value, list):
                result[key] = [visit(child) for child in value]
            elif key in singles:
                result[key] = (
                    [visit(child) for child in value] if isinstance(value, list) else visit(value)
                )
            else:
                result[key] = value
        if strict and (result.get("type") == "object" or "properties" in result):
            result["additionalProperties"] = False
            result["required"] = list(result.get("properties", {}))
        return result

    return visit(json.loads(json.dumps(schema)))


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize object schemas for OpenAI strict mode without dropping fields."""
    return transform_schema(schema, strict=True)


class HTTPProvider:
    def __init__(
        self, profile: ProviderProfile, *, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.profile = profile
        self._transport = transport

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self.profile.credential()
        if self.profile.provider == "anthropic":
            headers.update({"x-api-key": key or "", "anthropic-version": self.profile.api_version})
        elif key:
            headers["Authorization"] = "Bearer " + key
        return headers

    async def count_input(self, request: PreparedRequest) -> int:
        """Count the configured model's actual structured input; never change hosts."""
        path = self.profile.token_count_endpoint or "/messages/count_tokens"
        payload = dict(request.payload)
        for key in ("max_tokens", "max_completion_tokens", "response_format", "tool_choice"):
            # Structured schema remains in tools; OpenAI response_format is meaningful
            # to compatible custom counters, so only Anthropic drops unsupported fields.
            if self.profile.provider == "anthropic" or key in {
                "max_tokens",
                "max_completion_tokens",
            }:
                payload.pop(key, None)
        if self.profile.provider == "local" and path.endswith("/tokenize"):
            payload = {k: v for k, v in payload.items() if k in {"model", "messages", "tools"}}
            payload["add_generation_prompt"] = True
        root_path = self.profile.provider == "local" and path.endswith("/tokenize")
        data, _ = await self._post(path, payload, self.headers(), origin_path=root_path)
        count = data.get("input_tokens", data.get("count"))
        if count is None and isinstance(data.get("tokens"), list):
            count = len(data["tokens"])
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ProviderError("invalid_token_count")
        # A chat-template tokenizer may not accept constrained-output metadata. Keep
        # its omitted schema conservatively accounted rather than silently dropping it.
        if root_path and "response_format" in request.payload:
            count += len(
                json.dumps(
                    request.payload["response_format"], ensure_ascii=False, separators=(",", ":")
                ).encode()
            )
        return count

    async def _post(
        self,
        path: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        *,
        origin_path: bool = False,
    ) -> tuple[dict, str | None]:
        self.profile.check_egress()
        endpoint = self.profile.endpoint + path
        if origin_path:
            parsed = urlsplit(self.profile.endpoint)
            endpoint = urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=self.profile.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                async with client.stream(
                    "POST", endpoint, json=payload, headers=headers
                ) as response:
                    if response.status_code >= 300:
                        # Never include provider response bodies: they may echo source or credentials.
                        raise ProviderError(
                            f"http_{response.status_code}",
                            retryable=response.status_code in {408, 429, 500, 502, 503, 504},
                            usage_unknown=response.status_code == 408
                            or response.status_code >= 500,
                        )
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > MAX_RESPONSE_BYTES:
                            raise ProviderError("response_too_large", usage_unknown=True)
                    try:
                        data = json.loads(content)
                    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                        raise ProviderError(
                            "invalid_provider_response", usage_unknown=True
                        ) from exc
                    if not isinstance(data, dict):
                        raise ProviderError("invalid_provider_response", usage_unknown=True)
                    return data, response.headers.get("x-request-id") or response.headers.get(
                        "request-id"
                    )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderError("transport_error", retryable=True, usage_unknown=True) from exc
