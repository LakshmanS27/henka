"""Signed PR events for explicitly registered local GitHub repository mirrors.

Webhook content never supplies a filesystem path, clone URL, or executable.
By default mirrors contain the event's immutable SHAs. Configured App ingestion
is deferred to the durable worker so webhook acknowledgement remains quick.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any, Literal

from sqlalchemy.exc import IntegrityError

from henka_backend.api.schemas import InvestigationCreate
from henka_backend.application.errors import ApplicationError
from henka_backend.application.service import InvestigationService
from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.models import WebhookDelivery


def receive_pull_request(
    body: bytes,
    signature: str | None,
    delivery: str | None,
    event: str | None,
    service: InvestigationService,
    settings: Settings,
) -> dict[str, Any]:
    secret = settings.github_webhook_secret.get_secret_value()
    if not secret:
        raise ApplicationError("github_disabled", "GitHub webhooks are not configured", 404)
    if len(body) > 1_000_000:
        raise ApplicationError("request_too_large", "Webhook payload exceeds one megabyte", 413)
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature.encode(), expected.encode()):
        raise ApplicationError("invalid_webhook_signature", "Webhook signature is invalid", 401)
    if not delivery or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", delivery):
        raise ApplicationError("invalid_delivery", "Webhook delivery ID is invalid", 422)
    if event == "ping":
        return {"status": "accepted", "delivery_id": delivery}
    if event != "pull_request":
        return {"status": "ignored", "reason": "event_not_supported"}
    try:
        payload = json.loads(body)
        action = payload.get("action")
        if action not in {"opened", "reopened", "synchronize", "ready_for_review"}:
            return {"status": "ignored", "reason": "action_not_supported"}
        full_name = payload["repository"]["full_name"]
        pull = payload["pull_request"]
        base, target = pull["base"]["sha"], pull["head"]["sha"]
        if not isinstance(full_name, str) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name
        ):
            raise ValueError("invalid repository identity")
        if (
            not isinstance(base, str)
            or not isinstance(target, str)
            or not all(
                re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) for value in (base, target)
            )
        ):
            raise ValueError("invalid commit identity")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ApplicationError(
            "invalid_webhook_payload",
            "PR payload must identify a repository and immutable base/head commits",
            422,
        ) from exc
    repository_id = settings.github_repositories.get(full_name)
    if repository_id is None:
        raise ApplicationError(
            "github_repository_not_allowed",
            "GitHub repository is not registered for webhook ingestion",
            403,
        )
    comparison: Literal["direct", "merge-base"] = "merge-base"
    github_metadata = None
    if settings.github_fetch_enabled:
        number = pull.get("number", payload.get("number"))
        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or not 1 <= number <= 1_000_000_000
        ):
            raise ApplicationError("invalid_webhook_payload", "PR number is invalid", 422)
        github_metadata = {
            "repository": full_name,
            "number": number,
            "base_sha": base,
            "head_sha": target,
            "comparison_strategy": "github-api-merge-base",
            "ingest": True,
        }
    investigation = service.create(
        InvestigationCreate(
            repository_id=repository_id, base=base, target=target, comparison=comparison
        ),
        idempotency_key=f"github:{delivery}",
        github_context=github_metadata,
        defer_git_resolution=settings.github_fetch_enabled,
    )
    try:
        with service.database.session() as session:
            if session.get(WebhookDelivery, delivery) is None:
                session.add(WebhookDelivery(id=delivery, investigation_id=investigation.id))
    except IntegrityError:
        # Concurrent identical delivery already created the same idempotent job.
        pass
    return {
        "status": "queued",
        "delivery_id": delivery,
        "investigation_id": investigation.id,
        "head_sha": target,
    }
