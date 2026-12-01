"""Lazy bridge: deterministic analysis never imports the AI runtime."""

from __future__ import annotations

import importlib.util
import json
import os
from typing import Any

from henka_backend.application.errors import ApplicationError
from henka_backend.bootstrap.settings import Settings


def _configured_profiles(settings: Settings) -> list[dict[str, Any]]:
    path = settings.provider_profiles_path
    try:
        raw = path.read_text() if path else os.environ.get("HENKA_AI_PROFILES", "[]")
        if len(raw.encode()) > 100_000:
            raise ValueError("Provider configuration exceeds its byte limit")
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("profiles", data)
            if isinstance(data, dict):
                data = [{"id": name, **config} for name, config in data.items()]
        if (
            not isinstance(data, list)
            or len(data) > 32
            or not all(isinstance(item, dict) for item in data)
        ):
            raise ValueError("profiles must be a list or named mapping")
        return data
    except (ValueError, TypeError, OSError) as exc:
        raise ApplicationError(
            "invalid_provider_configuration", "Provider profiles are not configured correctly", 503
        ) from exc


def public_profiles(settings: Settings) -> list[dict[str, Any]]:
    installed = importlib.util.find_spec("henka_ai") is not None
    return [
        {
            "id": str(profile.get("id", "")),
            "provider": str(profile.get("provider", "")),
            "model": str(profile.get("model", "")),
            "local": profile.get("provider") == "local",
            "context_window_tokens": profile.get("context_window_tokens", 8192),
            "max_output_tokens": profile.get("max_output_tokens", 2048),
            "supports_tools": profile.get("supports_tools", True),
            "structured_output": profile.get("structured_output", "tool"),
            "configured": installed
            and (
                profile.get("provider") == "local"
                or bool(
                    os.environ.get(
                        str(
                            profile.get("api_key_env")
                            or {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(
                                str(profile.get("provider")), ""
                            )
                        )
                    )
                )
            ),
        }
        for profile in _configured_profiles(settings)
    ]


def configured_profile(profile_id: str, settings: Settings):
    from henka_ai.config import ProviderProfile

    raw = next(
        (item for item in _configured_profiles(settings) if item.get("id") == profile_id), None
    )
    if raw is None:
        raise ValueError("Provider profile was not found")
    return ProviderProfile.model_validate(raw)


def validate_profile(profile_id: str | None, data_policy: str, settings: Settings) -> str:
    chosen = profile_id or settings.default_provider_profile
    if not chosen:
        raise ApplicationError(
            "provider_required", "Select a configured provider profile for AI analysis", 422
        )
    profile = next((p for p in public_profiles(settings) if p["id"] == chosen), None)
    if profile is None or not profile["configured"]:
        raise ApplicationError(
            "provider_unavailable", "Selected provider profile is unavailable", 422
        )
    if data_policy == "local_only" and not profile["local"]:
        raise ApplicationError(
            "cloud_not_allowed", "This repository permits local inference only", 403
        )

    try:
        validated = configured_profile(chosen, settings)
        validated.credential()
        validated.check_egress()
    except ValueError as exc:
        raise ApplicationError(
            "invalid_provider_policy",
            "Selected provider profile has incomplete credentials, pricing, capabilities, or data-transfer policy",
            422,
        ) from exc
    return chosen
