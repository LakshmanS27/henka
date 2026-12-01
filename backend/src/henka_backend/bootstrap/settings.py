"""Deployment configuration. Secrets are never copied into response models."""

from __future__ import annotations

import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr


def _list_env(name: str, default: list[str]) -> list[str]:
    value = os.environ.get(name)
    if not value:
        return default
    if value.lstrip().startswith("["):
        parsed = json.loads(value)
        if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
            raise ValueError(f"{name} must be a JSON string array")
        return parsed
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: str = "postgresql+psycopg://henka:henka@localhost:5432/henka"
    api_token: SecretStr = SecretStr("")
    repository_roots: list[Path] = Field(default_factory=lambda: [Path.cwd()])
    artifact_root: Path = Path(".henka/artifacts")
    cache_root: Path = Field(
        default_factory=lambda: Path(tempfile.gettempdir()) / f"henka-{os.getuid()}" / "cache"
    )
    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8080",
        ]
    )
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )
    provider_profiles_path: Path | None = None
    default_provider_profile: str | None = None
    max_pending_investigations: int = Field(default=100, ge=1, le=10000)
    investigation_timeout_seconds: int = Field(default=600, ge=10, le=3600)
    lease_seconds: int = Field(default=90, ge=15, le=600)
    max_attempts: int = Field(default=3, ge=1, le=10)
    github_webhook_secret: SecretStr = SecretStr("")
    github_repositories: dict[str, str] = Field(default_factory=dict)
    github_fetch_enabled: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        profile_path = os.environ.get("HENKA_AI_PROFILES_FILE")
        return cls(
            database_url=os.environ.get(
                "HENKA_DATABASE_URL", cls.model_fields["database_url"].default
            ),
            api_token=SecretStr(os.environ.get("HENKA_API_TOKEN", "")),
            repository_roots=[
                Path(p).expanduser().resolve()
                for p in _list_env("HENKA_REPOSITORY_ROOTS", [str(Path.cwd())])
            ],
            artifact_root=Path(os.environ.get("HENKA_ARTIFACT_ROOT", ".henka/artifacts"))
            .expanduser()
            .resolve(),
            cache_root=Path(
                os.environ.get(
                    "HENKA_CACHE_ROOT",
                    str(Path(tempfile.gettempdir()) / f"henka-{os.getuid()}" / "cache"),
                )
            )
            .expanduser()
            .resolve(),
            allowed_origins=_list_env(
                "HENKA_ALLOWED_ORIGINS",
                ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8080"],
            ),
            allowed_hosts=_list_env(
                "HENKA_ALLOWED_HOSTS", ["localhost", "127.0.0.1", "testserver"]
            ),
            provider_profiles_path=Path(profile_path).expanduser().resolve()
            if profile_path
            else None,
            default_provider_profile=os.environ.get("HENKA_AI_DEFAULT_PROFILE") or None,
            max_pending_investigations=int(
                os.environ.get("HENKA_MAX_PENDING_INVESTIGATIONS", "100")
            ),
            investigation_timeout_seconds=int(
                os.environ.get("HENKA_INVESTIGATION_TIMEOUT_SECONDS", "600")
            ),
            lease_seconds=int(os.environ.get("HENKA_LEASE_SECONDS", "90")),
            max_attempts=int(os.environ.get("HENKA_MAX_ATTEMPTS", "3")),
            github_webhook_secret=SecretStr(os.environ.get("HENKA_GITHUB_WEBHOOK_SECRET", "")),
            github_repositories=json.loads(os.environ.get("HENKA_GITHUB_REPOSITORIES", "{}")),
            github_fetch_enabled=os.environ.get("HENKA_GITHUB_FETCH_ENABLED", "false").lower()
            in {"1", "true", "yes"},
        )

    @property
    def psycopg_dsn(self) -> str:
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
