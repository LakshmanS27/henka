from __future__ import annotations

import subprocess

import pytest
from fastapi.testclient import TestClient
from henka_backend.api.app import create_app
from henka_backend.persistence.models import Investigation
from sqlalchemy import func, select


def client(database, settings, enqueue=None):
    return TestClient(create_app(settings, database, enqueue or (lambda _session, _id: 1)))


AUTH = {"Authorization": "Bearer fixture-local-token"}


def test_auth_origin_and_health(database, settings):
    api = client(database, settings)
    assert api.get("/health").status_code == 200
    assert api.get("/api/v1/repositories").status_code == 401
    assert (
        api.get("/api/v1/repositories", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert (
        api.get(
            "/api/v1/repositories", headers={**AUTH, "Origin": "https://malicious.test"}
        ).status_code
        == 403
    )
    assert api.get("/api/v1/repositories", headers=AUTH).json()["items"] == []
    assert (
        api.get("/api/v1/repositories", headers={**AUTH, "Host": "malicious.test"}).status_code
        == 400
    )


def test_registration_restricts_paths_and_preserves_policy(database, settings, git_repo):
    api = client(database, settings)
    assert api.post("/api/v1/repositories", headers=AUTH, json={"path": "/etc"}).status_code == 403
    body = {"path": str(git_repo), "data_policy": "local_only"}
    registered = api.post("/api/v1/repositories", headers=AUTH, json=body)
    assert registered.status_code == 201
    assert (
        api.post("/api/v1/repositories", headers=AUTH, json=body).json()["id"]
        == registered.json()["id"]
    )
    assert (
        api.post(
            "/api/v1/repositories", headers=AUTH, json={**body, "data_policy": "cloud_allowed"}
        ).status_code
        == 409
    )


def test_create_pins_refs_idempotency_and_cancel(database, settings, git_repo):
    queued = []
    api = client(database, settings, lambda session, inv_id: queued.append(inv_id) or 42)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    body = {"repository_id": repo["id"], "base": "main", "target": "change"}
    headers = {**AUTH, "Idempotency-Key": "same-request"}
    first = api.post("/api/v1/investigations", headers=headers, json=body)
    assert first.status_code == 202, first.text
    second = api.post("/api/v1/investigations", headers=headers, json=body)
    assert second.json()["id"] == first.json()["id"]
    assert len(queued) == 1
    assert (
        api.post(
            "/api/v1/investigations", headers=headers, json={**body, "target": "main"}
        ).status_code
        == 409
    )
    with database.session() as session:
        row = session.get(Investigation, first.json()["id"])
        assert (
            row.request["resolved_target"]
            == subprocess.check_output(
                ["git", "-C", str(git_repo), "rev-parse", "change"], text=True
            ).strip()
        )
        assert len(row.request["resolved_base"]) == 40
    assert (
        api.get(f"/api/v1/investigations/{first.json()['id']}/report", headers=AUTH).status_code
        == 409
    )
    cancelled = api.post(f"/api/v1/investigations/{first.json()['id']}/cancel", headers=AUTH)
    assert cancelled.json()["status"] == "cancelled"
    assert (
        api.get("/api/v1/investigations", headers=AUTH).json()["items"][0]["id"]
        == first.json()["id"]
    )


def test_failed_enqueue_rolls_back_investigation(database, settings, git_repo):
    def unavailable(_session, _id):
        raise ConnectionError("queue unavailable")

    api = client(database, settings, unavailable)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    with pytest.raises(ConnectionError):
        api.post(
            "/api/v1/investigations",
            headers=AUTH,
            json={"repository_id": repo["id"], "base": "main", "target": "change"},
        )
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(Investigation)) == 0


def test_input_errors_are_bounded_and_do_not_echo_secrets(database, settings):
    api = client(database, settings)
    response = api.post(
        "/api/v1/investigations",
        headers=AUTH,
        json={
            "repository_id": "missing",
            "base": "main",
            "target": "HEAD",
            "password": "secret-value",
        },
    )
    assert response.status_code == 422
    assert "secret-value" not in response.text
    assert api.get("/api/v1/repositories?cursor=bad", headers=AUTH).status_code == 422
    assert api.get("/api/v1/investigations/missing", headers=AUTH).status_code == 404


def test_local_repository_cannot_select_cloud(database, settings, git_repo, monkeypatch):
    monkeypatch.setattr(
        "henka_backend.application.providers.public_profiles",
        lambda _: [
            {
                "id": "cloud",
                "provider": "openai",
                "model": "test",
                "local": False,
                "configured": True,
            }
        ],
    )
    api = client(database, settings)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    response = api.post(
        "/api/v1/investigations",
        headers=AUTH,
        json={
            "repository_id": repo["id"],
            "base": "main",
            "target": "change",
            "mode": "single-agent",
            "provider_profile_id": "cloud",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cloud_not_allowed"


def test_source_preview_is_read_only_and_never_enqueues_or_calls_models(
    database, settings, git_repo, monkeypatch
):
    import henka_ai

    def no_inference(*args, **kwargs):
        raise AssertionError("Preview must not perform inference")

    monkeypatch.setattr(henka_ai, "enhance_report", no_inference)
    queued = []
    api = client(database, settings, lambda _session, inv_id: queued.append(inv_id) or 1)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    before = subprocess.check_output(["git", "-C", str(git_repo), "status", "--porcelain=v1", "-z"])
    response = api.post(
        "/api/v1/investigations/preview",
        headers=AUTH,
        json={"repository_id": repo["id"], "base": "main", "target": "change"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["source_mode"] == "committed"
    assert data["forecast"]["estimated_model_calls"] == 0
    assert any(item["path"] == "pricing.py" and item["selected"] for item in data["changed_files"])
    assert queued == []
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(Investigation)) == 0
    assert (
        subprocess.check_output(["git", "-C", str(git_repo), "status", "--porcelain=v1", "-z"])
        == before
    )


def test_working_preview_lists_selection_and_provider_budget_ceiling_without_egress(
    database, settings, git_repo, monkeypatch
):
    import json

    monkeypatch.setenv(
        "HENKA_AI_PROFILES",
        json.dumps(
            [
                {
                    "id": "local-preview",
                    "provider": "local",
                    "model": "configured-model",
                    "context_window_tokens": 4096,
                    "max_output_tokens": 512,
                }
            ]
        ),
    )
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 11\n")
    (git_repo / "new_consumer.py").write_text(
        "from pricing import discount\n\ndef consume(total):\n    return discount(total)\n"
    )
    (git_repo / ".env").write_text("PRIVATE_TEST_SECRET=must-not-appear")
    api = client(database, settings)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    request = {
        "repository_id": repo["id"],
        "base": "HEAD",
        "target": "HEAD",
        "source_mode": "working-tree",
        "mode": "multi-agent",
        "review_policy": "quick",
        "provider_profile_id": "local-preview",
    }
    response = api.post("/api/v1/investigations/preview", headers=AUTH, json=request)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["capture_hash"]
    assert "new_consumer.py" in data["untracked_candidates"]
    assert ".env" not in data["untracked_candidates"]
    assert "must-not-appear" not in response.text
    assert data["forecast"]["basis"] == "diff-metadata"
    assert data["forecast"]["context_window_tokens"] == 4096
    assert 0 < data["forecast"]["estimated_model_calls"] <= 4
    assert data["forecast"]["estimated_cost_usd"] is None
    assert "ceiling" in " ".join(data["forecast"]["limitations"])
    profiles = api.get("/api/v1/providers", headers=AUTH).json()["items"]
    assert profiles[0]["context_window_tokens"] == 4096
    assert profiles[0]["supports_tools"] is True


def test_expected_working_capture_hash_rejects_changed_preview_via_api(
    database, settings, git_repo
):
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 11\n")
    api = client(database, settings)
    repo = api.post("/api/v1/repositories", headers=AUTH, json={"path": str(git_repo)}).json()
    request = {
        "repository_id": repo["id"],
        "base": "HEAD",
        "target": "HEAD",
        "source_mode": "working-tree",
    }
    preview = api.post("/api/v1/investigations/preview", headers=AUTH, json=request)
    assert preview.status_code == 200
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 22\n")
    response = api.post(
        "/api/v1/investigations",
        headers=AUTH,
        json={**request, "expected_capture_hash": preview.json()["capture_hash"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "working_changes_changed"
