"""A bounded specialist task runner over the normalized provider contract."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, TypeVar

from henka_contracts import UsageRecord
from pydantic import BaseModel, ValidationError

from henka_ai.budgets import BudgetExceeded, BudgetManager
from henka_ai.prompts import ROLES, SYSTEM
from henka_ai.providers.base import ModelProvider, ProviderError, Usage
from henka_ai.review.context import ContextExceeded, ContextPacker, compact_schema
from henka_ai.security import redact_value
from henka_ai.tools.repository import RepositoryTools

T = TypeVar("T", bound=BaseModel)


def compact_tool_result(value: Any) -> Any:
    """Remove transport/provenance duplication while retaining source and uncertainty."""
    duplicate = {
        "schema_version",
        "commit_sha",
        "blob_sha",
        "snippet_hash",
        "source_tool",
        "tool_call_id",
        "redacted",
        "next_cursor",
    }
    if isinstance(value, dict):
        return {
            key: compact_tool_result(item) for key, item in value.items() if key not in duplicate
        }
    if isinstance(value, list):
        return [compact_tool_result(item) for item in value]
    return value


def validation_issues(error: ValidationError | ValueError, schema: dict) -> list[dict[str, Any]]:
    known = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            known.update(value.get("properties", {}))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(schema)
    if not isinstance(error, ValidationError):
        return [{"path": "$", "type": "missing_structured_result"}]
    return [
        {
            "path": ".".join(
                str(part) if isinstance(part, int) or part in known else "<additional_field>"
                for part in item["loc"][:4]
            ),
            "type": item["type"],
        }
        for item in error.errors(include_input=False, include_url=False)[:2]
    ]


def compact_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rebase tool protocol overhead into source-preserving untrusted facts."""
    facts = []
    calls: dict[str, dict[str, Any]] = {}
    for message in messages[1:]:
        if message["role"] == "assistant":
            for call in message.get("tool_calls", []):
                function = call.get("function", {})
                try:
                    arguments = json.loads(function.get("arguments", "{}"))
                except (json.JSONDecodeError, TypeError):
                    arguments = {"unavailable": True}
                calls[call["id"]] = {
                    "tool": function.get("name", "unknown"),
                    "arguments": arguments,
                }
        elif message["role"] == "tool":
            origin = calls.get(
                message.get("tool_call_id", ""),
                {"tool": "unknown", "arguments": {"unavailable": True}},
            )
            facts.append(origin | {"result": json.loads(message["content"])})
        elif message["role"] == "user":
            value = json.loads(message["content"])
            if isinstance(value, dict):
                facts.extend(value.get("untrusted_retrieved_facts", []))
    if not facts:
        return messages
    return [
        messages[0],
        {
            "role": "user",
            "content": json.dumps(
                {"untrusted_retrieved_facts": facts}, ensure_ascii=False, separators=(",", ":")
            ),
        },
    ]


