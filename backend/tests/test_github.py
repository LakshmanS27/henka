from __future__ import annotations

import hashlib
import hmac
import json
import subprocess

import pytest
from henka_backend.api.schemas import RepositoryCreate
from henka_backend.application.errors import ApplicationError
from henka_backend.application.service import InvestigationService
from henka_backend.integrations.github import receive_pull_request
from henka_backend.persistence.models import Investigation
from pydantic import SecretStr


def test_signature_deduplication_and_no_payload_controlled_ingest(database, settings, git_repo):
    queued = []
    service = InvestigationService(
        database, settings, lambda _session, inv_id: queued.append(inv_id) or 1
    )
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    settings = settings.model_copy(
        update={
            "github_webhook_secret": SecretStr("test-webhook-secret"),
            "github_repositories": {"example/commerce": repository.id},
        }
    )

    def sha(ref):
        return subprocess.check_output(
            ["git", "-C", str(git_repo), "rev-parse", ref], text=True
        ).strip()

    payload = {
        "action": "synchronize",
        "repository": {
            "full_name": "example/commerce",
            "clone_url": "http://169.254.169.254/latest/meta-data",
        },
        "pull_request": {
            "base": {"sha": sha("main")},
            "head": {"sha": sha("change"), "repo": {"clone_url": "file:///etc/passwd"}},
        },
    }
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
    result = receive_pull_request(body, signature, "delivery-1", "pull_request", service, settings)
    repeated = receive_pull_request(
        body, signature, "delivery-1", "pull_request", service, settings
    )
    assert result["investigation_id"] == repeated["investigation_id"]
    assert len(queued) == 1
    detail = service.detail(result["investigation_id"])
    assert detail.target == sha("change")
    assert detail.comparison == "merge-base"
    with pytest.raises(ApplicationError) as error:
        receive_pull_request(
            body, "sha256=invalid", "delivery-2", "pull_request", service, settings
        )
    assert error.value.status_code == 401
    payload["repository"]["full_name"] = "attacker/repository"
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
    with pytest.raises(ApplicationError) as error:
        receive_pull_request(body, signature, "delivery-3", "pull_request", service, settings)
    assert error.value.code == "github_repository_not_allowed"


def test_github_disabled_without_secret(database, settings):
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    with pytest.raises(ApplicationError) as error:
        receive_pull_request(b"{}", None, "delivery", "ping", service, settings)
    assert error.value.status_code == 404


def test_configured_app_ingestion_is_queued_without_network_or_local_object_lookup(
    database, settings, git_repo
):
    observed = []

    def enqueue(session, investigation_id):
        observed.append(dict(session.get(Investigation, investigation_id).request))
        return 1

    service = InvestigationService(database, settings, enqueue)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    settings = settings.model_copy(
        update={
            "github_webhook_secret": SecretStr("secret"),
            "github_repositories": {"example/commerce": repository.id},
            "github_fetch_enabled": True,
        }
    )
    service.settings = settings
    payload = {
        "action": "opened",
        "number": 42,
        "repository": {"full_name": "example/commerce"},
        "pull_request": {"base": {"sha": "a" * 40}, "head": {"sha": "b" * 40}},
    }
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    result = receive_pull_request(
        body, signature, "queued-fetch", "pull_request", service, settings
    )
    assert result["status"] == "queued"
    assert len(observed) == 1
    assert observed[0]["github"]["ingest"] is True
    assert observed[0]["github"]["number"] == 42
    assert observed[0]["resolved_target"] == "b" * 40
