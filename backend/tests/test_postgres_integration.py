"""Opt-in real PostgreSQL/queue tests, each using a disposable database.

Run with HENKA_TEST_DATABASE_URL set to a development role with CREATEDB.
No existing application tables or databases are modified.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from henka_backend.api.schemas import InvestigationCreate, RepositoryCreate
from henka_backend.application.service import InvestigationService
from henka_backend.bootstrap.settings import Settings
from henka_backend.jobs.queue import enqueue_investigation, queue_app
from henka_backend.persistence.database import Database
from henka_backend.persistence.models import Investigation
from psycopg import sql
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url


@pytest.fixture
def postgres(tmp_path, monkeypatch):
    configured = os.environ.get("HENKA_TEST_DATABASE_URL")
    if not configured:
        pytest.skip("Set HENKA_TEST_DATABASE_URL to run PostgreSQL integration tests")
    url = make_url(configured)
    name = "henka_test_" + uuid4().hex
    admin = url.set(drivername="postgresql", database=url.database or "postgres").render_as_string(
        hide_password=False
    )
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    test_url = url.set(drivername="postgresql+psycopg", database=name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("HENKA_DATABASE_URL", test_url)
    monkeypatch.setenv("HENKA_REPOSITORY_ROOTS", json.dumps([str(tmp_path)]))
    monkeypatch.setenv("HENKA_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    settings = Settings.from_env()
    database = Database(test_url)
    queue = queue_app(settings.psycopg_dsn)
    command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
    with queue.open():
        queue.schema_manager.apply_schema()
    try:
        yield database, settings, queue
    finally:
        database.close()
        queue.close()
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def test_atomic_application_and_queue_transaction(postgres, git_repo):
    database, settings, _queue = postgres

    def enqueue_then_fail(session, investigation_id):
        enqueue_investigation(session, investigation_id, settings)
        raise RuntimeError("Simulated application failure after queue insert")

    service = InvestigationService(database, settings, enqueue_then_fail)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    with pytest.raises(RuntimeError):
        service.create(
            InvestigationCreate(repository_id=repository.id, base="main", target="change")
        )
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(Investigation)) == 0
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE task_name='henka.investigate'")
            )
            == 0
        )


def test_real_queue_worker_publishes_verified_report(postgres, git_repo):
    database, settings, queue = postgres
    service = InvestigationService(
        database, settings, lambda session, inv_id: enqueue_investigation(session, inv_id, settings)
    )
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base="main", target="change"),
        "integration-run",
    )
    queue.run_worker(
        wait=False,
        queues=["investigations"],
        concurrency=1,
        install_signal_handlers=False,
        listen_notify=False,
    )
    result = service.detail(investigation.id)
    assert result.status == "completed", result.error
    assert result.report is not None
    assert result.report.changed_symbols
    assert result.report.impact_paths
    assert result.report.base_ref == "main"
    assert result.report.target_ref == "change"
    assert result.report.evidence
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        for item in row.artifact_manifest["files"].values():
            assert Path(item["path"]).is_file()
        assert (
            session.scalar(
                text("SELECT status::text FROM procrastinate_jobs WHERE id=:id"), {"id": row.job_id}
            )
            == "succeeded"
        )


def test_cancelled_queued_job_does_not_run_analysis(postgres, git_repo):
    database, settings, queue = postgres
    service = InvestigationService(
        database, settings, lambda session, inv_id: enqueue_investigation(session, inv_id, settings)
    )
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base="main", target="change")
    )
    service.cancel(investigation.id)
    queue.run_worker(
        wait=False,
        queues=["investigations"],
        concurrency=1,
        install_signal_handlers=False,
        listen_notify=False,
    )
    result = service.detail(investigation.id)
    assert result.status == "cancelled"
    assert result.report is None
    assert not (settings.artifact_root / investigation.id).exists()


def _running_attempt(database, settings, git_repo):
    import time

    from henka_backend.jobs.executor import Attempt

    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base="main", target="change")
    )
    attempt_id = str(uuid4())
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        row.status, row.attempt_id, row.generation = "running", attempt_id, 1
    return Attempt(database, investigation.id, attempt_id, 1, time.monotonic() + 60)


def test_langgraph_pending_parallel_writes_survive_attempt_takeover(postgres, git_repo):
    """A failed peer replays; the completed peer is restored from pending writes."""
    from typing import TypedDict

    from henka_backend.jobs.executor import Attempt
    from henka_backend.persistence.ai_checkpoints import (
        PostgresBudgetStore,
        PostgresCheckpointSaver,
    )
    from langgraph.graph import END, START, StateGraph

    database, settings, _queue = postgres
    attempt = _running_attempt(database, settings, git_repo)
    store = PostgresBudgetStore(attempt)
    store._bind("a" * 64)
    calls = {"finished": 0, "interrupted": 0}
    fail = True

    class State(TypedDict, total=False):
        finished: str
        interrupted: str
        result: str

    def finished(_state):
        calls["finished"] += 1
        return {"finished": "retained"}

    def interrupted(_state):
        calls["interrupted"] += 1
        if fail:
            raise RuntimeError("Simulated interrupted specialist")
        return {"interrupted": "recovered"}

    graph = StateGraph(State)
    graph.add_node("finished", finished)
    graph.add_node("interrupted", interrupted)
    graph.add_node("join", lambda state: {"result": state["finished"] + state["interrupted"]})
    graph.add_edge(START, "finished")
    graph.add_edge(START, "interrupted")
    graph.add_edge(["finished", "interrupted"], "join")
    graph.add_edge("join", END)
    config = {"configurable": {"thread_id": attempt.investigation_id}}
    with pytest.raises(RuntimeError, match="interrupted specialist"):
        graph.compile(checkpointer=PostgresCheckpointSaver(attempt)).invoke({}, config)
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        row.attempt_id, row.generation = str(uuid4()), 2
        recovered = Attempt(database, row.id, row.attempt_id, 2, attempt.deadline)
    fail = False
    result = graph.compile(checkpointer=PostgresCheckpointSaver(recovered)).invoke(None, config)
    assert result["result"] == "retainedrecovered"
    assert calls == {"finished": 1, "interrupted": 2}
    assert len(list(PostgresCheckpointSaver(recovered).list(config))) >= 3


def test_ai_budget_and_checkpoints_reject_stale_attempt_and_cancel(postgres, git_repo):
    from henka_backend.application.errors import InvestigationCancelled
    from henka_backend.jobs.executor import Attempt
    from henka_backend.persistence.ai_checkpoints import (
        JSONSerializer,
        PostgresBudgetStore,
        PostgresCheckpointSaver,
    )
    from langgraph.checkpoint.base import empty_checkpoint

    database, settings, _queue = postgres
    attempt = _running_attempt(database, settings, git_repo)
    store = PostgresBudgetStore(attempt)
    store._bind("b" * 64)
    ledger = {
        "deadline_at": 123456,
        "model_calls": 1,
        "reservations": {"ambiguous": {"input_tokens": 500}},
    }
    store._save(ledger)
    saver = PostgresCheckpointSaver(attempt)
    config = {"configurable": {"thread_id": attempt.investigation_id}}
    saved = saver.put(config, empty_checkpoint(), {"source": "input", "step": -1}, {})
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        row.attempt_id, row.generation = str(uuid4()), 2
        recovered = Attempt(database, row.id, row.attempt_id, 2, attempt.deadline)
    for mutation in (
        lambda: store._save({"model_calls": 0}),
        lambda: store._load(),
        lambda: saver.put(config, empty_checkpoint(), {}, {}),
        lambda: saver.put_writes(saved, [("data", {"stale": True})], "stale"),
        lambda: saver.get_tuple(config),
    ):
        with pytest.raises(InvestigationCancelled):
            mutation()
    next_store = PostgresBudgetStore(recovered)
    next_store._bind("b" * 64)
    assert next_store._load() == ledger
    with pytest.raises(ValueError, match="configuration changed"):
        next_store._bind("c" * 64)
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        row.status = "cancelling"
    with pytest.raises(InvestigationCancelled):
        next_store._save({})
    with pytest.raises(TypeError):
        JSONSerializer().dumps_typed(object())
    with pytest.raises(ValueError, match="Only JSON"):
        JSONSerializer().loads_typed(("pickle", b"arbitrary"))


def test_upgrade_existing_database_preserves_investigations(postgres, git_repo):
    from henka_backend.persistence.models import AIRun
    from sqlalchemy import inspect

    database, settings, _queue = postgres
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.downgrade(config, "0001")
    service = InvestigationService(database, settings, lambda _session, _id: 1)
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    investigation = service.create(
        InvestigationCreate(repository_id=repository.id, base="main", target="change")
    )
    command.upgrade(config, "head")
    assert service.detail(investigation.id).status == "queued"
    assert {"ai_runs", "ai_checkpoints", "ai_checkpoint_writes"} <= set(
        inspect(database.engine).get_table_names()
    )
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(AIRun)) == 0


def test_api_queue_worker_runs_langgraph_with_persisted_budget(postgres, git_repo, monkeypatch):
    import henka_ai
    import httpx
    from fastapi.testclient import TestClient
    from henka_backend.api.app import create_app
    from henka_backend.persistence.models import AICheckpoint, AICheckpointWrite, AIRun
    from pydantic import SecretStr

    database, settings, queue = postgres
    settings = settings.model_copy(update={"api_token": SecretStr("integration-token")})
    monkeypatch.setenv("HENKA_API_TOKEN", "integration-token")
    monkeypatch.delenv("HENKA_AI_PROFILES_FILE", raising=False)
    monkeypatch.delenv("HENKA_AI_EMBEDDING_PROFILE", raising=False)
    monkeypatch.setenv("HENKA_AI_DEFAULT_PROFILE", "integration-local")
    monkeypatch.setenv(
        "HENKA_AI_PROFILES",
        json.dumps(
            [
                {
                    "id": "integration-local",
                    "provider": "local",
                    "model": "test-local",
                    "base_url": "http://localhost:11434/v1",
                    "max_output_tokens": 800,
                }
            ]
        ),
    )
    roles = []

    def handler(request):
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        context = json.loads(body["messages"][1]["content"])
        if "Independently challenge" in system:
            roles.append("critic")
            data = {
                "decisions": [
                    {
                        "finding_id": finding["id"],
                        "decision": "accepted",
                        "reason": "The excerpt supports this conditional return-contract risk.",
                        "checked_evidence_ids": finding["evidence_ids"],
                    }
                    for finding in context["findings"]
                ]
            }
        else:
            roles.append("analyst")
            definition = next(
                change.get("after") or change.get("before")
                for change in context["repository_context"]["changes"]
                if (change.get("after") or change.get("before", {})).get("evidence")
            )
            evidence = definition["evidence"]
            data = {
                "summary": "A return implementation changed.",
                "findings": [
                    {
                        "title": "Conditional return-contract risk",
                        "category": "contract",
                        "description": "The changed return may affect consumers that depend on its previous behavior.",
                        "evidence_ids": [evidence["id"]],
                        "affected_symbol_ids": [definition["symbol"]],
                        "conditions": ["A consumer expects the previous return behavior."],
                        "recommended_action": "Validate the return contract with its consumer.",
                    }
                ],
                "recommendations": [],
                "unresolved_questions": [],
            }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "result",
                                    "function": {
                                        "name": "submit_result",
                                        "arguments": json.dumps(data),
                                    },
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    real_enhance = henka_ai.enhance_report

    async def mock_transport(*args, **kwargs):
        return await real_enhance(*args, **kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(henka_ai, "enhance_report", mock_transport)
    app = create_app(
        settings, database, lambda session, inv_id: enqueue_investigation(session, inv_id, settings)
    )
    auth = {"Authorization": "Bearer integration-token"}
    with TestClient(app) as api:
        registration = api.post("/api/v1/repositories", headers=auth, json={"path": str(git_repo)})
        assert registration.status_code == 201, registration.text
        creation = api.post(
            "/api/v1/investigations",
            headers=auth,
            json={
                "repository_id": registration.json()["id"],
                "base": "main",
                "target": "change",
                "mode": "multi-agent",
                "provider_profile_id": "integration-local",
            },
        )
        assert creation.status_code == 202, creation.text
        investigation_id = creation.json()["id"]
        queue.run_worker(
            wait=False,
            queues=["investigations"],
            concurrency=1,
            install_signal_handlers=False,
            listen_notify=False,
        )
        detail = api.get(f"/api/v1/investigations/{investigation_id}", headers=auth)
        assert detail.status_code == 200
        assert detail.json()["status"] == "completed", detail.text
        response = api.get(f"/api/v1/investigations/{investigation_id}/report", headers=auth)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["metadata"]["ai"]["orchestrator"] == "langgraph"
        assert report["metadata"]["ai"]["complete"]
        assert report["findings"]
        agent_roles = {record["role"] for record in report["metadata"]["ai"]["agents"]}
        assert {"change_analyst", "critic"} <= agent_roles
        assert "critic" in roles and "analyst" in roles
        assert report["metadata"]["ai"]["coverage"]["groups_reviewed"] >= 1
        assert 2 <= report["metadata"]["ai"]["budget"]["model_calls"] <= 12

    with database.session() as session:
        run = session.get(AIRun, investigation_id)
        assert run is not None and run.budget is not None
        assert run.budget["model_calls"] == report["metadata"]["ai"]["budget"]["model_calls"]
        assert session.scalar(select(func.count()).select_from(AICheckpoint)) > 3
        assert session.scalar(select(func.count()).select_from(AICheckpointWrite)) > 3


def test_real_ai_graph_recovers_analyst_before_interrupted_critic_and_rebinds_cache(
    postgres, git_repo, monkeypatch
):
    import asyncio

    import httpx
    from henka_ai import enhance_report
    from henka_ai.config import ProviderProfile
    from henka_analysis import analyze, verify_report
    from henka_backend.application.errors import InvestigationCancelled
    from henka_backend.jobs.executor import Attempt
    from henka_backend.persistence.ai_checkpoints import (
        PostgresBudgetStore,
        PostgresCheckpointSaver,
    )
    from henka_backend.persistence.models import Repository
    from henka_backend.persistence.review_stores import PostgresPayloadStore, PostgresReviewCache
    from henka_contracts import AnalysisReport, AnalysisRequest

    database, settings, _queue = postgres
    monkeypatch.delenv("HENKA_AI_EMBEDDING_PROFILE", raising=False)
    attempt = _running_attempt(database, settings, git_repo)
    report = analyze(AnalysisRequest(repo=str(git_repo), base="main", target="change"))
    report.id = attempt.investigation_id
    with database.session() as session:
        repository = session.get(
            Repository, session.get(Investigation, attempt.investigation_id).repository_id
        )
    profile = ProviderProfile(
        id="recovery-local",
        provider="local",
        model="recovery-model",
        model_revision="fixture-v1",
        max_output_tokens=800,
        input_price_per_million=1,
        output_price_per_million=2,
        pricing_version="fixture-v1",
    )
    calls = {"analyst": 0, "critic": 0}
    fail = True

    async def handler(request):
        body = json.loads(request.content)
        context = json.loads(body["messages"][1]["content"])
        critic = "Independently challenge" in body["messages"][0]["content"]
        calls["critic" if critic else "analyst"] += 1
        if critic and fail:
            raise RuntimeError("Simulated process interruption after ambiguous critic request")
        if critic:
            data = {
                "decisions": [
                    {
                        "finding_id": finding["id"],
                        "decision": "accepted",
                        "reason": "The cited return change supports this conditional contract risk.",
                        "checked_evidence_ids": finding["evidence_ids"],
                    }
                    for finding in context["findings"]
                ]
            }
        else:
            definition = next(
                change.get("after") or change.get("before")
                for change in context["repository_context"]["changes"]
                if (change.get("after") or change.get("before", {})).get("evidence")
            )
            data = {
                "summary": "The return changed.",
                "findings": [
                    {
                        "title": "Conditional return-contract risk",
                        "category": "contract",
                        "description": "The changed return may affect callers that rely on its previous behavior.",
                        "conditions": ["A caller expects the earlier return behavior."],
                        "recommended_action": "Validate the return contract with the caller.",
                        "evidence_ids": [definition["evidence"]["id"]],
                        "affected_symbol_ids": [definition["symbol"]],
                    }
                ],
            }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "result",
                                    "function": {
                                        "name": "submit_result",
                                        "arguments": json.dumps(data),
                                    },
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    def cache(active):
        return PostgresReviewCache(
            active,
            repository=repository,
            artifact_root=settings.artifact_root,
            review_policy="standard",
            source_mode="committed",
        )

    def payloads(active):
        return PostgresPayloadStore(
            active,
            repository=repository,
            artifact_root=settings.artifact_root,
            review_policy="standard",
            source_mode="committed",
        )

    async def run(active, source_report):
        return await enhance_report(
            source_report,
            profile=profile,
            mode="multi",
            transport=httpx.MockTransport(handler),
            checkpointer=PostgresCheckpointSaver(active),
            thread_id=active.investigation_id,
            resume=True,
            budget_store=PostgresBudgetStore(active),
            review_policy="standard",
            cache_store=cache(active),
            payload_store=payloads(active),
        )

    with pytest.raises(RuntimeError, match="process interruption"):
        asyncio.run(run(attempt, report))
    prior = PostgresBudgetStore(attempt)._load()
    outstanding = [
        entry for entry in prior["reservations"].values() if entry["status"] == "reserved"
    ]
    assert len(outstanding) == 1 and outstanding[0]["usage"]["role"] == "critic"
    snapshot = PostgresCheckpointSaver(attempt).get_tuple(
        {"configurable": {"thread_id": attempt.investigation_id}}
    )
    values = snapshot.checkpoint["channel_values"]
    assert values["report"] == {} and values["report_ref"]
    assert values["packets"] and all("ref" in packet for packet in values["packets"].values())
    assert "return total * 0.05" not in json.dumps(snapshot.checkpoint)
    assert calls == {"analyst": 1, "critic": 1}
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        row.attempt_id, row.generation = str(uuid4()), 2
        recovered = Attempt(database, row.id, row.attempt_id, 2, attempt.deadline)
    fail = False
    result = asyncio.run(run(recovered, report))
    final = PostgresBudgetStore(recovered)._load()
    assert calls == {"analyst": 1, "critic": 2}
    assert result.metadata["ai"]["complete"]
    assert final["started_at"] == prior["started_at"] and final["expires_at"] == prior["expires_at"]
    assert final["model_calls"] == 3
    assert final["input_tokens"] == 200 + outstanding[0]["input_bound"]
    assert final["output_tokens"] == 100 + outstanding[0]["output_bound"]
    assert final["cost_usd"] == pytest.approx(
        (final["input_tokens"] + 2 * final["output_tokens"]) / 1_000_000
    )
    assert (
        final["unknown_usage"] and sum(item.status == "unknown_usage" for item in result.usage) == 1
    )
    with pytest.raises(InvestigationCancelled):
        cache(attempt)._put("stale-attempt", {"cannot": "publish"})

    # A fresh investigation reuses the validated analyst output, never the old
    # evidence IDs or old critic decision. Its critic runs against current IDs.
    fresh = _running_attempt(database, settings, git_repo)
    old_ids = {item.id: "fresh-" + item.id for item in report.evidence}

    def rebind(value):
        if isinstance(value, dict):
            return {key: rebind(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rebind(item) for item in value]
        return old_ids.get(value, value) if isinstance(value, str) else value

    refreshed = AnalysisReport.model_validate(rebind(report.model_dump(mode="json")))
    refreshed.id = fresh.investigation_id
    second = asyncio.run(run(fresh, refreshed))
    assert second.metadata["ai"]["review_cache"]["hits"] == 1
    assert calls == {"analyst": 1, "critic": 3}
    assert second.metadata["ai"]["budget"]["model_calls"] == 1
    assert second.metadata["ai"]["complete"]
    current_evidence = {item.id for item in refreshed.evidence}
    assert all(set(finding.evidence_ids) <= current_evidence for finding in second.findings)
    assert any(finding.source == "ai" and finding.evidence_ids for finding in second.findings)
    assert verify_report(second, repo=git_repo) == []


def test_working_capture_idempotency_race_keeps_the_first_input(postgres, git_repo, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from henka_backend.application.sources import capture_source
    from henka_backend.persistence.json_blobs import PrivateJSONBlobs

    database, settings, _queue = postgres
    service = InvestigationService(
        database, settings, lambda session, inv_id: enqueue_investigation(session, inv_id, settings)
    )
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 11\n")
    request = InvestigationCreate(
        repository_id=repository.id, base="HEAD", target="HEAD", source_mode="working-tree"
    )
    captured, release = threading.Event(), threading.Event()
    capture_calls = []

    def observed(*args, **kwargs):
        result = capture_source(*args, **kwargs)
        capture_calls.append(result["capture_hash"])
        captured.set()
        assert release.wait(10), "Test did not release the source admission transaction"
        return result

    monkeypatch.setattr("henka_backend.application.service.capture_source", observed)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(service.create, request, "working-race")
        assert captured.wait(10)
        (git_repo / "pricing.py").write_text("def discount(total):\n    return 999\n")
        second = workers.submit(service.create, request, "working-race")
        release.set()
        first_result, second_result = first.result(timeout=15), second.result(timeout=15)
    assert first_result.id == second_result.id
    assert len(capture_calls) == 1
    with database.session() as session:
        row = session.get(Investigation, first_result.id)
        capture = PrivateJSONBlobs(settings.artifact_root).read(row.request["working_capture"])
        assert row.request["capture_hash"] == capture_calls[0]
        assert capture["manifest_hash"] == capture_calls[0]
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE task_name='henka.investigate'")
            )
            == 1
        )


def test_real_working_queue_reviews_frozen_content_after_the_worktree_moves(postgres, git_repo):
    import subprocess

    database, settings, queue = postgres
    service = InvestigationService(
        database, settings, lambda session, inv_id: enqueue_investigation(session, inv_id, settings)
    )
    repository = service.add_repository(RepositoryCreate(path=str(git_repo)))
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 11\n")
    original_head = subprocess.check_output(
        ["git", "-C", str(git_repo), "rev-parse", "HEAD"], text=True
    ).strip()
    investigation = service.create(
        InvestigationCreate(
            repository_id=repository.id, base="HEAD", target="HEAD", source_mode="working-tree"
        )
    )
    (git_repo / "pricing.py").write_text("def discount(total):\n    return 999\n")
    queue.run_worker(
        wait=False,
        queues=["investigations"],
        concurrency=1,
        install_signal_handlers=False,
        listen_notify=False,
    )
    result = service.detail(investigation.id)
    assert result.status == "completed", result.error
    assert result.report.source_mode == "working-tree"
    assert result.report.target_sha == original_head
    assert result.report.workspace_hash == investigation.workspace_hash
    source = "\n".join(
        item.snippet for item in result.report.evidence if item.source_kind == "workspace"
    )
    assert "return 11" in source and "return 999" not in source
    with database.session() as session:
        row = session.get(Investigation, investigation.id)
        assert row.deterministic_report["kind"] == "deterministic-report"
        assert "evidence" not in row.deterministic_report


def test_review_payload_and_cache_survive_recovery_and_fence_stale_attempt(postgres, git_repo):
    from henka_backend.application.errors import InvestigationCancelled
    from henka_backend.jobs.executor import Attempt
    from henka_backend.persistence.models import AIPayload, AIReviewCache, Repository
    from henka_backend.persistence.review_stores import PostgresPayloadStore, PostgresReviewCache

    database, settings, _queue = postgres
    attempt = _running_attempt(database, settings, git_repo)
    with database.session() as session:
        row = session.get(Investigation, attempt.investigation_id)
        repository = session.get(Repository, row.repository_id)

    def payload(active):
        return PostgresPayloadStore(
            active,
            repository=repository,
            artifact_root=settings.artifact_root,
            review_policy="standard",
            source_mode="working-tree",
        )

    def cache(active, policy="standard"):
        return PostgresReviewCache(
            active,
            repository=repository,
            artifact_root=settings.artifact_root,
            review_policy=policy,
            source_mode="working-tree",
        )

    value = {"source": "private source data " * 1000}
    payload(attempt)._put("immutable-payload", value)
    cache(attempt)._put("model:prompt:evidence", {"version": 1, "output": {"summary": "validated"}})
    with database.session() as session:
        document = session.scalar(select(AIPayload)).document
        assert "private source data" not in json.dumps(document)
        assert session.scalar(select(AIReviewCache)).document["sha256"]
        row = session.get(Investigation, attempt.investigation_id)
        row.attempt_id, row.generation = str(uuid4()), 2
        recovered = Attempt(database, row.id, row.attempt_id, 2, attempt.deadline)
    assert payload(recovered)._get("immutable-payload") == value
    assert cache(recovered)._get("model:prompt:evidence")["version"] == 1
    assert cache(recovered, "deep")._get("model:prompt:evidence") is None
    with pytest.raises(InvestigationCancelled):
        cache(attempt)._put("stale", {"cannot": "write"})
    with pytest.raises(InvestigationCancelled):
        payload(attempt)._get("immutable-payload")
