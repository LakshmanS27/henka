"""Deployment-owned profiles. Credentials are referenced, never serialized."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProviderProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    provider: Literal["openai", "anthropic", "local"]
    model: str = Field(min_length=1, max_length=200)
    model_revision: str | None = Field(default=None, max_length=200)
    review_cache_ttl_seconds: int = Field(default=3600, ge=0, le=604800)
    base_url: str | None = None
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    api_version: str = "2023-06-01"
    supports_tools: bool = True
    structured_output: Literal["json_schema", "json_object", "tool"] = "tool"
    allow_cloud_egress: bool = False
    local_only: bool = False
    timeout_seconds: float = Field(default=45, gt=0, le=180)
    max_output_tokens: int = Field(default=2048, ge=128, le=12000)
    context_window_tokens: int = Field(default=8192, ge=1024, le=2_000_000)
    max_input_tokens_per_request: int | None = Field(default=None, ge=256, le=2_000_000)
    context_safety_margin_tokens: int = Field(default=128, ge=32, le=8192)
    token_counting: Literal["utf8", "tiktoken", "provider"] = "utf8"
    tokenizer_model: str | None = Field(default=None, max_length=200)
    token_count_endpoint: str | None = Field(default=None, max_length=200)
    input_price_per_million: float | None = Field(default=None, ge=0)
    output_price_per_million: float | None = Field(default=None, ge=0)
    pricing_version: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_policy(self):
        if self.provider == "local":
            endpoint = self.base_url or "http://127.0.0.1:11434/v1"
        else:
            endpoint = (
                self.base_url
                or {
                    "openai": "https://api.openai.com/v1",
                    "anthropic": "https://api.anthropic.com/v1",
                }[self.provider]
            )
        parsed = urlparse(endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("Provider endpoint must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Provider endpoints cannot contain credentials, query, or fragment")
        if self.provider != "local" and parsed.scheme != "https":
            raise ValueError("Cloud provider endpoints require HTTPS")
        if self.local_only and self.provider != "local":
            raise ValueError("A local-only profile must use the local provider")
        if self.token_count_endpoint and (
            not self.token_count_endpoint.startswith("/")
            or self.token_count_endpoint.startswith("//")
            or any(c in self.token_count_endpoint for c in ("?", "#", "..", ":"))
        ):
            raise ValueError("Token count endpoint must be a relative API path")
        if (
            self.token_counting == "provider"
            and self.provider != "anthropic"
            and not self.token_count_endpoint
        ):
            raise ValueError("Configure the served model's token count endpoint")
        if self.token_counting == "tiktoken" and self.provider != "openai":
            raise ValueError("Use a matching served-model count endpoint for non-OpenAI models")
        if (
            self.max_input_tokens_per_request
            and self.max_input_tokens_per_request >= self.context_window_tokens
        ):
            raise ValueError("Per-request input cap must leave room for output and safety margin")
        if self.provider == "anthropic" and (
            self.structured_output != "tool" or not self.supports_tools
        ):
            raise ValueError("The Anthropic adapter requires tool-based structured output")
        if (
            self.provider == "local"
            and self.structured_output == "tool"
            and not self.supports_tools
        ):
            raise ValueError("A model without tools must select json_object or json_schema output")
        return self

    @property
    def endpoint(self) -> str:
        return (
            self.base_url
            or {
                "openai": "https://api.openai.com/v1",
                "anthropic": "https://api.anthropic.com/v1",
                "local": "http://127.0.0.1:11434/v1",
            }[self.provider]
        ).rstrip("/")

    def credential(self) -> str | None:
        variable = (
            self.api_key_env
            or {
                "openai": "OPENAI_API_KEY",
                "anthropic": "ANTHROPIC_API_KEY",
                "local": "HENKA_LOCAL_API_KEY",
            }[self.provider]
        )
        key = os.environ.get(variable)
        if self.provider != "local" and not key:
            raise ValueError(f"Credential environment variable {variable} is not set")
        return key

    def check_egress(self) -> None:
        if self.provider != "local" and not self.allow_cloud_egress:
            raise ValueError("Cloud inference is disabled for this provider profile")
        if self.provider != "local" and (
            self.input_price_per_million is None
            or self.output_price_per_million is None
            or not self.pricing_version
        ):
            raise ValueError("Cloud inference requires explicit versioned input/output pricing")


def load_profiles() -> dict[str, ProviderProfile]:
    """Read trusted deployment configuration, never a repository's config files."""
    inline = os.environ.get("HENKA_AI_PROFILES")
    filename = os.environ.get("HENKA_AI_PROFILES_FILE") or os.environ.get("HENKA_PROVIDER_PROFILES")
    if inline and filename:
        raise ValueError("Set HENKA_AI_PROFILES or HENKA_AI_PROFILES_FILE, not both")
    raw = inline or (Path(filename).read_text(encoding="utf-8") if filename else "[]")
    if len(raw.encode("utf-8")) > 100_000:
        raise ValueError("Provider profile configuration is too large")
    values = json.loads(raw)
    if isinstance(values, dict) and "profiles" in values:
        values = values["profiles"]
    if isinstance(values, dict):
        values = [dict(value, id=key) for key, value in values.items()]
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("Provider configuration must contain at most 32 profiles")
    profiles = [ProviderProfile.model_validate(value) for value in values]
    if len({profile.id for profile in profiles}) != len(profiles):
        raise ValueError("Provider profile IDs must be unique")
    return {profile.id: profile for profile in profiles}


def public_profiles(profiles: dict[str, ProviderProfile] | None = None) -> list[dict]:
    """Expose selection metadata without URLs, env variable names, or credentials."""
    return [
        {
            "id": p.id,
            "provider": p.provider,
            "model": p.model,
            "local": p.provider == "local",
            "supports_tools": p.supports_tools,
            "context_window_tokens": p.context_window_tokens,
            "max_input_tokens_per_request": p.max_input_tokens_per_request,
            "max_output_tokens": p.max_output_tokens,
            "token_counting": p.token_counting,
            "configured": bool(
                p.provider == "local"
                or os.environ.get(
                    p.api_key_env
                    or ("OPENAI_API_KEY" if p.provider == "openai" else "ANTHROPIC_API_KEY")
                )
            ),
        }
        for p in (profiles if profiles is not None else load_profiles()).values()
    ]
