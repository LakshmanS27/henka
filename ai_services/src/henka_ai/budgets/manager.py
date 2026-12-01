"""Shared, durably reserved investigation budgets; runtime locks never enter graph state."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from henka_ai.config import ProviderProfile
from henka_ai.providers.base import Usage


class BudgetExceeded(RuntimeError):
    pass


class BudgetStore(Protocol):
    """A single attempt owns this ledger. Implementations must fence every operation."""

    async def bind(self, identity: str) -> None: ...
    async def load(self) -> dict[str, Any] | None: ...
    async def save(self, state: dict[str, Any]) -> None: ...


class BudgetLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int = Field(default=60_000, ge=100, le=1_000_000)
    output_tokens: int = Field(default=12_000, ge=100, le=100_000)
    tool_calls: int = Field(default=60, ge=0, le=500)
    model_calls: int = Field(default=24, ge=1, le=100)
    deadline_seconds: float = Field(default=180, gt=0, le=1800)
    max_cost_usd: float = Field(default=2.0, ge=0, le=100)
    concurrency: int = Field(default=2, ge=1, le=4)


class LedgerState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 1
    limits: BudgetLimits
    started_at: float
    expires_at: float
    revision: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0, ge=0)
    unknown_usage: bool = False
    unpriced_calls: int = Field(default=0, ge=0)
    reservations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    protections: dict[str, dict[str, Any]] = Field(default_factory=dict)
    input_counts: dict[str, dict[str, Any]] = Field(default_factory=dict)


@dataclass(frozen=True)
class Reservation:
    input_tokens: int
    output_tokens: int
    estimated_cost: float
    id: str = ""


class BudgetManager:
    def __init__(
        self,
        limits: BudgetLimits | None = None,
        *,
        cancelled: Callable[[], bool] | None = None,
        store: BudgetStore | None = None,
        check_active: Callable[[], Awaitable[None]] | None = None,
    ):
        self.limits = limits or BudgetLimits()
        now = time.time()
        self.state = LedgerState(
            limits=self.limits, started_at=now, expires_at=now + self.limits.deadline_seconds
        )
        self.cancelled = cancelled or (lambda: False)
        self.store, self.check_active = store, check_active
        self.semaphore = asyncio.Semaphore(self.limits.concurrency)
        self._lock = asyncio.Lock()

    async def initialize(self, fallback: dict[str, Any] | None = None) -> None:
        persisted = await self.store.load() if self.store else None
        saved = persisted if persisted is not None else fallback
        if saved:
            state = LedgerState.model_validate(saved)
            if state.version != 1 or state.limits != self.limits:
                raise ValueError("Persisted AI budget version or limits do not match")
            self.state = state
            # Requests outstanding at crash retain their full reservation and unknown usage.
            if any(v["status"] == "reserved" for v in state.reservations.values()):
                self.state.unknown_usage = True
        await self._persist()

    async def _persist(self) -> None:
        if self.check_active:
            await self.check_active()
        self.state.revision += 1
        if self.store:
            await self.store.save(self.serialize())

    def serialize(self) -> dict[str, Any]:
        return self.state.model_dump(mode="json")

    @property
    def input_tokens(self) -> int:
        return self.state.input_tokens

    @property
    def model_calls(self) -> int:
        return self.state.model_calls

    @property
    def output_tokens(self) -> int:
        return self.state.output_tokens

    def checkpoint(self) -> None:
        if self.cancelled():
            raise BudgetExceeded("Investigation cancelled")
        if self.remaining_seconds <= 0:
            raise BudgetExceeded("AI deadline exceeded")
        if (
            self.state.input_tokens > self.limits.input_tokens
            or self.state.output_tokens > self.limits.output_tokens
        ):
            raise BudgetExceeded("Reported provider usage exceeded token budget")
        if self.state.cost_usd > self.limits.max_cost_usd:
            raise BudgetExceeded("Reported provider usage exceeded monetary budget")

    @property
    def remaining_seconds(self) -> float:
        return self.state.expires_at - time.time()

    async def tool(self) -> None:
        async with self._lock:
            self.checkpoint()
            if self.state.tool_calls >= self.limits.tool_calls:
                raise BudgetExceeded("Tool-call budget exceeded")
            self.state.tool_calls += 1
            await self._persist()

    @staticmethod
    def price(profile: ProviderProfile, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * (profile.input_price_per_million or 0)
            + output_tokens * (profile.output_price_per_million or 0)
        ) / 1_000_000

    async def reserve(
        self,
        profile: ProviderProfile,
        input_bound: int,
        output_bound: int,
        *,
        role: str = "investigator",
        attempt: int = 1,
        accounting: dict[str, Any] | None = None,
    ) -> Reservation:
        async with self._lock:
            self.checkpoint()
            cost = self.price(profile, input_bound, output_bound)
            # A critic consumes its protected slot; analysts and retries cannot use it.
            protections = dict(self.state.protections)
            if role == "critic" and protections:
                protections.pop(next(iter(protections)))
            held_input = sum(v["input_tokens"] for v in protections.values())
            held_output = sum(v["output_tokens"] for v in protections.values())
            held_cost = sum(v["cost_usd"] for v in protections.values())
            if self.state.model_calls + len(protections) >= self.limits.model_calls:
                raise BudgetExceeded("Model-call budget exceeded")
            if self.state.input_tokens + input_bound + held_input > self.limits.input_tokens:
                raise BudgetExceeded("Input-token budget exceeded")
            if self.state.output_tokens + output_bound + held_output > self.limits.output_tokens:
                raise BudgetExceeded("Output-token budget exceeded")
            if self.state.cost_usd + cost + held_cost > self.limits.max_cost_usd:
                raise BudgetExceeded("Monetary budget exceeded")
            self.state.protections = protections
            self.state.input_tokens += input_bound
            self.state.output_tokens += output_bound
            self.state.cost_usd += cost
            self.state.model_calls += 1
            if profile.input_price_per_million is None or profile.output_price_per_million is None:
                self.state.unpriced_calls += 1
            key = f"call-{self.state.model_calls:04d}"
            self.state.reservations[key] = {
                "status": "reserved",
                "input_bound": input_bound,
                "output_bound": output_bound,
                "cost_bound": cost,
                "accounting": accounting
                or {
                    "role": role,
                    "input_tokens": input_bound,
                    "method": "utf8_bytes_conservative",
                    "conservative": True,
                },
                "usage": {
                    "provider": profile.provider,
                    "model": profile.model,
                    "role": role,
                    "attempt": attempt,
                    "status": "unknown_usage",
                },
            }
            await self._persist()  # No request may leave the process until this succeeds.
            return Reservation(input_bound, output_bound, cost, key)

    async def protect(
        self, key: str, profile: ProviderProfile, input_tokens: int, output_tokens: int
    ) -> None:
        async with self._lock:
            self.checkpoint()
            if key in self.state.protections:
                return
            holds = list(self.state.protections.values())
            cost = self.price(profile, input_tokens, output_tokens)
            if (
                self.state.model_calls + len(holds) + 2 > self.limits.model_calls
                or self.state.input_tokens + sum(v["input_tokens"] for v in holds) + input_tokens
                >= self.limits.input_tokens
                or self.state.output_tokens + sum(v["output_tokens"] for v in holds) + output_tokens
                >= self.limits.output_tokens
                or self.state.cost_usd + sum(v["cost_usd"] for v in holds) + cost
                > self.limits.max_cost_usd
            ):
                raise BudgetExceeded(
                    "Insufficient budget to preserve independent verification capacity"
                )
            self.state.protections[key] = {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost,
            }
            await self._persist()

    async def release(self, key: str) -> None:
        async with self._lock:
            if self.state.protections.pop(key, None) is not None:
                await self._persist()

    async def remember_input_count(self, key: str, value: dict[str, Any]) -> None:
        async with self._lock:
            self.state.input_counts[key] = value
            await self._persist()

    async def record_validation(self, reservation_id: str, value: dict[str, Any]) -> None:
        async with self._lock:
            reservation = self.state.reservations[reservation_id]
            reservation.setdefault("accounting", {})["validation"] = value
            await self._persist()

    async def settle(
        self, profile: ProviderProfile, reservation: Reservation, usage: Usage | None
    ) -> float | None:
        async with self._lock:
            item = self.state.reservations[reservation.id]
            if item["status"] != "reserved":
                raise ValueError("AI reservation was already settled")
            if usage is None or usage.input_tokens is None or usage.output_tokens is None:
                self.state.unknown_usage = True
                item["status"] = "unknown"
                await self._persist()
                return None
            cost = self.price(profile, usage.input_tokens, usage.output_tokens)
            self.state.input_tokens += usage.input_tokens - reservation.input_tokens
            self.state.output_tokens += usage.output_tokens - reservation.output_tokens
            self.state.cost_usd = max(0, self.state.cost_usd + cost - reservation.estimated_cost)
            priced = (
                profile.input_price_per_million is not None
                and profile.output_price_per_million is not None
            )
            item["status"] = "settled"
            item["usage"].update(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                request_id=usage.request_id,
                estimated_cost_usd=cost if priced else None,
                status="completed",
            )
            await self._persist()
            return cost if priced else None

    async def record_usage(self, reservation: Reservation, record: dict[str, Any]) -> None:
        async with self._lock:
            self.state.reservations[reservation.id]["usage"] = record
            await self._persist()

    def usage_entries(self) -> dict[str, dict[str, Any]]:
        return {key: value["usage"] for key, value in self.state.reservations.items()}

    def snapshot(self) -> dict[str, Any]:
        return {
            "input_tokens_accounted": self.state.input_tokens,
            "output_tokens_accounted": self.state.output_tokens,
            "tool_calls": self.state.tool_calls,
            "model_calls": self.state.model_calls,
            "estimated_cost_usd": None
            if self.state.unpriced_calls
            else round(self.state.cost_usd, 8),
            "priced_cost_subtotal_usd": round(self.state.cost_usd, 8),
            "unpriced_calls": self.state.unpriced_calls,
            "unknown_usage": self.state.unknown_usage,
            "elapsed_seconds": round(time.time() - self.state.started_at, 3),
        }
