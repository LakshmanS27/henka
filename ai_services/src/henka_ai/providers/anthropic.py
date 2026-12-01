from __future__ import annotations

from typing import Any

from henka_ai.providers.base import (
    HTTPProvider,
    ModelResponse,
    PreparedRequest,
    ProviderError,
    ToolCall,
    Usage,
)


class AnthropicProvider(HTTPProvider):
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
        if not self.profile.supports_tools:
            raise ProviderError("unsupported_tools")
        # Translate the normalized OpenAI-style transcript at this boundary only.
        transcript: list[dict] = []
        for message in messages:
            role = message["role"]
            if role == "tool":
                item = {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": message["tool_call_id"],
                            "content": message["content"],
                        }
                    ],
                }
                if (
                    transcript
                    and transcript[-1]["role"] == "user"
                    and isinstance(transcript[-1]["content"], list)
                ):
                    transcript[-1]["content"].extend(item["content"])
                else:
                    transcript.append(item)
            elif role == "assistant" and message.get("tool_calls"):
                import json

                transcript.append(
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": call["id"],
                                "name": call["function"]["name"],
                                "input": json.loads(call["function"]["arguments"]),
                            }
                            for call in message["tool_calls"]
                        ],
                    }
                )
            else:
                transcript.append({"role": role, "content": message["content"]})
        native_tools = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]
        native_tools.append(
            {
                "name": "submit_result",
                "description": "Submit the final structured investigation result.",
                "input_schema": schema,
            }
        )
        payload = {
            "model": self.profile.model,
            "max_tokens": max_output_tokens,
            "system": system,
            "messages": transcript,
            "tools": native_tools,
            "tool_choice": {"type": "auto"} if tools else {"type": "tool", "name": "submit_result"},
        }
        return PreparedRequest(path="/messages", payload=payload)

    async def generate_prepared(self, request: PreparedRequest) -> ModelResponse:
        data, request_id = await self._post(request.path, request.payload, self.headers())
        try:
            calls = [
                ToolCall(id=block["id"], name=block["name"], arguments=block["input"])
                for block in data["content"]
                if block["type"] == "tool_use"
            ]
            final = [call for call in calls if call.name == "submit_result"]
            if len(final) > 1 or (final and len(calls) > 1):
                raise ProviderError("ambiguous_final_result", usage_unknown=True)
            usage = data.get("usage") or {}
            return ModelResponse(
                data=final[0].arguments
                if final and data.get("stop_reason") != "max_tokens"
                else None,
                text="\n".join(b.get("text", "") for b in data["content"] if b["type"] == "text"),
                tool_calls=[c for c in calls if c.name != "submit_result"],
                stop_reason=data.get("stop_reason") or "",
                usage=Usage(
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                    cached_tokens=usage.get("cache_read_input_tokens"),
                    request_id=request_id,
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("invalid_provider_response", usage_unknown=True) from exc
