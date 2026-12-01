from __future__ import annotations

import time
from uuid import uuid4

import pytest
from henka_backend.api.schemas import InvestigationCreate, RepositoryCreate
from henka_backend.application.errors import InvestigationCancelled
from henka_backend.application.service import InvestigationService
from henka_backend.jobs.executor import Attempt
from henka_backend.persistence.json_blobs import PrivateJSONBlobs
from henka_backend.persistence.models import Investigation, Repository
from henka_backend.persistence.review_stores import PostgresPayloadStore, PostgresReviewCache


def active(database, settings, git_repo):
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repo = service.add_repository(RepositoryCreate(path=str(git_repo)))
    run = service.create(InvestigationCreate(repository_id=repo.id, base="main", target="change"))
    with database.session() as session:
        row = session.get(Investigation, run.id)
        row.status, row.attempt_id, row.generation = "running", str(uuid4()), 1
        attempt = Attempt(database, row.id, row.attempt_id, row.generation, time.monotonic() + 60)
        repository = session.get(Repository, repo.id)
    return attempt, repository


def test_private_json_documents_are_immutable_owned_and_integrity_checked(tmp_path):
    documents = PrivateJSONBlobs(tmp_path)
    reference = documents.put("captures", "owner", {"source": "private", "revision": 1})
    assert documents.read(reference)["source"] == "private"
    path = documents.path(reference)
    assert path.stat().st_mode & 0o077 == 0
    assert path.parent.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        documents.path({**reference, "owner": "../../etc"})
    with pytest.raises(ValueError):
        documents.discard(reference, namespace="captures", owner="someone-else")
    path.write_text('{"changed":true}')
    with pytest.raises(ValueError, match="integrity"):
        documents.read(reference)


def test_payload_references_survive_reopen_and_cannot_change_content(database, settings, git_repo):
    attempt, repository = active(database, settings, git_repo)

    def create():
        return PostgresPayloadStore(
            attempt,
            repository=repository,
            artifact_root=settings.artifact_root,
            review_policy="standard",
            source_mode="working-tree",
        )

    create()._put("report-fingerprint", {"report": {"evidence": ["source"]}})
    assert create()._get("report-fingerprint") == {"report": {"evidence": ["source"]}}
    with pytest.raises(ValueError, match="different content"):
        create()._put("report-fingerprint", {"report": "changed"})
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        row.generation += 1
    with pytest.raises(InvestigationCancelled):
        create()._get("report-fingerprint")


def test_review_cache_is_policy_source_and_repository_scoped(database, settings, git_repo):
    attempt, repository = active(database, settings, git_repo)

    def store(policy="standard", source="working-tree", repo=repository):
        return PostgresReviewCache(
            attempt,
            repository=repo,
            artifact_root=settings.artifact_root,
            review_policy=policy,
            source_mode=source,
        )

    store()._put("profile:prompt:evidence", {"version": 1, "output": "validated"})
    store()._put("profile:prompt:evidence", {"version": 1, "output": "different-run"})
    assert store()._get("profile:prompt:evidence")["output"] == "different-run"
    assert store("deep")._get("profile:prompt:evidence") is None
    assert store(source="committed")._get("profile:prompt:evidence") is None
    assert store()._get("different-model:prompt:evidence") is None
    with database.session() as session:
        other = Repository(name="Other", path=str(git_repo.parent / "other"))
        session.add(other)
        session.flush()
    with pytest.raises(ValueError, match="does not match"):
        store(repo=other)._get("profile:prompt:evidence")


def test_local_review_documents_reopen_without_database_and_do_not_cross_policy(tmp_path):
    from henka_backend.persistence.local_review_stores import LocalReviewDocuments

    root, repo = tmp_path / "cache", str(tmp_path / "repository")

    def store(policy="standard", payload=False):
        return LocalReviewDocuments(
            root, repository=repo, review_policy=policy, source_mode="working-tree", payload=payload
        )

    store()._put("model:revision:packet", {"validated": "draft"})
    assert store()._get("model:revision:packet") == {"validated": "draft"}
    assert store("deep")._get("model:revision:packet") is None
    store(payload=True)._put("source-fingerprint", {"source": "once"})
    assert store(payload=True)._get("source-fingerprint") == {"source": "once"}
    with pytest.raises(ValueError, match="different content"):
        store(payload=True)._put("source-fingerprint", {"source": "changed"})
