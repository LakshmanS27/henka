from __future__ import annotations

import hashlib
import subprocess
from datetime import timedelta

import pytest
from henka_backend.api.schemas import InvestigationCreate, RepositoryCreate
from henka_backend.application.errors import ApplicationError
from henka_backend.application.service import InvestigationService
from henka_backend.jobs.executor import execute_investigation
from henka_backend.persistence.json_blobs import PrivateJSONBlobs
from henka_backend.persistence.models import Investigation, utcnow
from sqlalchemy import func, select


def state(repo):
    return {
        "status": subprocess.check_output(
            ["git", "-C", str(repo), "status", "--porcelain=v1", "-z"]
        ),
        "index": (repo / ".git/index").read_bytes(),
        "head": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"]),
        "objects": sorted(
            str(path.relative_to(repo))
            for path in (repo / ".git/objects").rglob("*")
            if path.is_file()
        ),
        "source": (repo / "pricing.py").read_bytes(),
    }


def setup_working(database, settings, repo, enqueue=None):
    service = InvestigationService(database, settings, enqueue or (lambda _session, _id: 1))
    registration = service.add_repository(RepositoryCreate(path=str(repo)))
    request = InvestigationCreate(
        repository_id=registration.id,
        base="HEAD",
        target="HEAD",
        source_mode="working-tree",
        review_policy="quick",
        untracked_paths=["bonus.py"],
    )
    (repo / "pricing.py").write_text("def discount(total):\n    return 11\n")
    (repo / "bonus.py").write_text(
        "from pricing import discount\n\ndef apply_bonus(total):\n    return discount(total)\n"
    )
    return service, request


def test_working_preview_and_creation_do_not_mutate_git_and_idempotency_keeps_first_capture(
    database, settings, git_repo
):
    service, request = setup_working(database, settings, git_repo)
    before = state(git_repo)
    preview = service.preview(request)
    assert preview.capture_hash
    assert {item.path for item in preview.changed_files} >= {"pricing.py", "bonus.py"}
    assert preview.forecast.estimated_model_calls == 0
    assert state(git_repo) == before
    investigation = service.create(
        request.model_copy(update={"expected_capture_hash": preview.capture_hash}), "working-once"
    )
    assert investigation.source_mode == "working-tree"
    assert investigation.review_policy == "quick"
    assert investigation.capture_hash == preview.capture_hash
    assert state(git_repo) == before
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        reference = dict(row.request["working_capture"])
    capture_path = PrivateJSONBlobs(settings.artifact_root).path(reference)
    captured_bytes = capture_path.read_bytes()
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 999\n")
    repeated = service.create(
        request.model_copy(update={"expected_capture_hash": preview.capture_hash}), "working-once"
    )
    assert repeated.id == investigation.id
    assert capture_path.read_bytes() == captured_bytes
    assert len(list(capture_path.parent.glob("*.json"))) == 1


def test_stale_preview_is_rejected_before_enqueue_and_no_capture_is_persisted(
    database, settings, git_repo
):
    queued = []
    service, request = setup_working(
        database, settings, git_repo, lambda _session, inv_id: queued.append(inv_id) or 1
    )
    preview = service.preview(request)
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 12\n")
    before = state(git_repo)
    with pytest.raises(ApplicationError) as rejected:
        service.create(request.model_copy(update={"expected_capture_hash": preview.capture_hash}))
    assert rejected.value.code == "working_changes_changed"
    assert rejected.value.status_code == 409
    assert queued == []
    assert state(git_repo) == before
    assert not list(settings.artifact_root.rglob("*.json"))


def test_failed_enqueue_rolls_back_and_removes_its_owned_capture(database, settings, git_repo):
    def fail(_session, _id):
        raise ConnectionError("Simulated queue outage")

    service, request = setup_working(database, settings, git_repo, fail)
    before = state(git_repo)
    with pytest.raises(ConnectionError):
        service.create(request)
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(Investigation)) == 0
    assert not list(settings.artifact_root.rglob("*.json"))
    assert state(git_repo) == before


def test_queued_cancellation_removes_only_its_working_capture(database, settings, git_repo):
    service, request = setup_working(database, settings, git_repo)
    investigation = service.create(request)
    with database.session() as session:
        reference = session.get(Investigation, investigation.id).request["working_capture"]
    capture_path = PrivateJSONBlobs(settings.artifact_root).path(reference)
    assert capture_path.is_file()
    assert service.cancel(investigation.id).status == "cancelled"
    assert not capture_path.exists()


def test_worker_recovers_the_frozen_capture_after_process_loss_and_new_head(
    database, settings, git_repo
):
    service, request = setup_working(database, settings, git_repo)
    investigation = service.create(request)

    class ProcessLoss(BaseException):
        pass

    def interrupted(*args, **kwargs):
        raise ProcessLoss()

    with pytest.raises(ProcessLoss):
        execute_investigation(investigation.id, settings, database=database, analyzer=interrupted)
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 999\n")
    subprocess.run(["git", "-C", str(git_repo), "add", "pricing.py"], check=True)
    subprocess.run(
        ["git", "-C", str(git_repo), "commit", "-m", "Moved on after capture"],
        check=True,
        capture_output=True,
    )
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        original_target = row.request["resolved_target"]
        row.heartbeat_at = utcnow() - timedelta(seconds=settings.lease_seconds + 5)
    before_worker = state(git_repo)
    execute_investigation(investigation.id, settings, database=database)
    detail = service.detail(investigation.id)
    assert detail.status == "completed", detail.error
    assert detail.report.source_mode == "working-tree"
    assert detail.report.workspace_hash == investigation.workspace_hash
    assert detail.report.target_sha == original_target
    snippets = "\n".join(
        item.snippet for item in detail.report.evidence if item.source_kind == "workspace"
    )
    assert "return 11" in snippets
    assert "return 999" not in snippets
    assert state(git_repo) == before_worker


def test_working_capture_storage_must_stay_outside_the_repository(database, settings, git_repo):
    settings = settings.model_copy(update={"artifact_root": git_repo / "outputs"})
    service, request = setup_working(database, settings, git_repo)
    before = state(git_repo)
    with pytest.raises(ApplicationError) as error:
        service.create(request)
    assert error.value.code == "external_storage_required"
    assert not settings.artifact_root.exists()
    assert state(git_repo) == before


def test_tampered_capture_cannot_be_published(database, settings, git_repo):
    service, request = setup_working(database, settings, git_repo)
    investigation = service.create(request)
    with database.session() as session:
        reference = session.get(Investigation, investigation.id).request["working_capture"]
    path = PrivateJSONBlobs(settings.artifact_root).path(reference)
    original = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text('{"tampered":true}')
    assert hashlib.sha256(path.read_bytes()).hexdigest() != original
    execute_investigation(investigation.id, settings, database=database)
    result = service.detail(investigation.id)
    assert result.status == "failed"
    assert result.report is None