class AgentRunner:
    def __init__(
        self,
        provider: ModelProvider,
        budget: BudgetManager,
        tools: RepositoryTools,
        *,
        usage: list[UsageRecord],
        max_rounds: int = 5,
        max_output_tokens: int | None = None,
        accounting: list[dict[str, Any]] | None = None,
        system: str | None = None,
        tool_names: set[str] | None = None,
    ):
        self.provider, self.budget, self.tools, self.usage = provider, budget, tools, usage
        self.max_rounds = max_rounds
        self.max_output_tokens = max_output_tokens or provider.profile.max_output_tokens
        self.accounting = accounting if accounting is not None else []
        self.system = system
        self.tool_names = tool_names
        self.last_reservation_id = ""

    async def run(
        self, role: str, task: dict, output_type: type[T], *, allow_tools: bool = True
    ) -> T:
        messages: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": json.dumps(
                    redact_value(task), ensure_ascii=False, separators=(",", ":")
                ),
            }
        ]
        schema = compact_schema(output_type.model_json_schema())
        system = (
            (self.system or SYSTEM)
            + "\nSpecialist responsibility: "
            + ROLES.get(role, ROLES["investigator"])
        )
        schema_repairs = 0
        for _ in range(self.max_rounds):
            self.budget.checkpoint()
            tools = (
                self.tools.definitions
                if allow_tools and self.provider.profile.supports_tools
                else []
            )
            if self.tool_names is not None:
                tools = [tool for tool in tools if tool["name"] in self.tool_names]
            try:
                response = await self._request(role, system, messages, schema, tools)
            except ContextExceeded:
                rebased = compact_history(messages)
                if rebased == messages:
                    raise
                messages = rebased
                response = await self._request(role, system, messages, schema, tools)
            if response.tool_calls:
                if not tools:
                    raise ProviderError("unexpected_tool_calls")
                if any(
                    call.name not in {tool["name"] for tool in tools}
                    for call in response.tool_calls
                ):
                    raise ProviderError("unadvertised_tool_call")
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": call.name,
                                    "arguments": json.dumps(call.arguments, separators=(",", ":")),
                                },
                            }
                            for call in response.tool_calls
                        ],
                    }
                )
                for call in response.tool_calls:
                    await self.budget.tool()
                    before_seen = set(self.tools.seen_evidence)
                    result = await self.tools.invoke_async(call.name, call.arguments)
                    content = json.dumps(
                        compact_tool_result(result.model_dump(mode="json")),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    if len(content.encode()) > min(
                        2000, self.provider.profile.context_window_tokens // 3
                    ):
                        content = json.dumps(
                            {
                                "error": "result_requires_narrower_query",
                                "truncated": True,
                                "evidence_ids": [],
                            }
                        )
                        self.tools.seen_evidence = before_seen
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": content,
                        }
                    )
                continue
            try:
                if response.stop_reason in {"length", "max_tokens"}:
                    raise ProviderError("output_token_limit")
                if response.data is None:
                    raise ValueError("No structured result was returned")
                validated = output_type.model_validate(response.data)
                await self.budget.record_validation(self.last_reservation_id, {"status": "valid"})
                return validated
            except (ValidationError, ValueError) as error:
                issues = validation_issues(error, schema)
                await self.budget.record_validation(
                    self.last_reservation_id, {"status": "invalid", "issues": issues}
                )
                if schema_repairs >= 1:
                    raise ProviderError("invalid_structured_output") from None
                schema_repairs += 1
                corrected = json.loads(messages[0]["content"])
                corrected["format_correction"] = {
                    "issues": issues,
                    "instruction": "Return one schema-valid JSON object. Include required fields; omit extra fields. Cite supplied evidence only.",
                }
                messages[0] = {
                    "role": "user",
                    "content": json.dumps(corrected, ensure_ascii=False, separators=(",", ":")),
                }
        raise BudgetExceeded(f"Specialist {role} exceeded its bounded tool rounds")

    async def _request(self, role, system, messages, schema, tools):
        profile = self.provider.profile
        prepared = self.provider.prepare(
            system=system,
            messages=messages,
            schema=schema,
            tools=tools,
            max_output_tokens=self.max_output_tokens,
        )
        counted = await ContextPacker(profile).measure(
            prepared, self.max_output_tokens, provider=self.provider, budget=self.budget
        )
        for attempt in range(1, 3):
            self.budget.checkpoint()
            async with self.budget.semaphore:
                account = {
                    "role": role,
                    "input_tokens": counted.tokens,
                    "method": counted.method,
                    "conservative": counted.conservative,
                    "context_window_tokens": profile.context_window_tokens,
                    "max_output_tokens": self.max_output_tokens,
                    "safety_margin_tokens": profile.context_safety_margin_tokens,
                    "attempt": attempt,
                }
                reservation = await self.budget.reserve(
                    profile,
                    counted.tokens,
                    self.max_output_tokens,
                    role=role,
                    attempt=attempt,
                    accounting=account,
                )
                self.accounting.append(account)
                self.last_reservation_id = reservation.id
                started = time.monotonic()
                try:
                    response = await asyncio.wait_for(
                        self.provider.generate_prepared(prepared),
                        timeout=min(profile.timeout_seconds, self.budget.remaining_seconds),
                    )
                except (ProviderError, TimeoutError, asyncio.CancelledError) as error:
                    ambiguous = not isinstance(error, ProviderError) or error.usage_unknown
                    await self.budget.settle(
                        profile,
                        reservation,
                        None if ambiguous else Usage(input_tokens=0, output_tokens=0),
                    )
                    self.usage.append(
                        UsageRecord(
                            provider=profile.provider,
                            model=profile.model,
                            role=role,
                            attempt=attempt,
                            duration_seconds=time.monotonic() - started,
                            status="unknown_usage"
                            if ambiguous
                            else getattr(error, "code", "failed"),
                        )
                    )
                    await self.budget.record_usage(
                        reservation, self.usage[-1].model_dump(mode="json")
                    )
                    if isinstance(error, asyncio.CancelledError):
                        raise
                    if isinstance(error, ProviderError) and error.retryable and attempt == 1:
                        self.budget.checkpoint()
                        await asyncio.sleep(min(0.25, max(0, self.budget.remaining_seconds)))
                        continue
                    if isinstance(error, TimeoutError):
                        raise BudgetExceeded("Model request deadline exceeded") from error
                    raise
                cost = await self.budget.settle(profile, reservation, response.usage)
                self.usage.append(
                    UsageRecord(
                        provider=profile.provider,
                        model=profile.model,
                        role=role,
                        request_id=response.usage.request_id,
                        input_tokens=response.usage.input_tokens,
                        output_tokens=response.usage.output_tokens,
                        estimated_cost_usd=cost,
                        duration_seconds=time.monotonic() - started,
                        attempt=attempt,
                        status="unknown_usage"
                        if response.usage.input_tokens is None
                        or response.usage.output_tokens is None
                        else "completed",
                    )
                )
                await self.budget.record_usage(reservation, self.usage[-1].model_dump(mode="json"))
                self.budget.checkpoint()
                return response
        raise ProviderError("retry_exhausted")
