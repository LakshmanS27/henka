from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from henka_backend.api.schemas import InvestigationCreate, RepositoryCreate
from henka_backend.application.errors import InvestigationCancelled
from henka_backend.application.service import InvestigationService
from henka_backend.jobs.executor import Attempt, execute_investigation
from henka_backend.persistence.models import Investigation, utcnow
from henka_contracts import AnalysisReport


def prepare(database, settings, git_repo):
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base="main", target="change")
    )
    return service, investigation


def report_for(request):
    return AnalysisReport(
        id="test",
        repository_path=request.repo,
        base_ref=request.base,
        target_ref=request.target,
        base_sha=request.base,
        target_sha=request.target,
        effective_base_sha=request.base,
        summary="Controlled analysis result",
    )


def test_generation_fence_blocks_old_attempt(database, settings, git_repo):
    _service, investigation = prepare(database, settings, git_repo)
    old_attempt = str(uuid4())
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        row.status, row.attempt_id, row.generation = "running", old_attempt, 1
    stale = Attempt(database, investigation.id, old_attempt, 1, float("inf"))
    stale.update(stage="indexing")
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        row.attempt_id, row.generation = str(uuid4()), 2
    with pytest.raises(InvestigationCancelled):
        stale.update(report={"cannot": "publish"}, status="completed")


def test_cancel_during_analysis_cannot_publish(database, settings, git_repo):
    service, investigation = prepare(database, settings, git_repo)

    def analyzer(request, check):
        service.cancel(investigation.id)
        check()
        return report_for(request)

    execute_investigation(investigation.id, settings, database=database, analyzer=analyzer)
    result = service.detail(investigation.id)
    assert result.status == "cancelled"
    assert result.report is None


def test_recovery_uses_deterministic_checkpoint(database, settings, git_repo, monkeypatch):
    service, investigation = prepare(database, settings, git_repo)
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        report = AnalysisReport(
            id=investigation.id,
            repository_path=str(git_repo),
            base_ref="main",
            target_ref="change",
            base_sha=row.request["resolved_base"],
            target_sha=row.request["resolved_target"],
            effective_base_sha=row.request["resolved_base"],
            summary="Checkpoint restored",
        )
        row.status = "running"
        row.attempt_id, row.generation, row.attempts = str(uuid4()), 1, 1
        row.heartbeat_at = utcnow() - timedelta(seconds=settings.lease_seconds + 10)
        row.deterministic_report = report.model_dump(mode="json")
    monkeypatch.setattr("henka_backend.jobs.executor.write_artifacts", lambda *args: {"files": {}})

    def never_reanalyze(*args):
        raise AssertionError("completed deterministic stage was repeated")

    execute_investigation(investigation.id, settings, database=database, analyzer=never_reanalyze)
    result = service.detail(investigation.id)
    assert result.status == "completed"
    assert result.report.summary == "Checkpoint restored"
    with database.session() as session:
        assert session.get(Investigation, investigation.id).generation == 2


def test_github_ingestion_is_checkpointed_before_analysis(
    database, settings, git_repo, monkeypatch
):
    from henka_backend.integrations.github_app import GitHubAppSettings, PullRequestSnapshot

    settings = settings.model_copy(
        update={
            "github_fetch_enabled": True,
            "github_repositories": {"example/commerce": "configured"},
        }
    )
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    from henka_backend.application.repositories import resolve_revision

    base, target = resolve_revision(git_repo, "main"), resolve_revision(git_repo, "change")
    investigation = service.create(
        InvestigationCreate(
            repository_id=repository.id, base=base, target=target, comparison="direct"
        ),
        github_context={
            "repository": "example/commerce",
            "number": 42,
            "base_sha": base,
            "head_sha": target,
            "ingest": True,
        },
        defer_git_resolution=True,
    )

    class Client:
        def __init__(self, settings):
            pass

        async def ingest_pull_request(self, repository, number, expected_head_sha=None):
            assert expected_head_sha == target
            return PullRequestSnapshot(repository, number, base, target, base, git_repo)

    monkeypatch.setattr(
        "henka_backend.integrations.github_app.GitHubAppSettings.from_env",
        lambda **kwargs: GitHubAppSettings(
            "123", git_repo / "private-key", {"example/commerce": 1}, git_repo.parent
        ),
    )
    monkeypatch.setattr("henka_backend.integrations.github_app.GitHubAppClient", Client)
    monkeypatch.setattr("henka_backend.jobs.executor.write_artifacts", lambda *args: {"files": {}})

    def analyzer(request, check):
        with database.session() as session:
            row = session.get(Investigation, investigation.id)
            assert row.request["github"]["ingest"] is False
            assert row.request["analysis_repo_path"] == str(git_repo)
        return report_for(request)

    execute_investigation(investigation.id, settings, database=database, analyzer=analyzer)
    result = service.detail(investigation.id)
    assert result.status == "completed", result.error
    assert result.report.metadata["github"]["effective_base_sha"] == base


def test_github_fetch_checks_cancellation_and_caps_its_deadline(
    database, settings, git_repo, monkeypatch
):
    import asyncio

    from henka_backend.application.repositories import resolve_revision
    from henka_backend.integrations.github_app import GitHubAppSettings

    settings = settings.model_copy(
        update={
            "github_fetch_enabled": True,
            "github_repositories": {"example/commerce": "configured"},
            "investigation_timeout_seconds": 10,
        }
    )
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    base, target = resolve_revision(git_repo, "main"), resolve_revision(git_repo, "change")
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base=base, target=target),
        github_context={
            "repository": "example/commerce",
            "number": 42,
            "base_sha": base,
            "head_sha": target,
            "ingest": True,
        },
        defer_git_resolution=True,
    )
    cancelled = []

    class Client:
        def __init__(self, configuration):
            assert 1 <= configuration.timeout_seconds <= 10

        async def ingest_pull_request(self, *args, **kwargs):
            service.cancel(investigation.id)
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

    monkeypatch.setattr(
        "henka_backend.integrations.github_app.GitHubAppSettings.from_env",
        lambda **kwargs: GitHubAppSettings(
            "123", git_repo / "private-key", {"example/commerce": 1}, git_repo.parent
        ),
    )
    monkeypatch.setattr("henka_backend.integrations.github_app.GitHubAppClient", Client)
    execute_investigation(
        investigation.id,
        settings,
        database=database,
        analyzer=lambda *args: pytest.fail("Cancelled ingestion must not reach analysis"),
    )
    assert service.detail(investigation.id).status == "cancelled"
    assert cancelled == [True]
