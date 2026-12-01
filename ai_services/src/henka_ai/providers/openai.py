from __future__ import annotations

import json
from typing import Any

from henka_ai.providers.base import (
    HTTPProvider,
    ModelResponse,
    PreparedRequest,
    ProviderError,
    ToolCall,
    Usage,
    parse_json,
    strict_schema,
)


class OpenAIProvider(HTTPProvider):
    async def generate(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> ModelResponse:
        return await self.generate_prepared(
            self.prepare(
                system=system,
                messages=messages,
                schema=schema,
                tools=tools,
                max_output_tokens=max_output_tokens,
            )
        )

    def prepare(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> PreparedRequest:
        if tools and not self.profile.supports_tools:
            raise ProviderError("unsupported_tools")
        payload: dict[str, Any] = {
            "model": self.profile.model,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        payload["max_tokens" if self.profile.provider == "local" else "max_completion_tokens"] = (
            max_output_tokens
        )
        native_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]
        if self.profile.structured_output == "tool":
            native_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "submit_result",
                        "description": "Submit the final structured investigation result.",
                        "parameters": strict_schema(schema),
                        "strict": True,
                    },
                }
            )
            payload["tool_choice"] = (
                "auto" if tools else {"type": "function", "function": {"name": "submit_result"}}
            )
        elif self.profile.structured_output == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "investigation_result",
                    "strict": True,
                    "schema": strict_schema(schema),
                },
            }
        else:
            payload["response_format"] = {"type": "json_object"}
            payload["messages"][0]["content"] = (
                system + "\nReturn a JSON object conforming to this schema:\n" + json.dumps(schema)
            )
        if native_tools:
            payload["tools"] = native_tools
        return PreparedRequest(path="/chat/completions", payload=payload)

    async def generate_prepared(self, request: PreparedRequest) -> ModelResponse:
        data, request_id = await self._post(request.path, request.payload, self.headers())
        try:
            choice = data["choices"][0]
            message = choice["message"]
            usage = data.get("usage") or {}
            calls = [
                ToolCall(
                    id=c["id"],
                    name=c["function"]["name"],
                    arguments=parse_json(c["function"]["arguments"]),
                )
                for c in message.get("tool_calls", [])
            ]
            final = [c for c in calls if c.name == "submit_result"]
            if len(final) > 1 or (final and len(calls) > 1):
                raise ProviderError("ambiguous_final_result", usage_unknown=True)
            text = message.get("content") or ""
            parsed = final[0].arguments if final else None
            if text and not calls and not final:
                try:
                    parsed = parse_json(text)
                except ProviderError:
                    parsed = None  # Preserve measured usage and permit one schema repair.
            if choice.get("finish_reason") == "length":
                parsed = None
            return ModelResponse(
                data=parsed,
                text=text,
                tool_calls=[c for c in calls if c.name != "submit_result"],
                stop_reason=choice.get("finish_reason") or "",
                usage=Usage(
                    input_tokens=usage.get("prompt_tokens"),
                    output_tokens=usage.get("completion_tokens"),
                    cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                    request_id=request_id,
                ),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("invalid_provider_response", usage_unknown=True) from exc
