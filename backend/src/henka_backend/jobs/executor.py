"""Resumable investigation execution, attempt fencing, and atomic artifacts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from henka_contracts import AnalysisLimits, AnalysisMode, AnalysisReport, AnalysisRequest
from sqlalchemy import select, update

from henka_backend.application.artifacts import atomic_write
from henka_backend.application.errors import ApplicationError, InvestigationCancelled
from henka_backend.application.repositories import registered_path
from henka_backend.application.service import TERMINAL
from henka_backend.application.sources import discard_capture, load_capture
from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.database import Database
from henka_backend.persistence.models import AuditEvent, Investigation, Repository, utcnow
from henka_backend.persistence.report_documents import load_report, save_report


def _aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class Attempt:
    def __init__(
        self,
        database: Database,
        investigation_id: str,
        attempt_id: str,
        generation: int,
        deadline: float,
    ) -> None:
        self.database, self.investigation_id = database, investigation_id
        self.attempt_id, self.generation, self.deadline = attempt_id, generation, deadline

    def update(self, **values: Any) -> None:
        with self.database.session() as session:
            values["updated_at"] = utcnow()
            result = session.execute(
                update(Investigation)
                .where(
                    Investigation.id == self.investigation_id,
                    Investigation.attempt_id == self.attempt_id,
                    Investigation.generation == self.generation,
                    Investigation.status == "running",
                )
                .values(**values)
                .returning(Investigation.id)
            )
            if result.scalar_one_or_none() is None:
                raise InvestigationCancelled("Investigation attempt is no longer active")

    def check(self) -> None:
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Investigation exceeded its wall-clock limit")
        self.update(heartbeat_at=utcnow())

    def audit(self, event: str, **details: Any) -> None:
        with self.database.session() as session:
            session.add(
                AuditEvent(
                    investigation_id=self.investigation_id,
                    event=event,
                    details={"attempt_id": self.attempt_id, **details},
                )
            )


def run_analysis_process(
    request: AnalysisRequest,
    check: Callable[[], None],
    *,
    capture_reference: dict[str, Any] | None = None,
    artifact_root: Path | None = None,
    parse_cache_root: Path | None = None,
) -> AnalysisReport:
    env = {
        name: value
        for name, value in os.environ.items()
        if name in {"PATH", "PYTHONPATH", "VIRTUAL_ENV", "LANG", "LC_ALL"}
    }
    env.update({"PYTHONUNBUFFERED": "1", "GIT_NO_LAZY_FETCH": "1"})
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
        process = subprocess.Popen(
            [sys.executable, "-m", "henka_backend.jobs.analysis_process"],
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=error,
            env=env,
            start_new_session=True,
        )
        assert process.stdin is not None
        document: dict[str, Any] = {"request": request.model_dump(mode="json")}
        if parse_cache_root:
            document["parse_cache_root"] = str(parse_cache_root.resolve())
        if capture_reference:
            if artifact_root is None:
                raise ValueError("Working capture execution requires its artifact store")
            document["working_capture"] = {
                "reference": capture_reference,
                "artifact_root": str(artifact_root.resolve()),
            }
        process.stdin.write(json.dumps(document).encode())
        process.stdin.close()
        try:
            while process.poll() is None:
                check()
                time.sleep(0.25)
            check()
            if process.returncode:
                error.seek(0)
                diagnostic = error.read(512).decode(errors="replace")
                raise ApplicationError(
                    "analysis_failed",
                    f"Repository analysis failed ({diagnostic or 'worker exited unexpectedly'})",
                    422,
                )
            if output.tell() > 100_000_000:
                raise ApplicationError(
                    "report_too_large", "Analysis report exceeded its byte limit", 422
                )
            output.seek(0)
            return AnalysisReport.model_validate_json(output.read(100_000_001))
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)


def write_artifacts(
    report: AnalysisReport, settings: Settings, investigation_id: str, attempt_id: str
) -> dict[str, Any]:
    from henka_analysis import render_markdown

    directory = settings.artifact_root.resolve() / investigation_id / attempt_id
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    content = {
        "report.json": report.model_dump_json(indent=2),
        "report.md": render_markdown(report),
    }
    manifest: dict[str, Any] = {
        "schema_version": report.schema_version,
        "investigation_id": investigation_id,
        "attempt_id": attempt_id,
        "base_sha": report.base_sha,
        "target_sha": report.target_sha,
        "effective_base_sha": report.effective_base_sha,
        "analyzer_version": report.analyzer_version,
        "files": {},
    }
    for name, body in content.items():
        encoded = body.encode()
        atomic_write(directory / name, encoded)
        manifest["files"][name] = {
            "path": str(directory / name),
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "bytes": len(encoded),
        }
    atomic_write(directory / "manifest.json", json.dumps(manifest, indent=2).encode())
    return manifest


def _ai_report(
    report: AnalysisReport,
    payload: dict[str, Any],
    repository: Repository,
    attempt: Attempt,
    settings: Settings,
    working_capture: dict[str, Any] | None = None,
) -> AnalysisReport:
    from henka_ai import enhance_report

    from henka_backend.persistence.ai_checkpoints import (
        PostgresBudgetStore,
        PostgresCheckpointSaver,
    )
    from henka_backend.persistence.review_stores import PostgresPayloadStore, PostgresReviewCache

    cancelled = threading.Event()
    stop = threading.Event()
    check_error: list[BaseException] = []

    def heartbeat() -> None:
        while not stop.wait(2):
            try:
                attempt.check()
            except BaseException as exc:
                check_error.append(exc)
                cancelled.set()
                break

    thread = threading.Thread(target=heartbeat, name="henka-heartbeat", daemon=True)
    thread.start()

    async def check_active() -> None:
        await asyncio.to_thread(attempt.check)

    try:
        result = asyncio.run(
            enhance_report(
                report,
                profile=payload.get("provider_profile_id"),
                mode="single" if payload["mode"] == "single-agent" else "multi",
                cancelled=cancelled.is_set,
                local_only=repository.data_policy == "local_only",
                checkpointer=PostgresCheckpointSaver(attempt),
                thread_id=attempt.investigation_id,
                resume=True,
                budget_store=PostgresBudgetStore(attempt),
                check_active=check_active,
                review_policy=payload.get("review_policy", "standard"),
                cache_store=PostgresReviewCache(
                    attempt,
                    repository=repository,
                    artifact_root=settings.artifact_root,
                    review_policy=payload.get("review_policy", "standard"),
                    source_mode=payload.get("source_mode", "committed"),
                ),
                payload_store=PostgresPayloadStore(
                    attempt,
                    repository=repository,
                    artifact_root=settings.artifact_root,
                    review_policy=payload.get("review_policy", "standard"),
                    source_mode=payload.get("source_mode", "committed"),
                ),
                working_capture=working_capture,
            )
        )
        if check_error:
            raise check_error[0]
        attempt.check()
        return result
    finally:
        stop.set()
        thread.join(timeout=3)


def ingest_github_context(
    payload: dict[str, Any], settings: Settings, attempt: Attempt
) -> dict[str, Any]:
    from henka_backend.integrations.github_app import (
        GitHubAppClient,
        GitHubAppSettings,
        discard_snapshot,
    )

    if not settings.github_fetch_enabled:
        raise ApplicationError(
            "github_fetch_disabled", "GitHub App fetching was disabled before this job started", 422
        )
    context = payload["github"]
    attempt.check()
    remaining = attempt.deadline - time.monotonic()
    if remaining <= 1:
        raise TimeoutError("Insufficient investigation budget for GitHub ingestion")
    configured = GitHubAppSettings.from_env(allowed_repositories=settings.github_repositories)
    app_settings = replace(configured, timeout_seconds=min(configured.timeout_seconds, remaining))

    async def ingest_with_heartbeat():
        task = asyncio.create_task(
            GitHubAppClient(app_settings).ingest_pull_request(
                context["repository"], context["number"], expected_head_sha=context["head_sha"]
            )
        )
        try:
            while not task.done():
                attempt.check()
                await asyncio.wait(
                    {task}, timeout=min(1, max(0.01, attempt.deadline - time.monotonic()))
                )
            return await task
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except (Exception, asyncio.CancelledError):
                    pass

    try:
        snapshot = asyncio.run(ingest_with_heartbeat())
    except (ValueError, RuntimeError) as exc:
        raise ApplicationError(
            "github_ingestion_failed",
            "Configured GitHub App could not ingest the pinned PR snapshot",
            422,
        ) from exc
    try:
        attempt.check()
        if snapshot.base_sha != context["base_sha"] or snapshot.head_sha != context["head_sha"]:
            raise ApplicationError(
                "github_revision_changed",
                "PR revisions changed since the signed event; submit its current event",
                409,
            )
        mirror = registered_path(str(snapshot.mirror_path), settings)
        next_payload = {
            **payload,
            "analysis_repo_path": str(mirror),
            "resolved_base": snapshot.effective_base_sha,
            "resolved_target": snapshot.head_sha,
            "analysis_comparison": "direct",
            "github": {
                **context,
                "effective_base_sha": snapshot.effective_base_sha,
                "ingest": False,
            },
        }
        attempt.update(request=next_payload)
    except BaseException:
        # A disconnected commit may have succeeded. Preserve the snapshot when
        # its path is durably referenced or the reference check is unavailable.
        try:
            with attempt.database.session() as session:
                row = session.get(Investigation, attempt.investigation_id)
                referenced = row is not None and row.request.get("analysis_repo_path") == str(
                    snapshot.mirror_path.resolve()
                )
            if not referenced:
                discard_snapshot(snapshot, app_settings)
        except Exception:
            pass
        raise
    attempt.audit(
        "github_snapshot_ingested",
        head_sha=snapshot.head_sha,
        effective_base_sha=snapshot.effective_base_sha,
    )
    return next_payload


def execute_investigation(
    investigation_id: str,
    settings: Settings,
    *,
    database: Database | None = None,
    analyzer: Callable[..., AnalysisReport] = run_analysis_process,
) -> None:
    own_database = database is None
    database = database or Database(settings.database_url)
    attempt: Attempt | None = None
    report: AnalysisReport | None = None
    payload: dict[str, Any] = {}
    try:
        with database.session() as session:
            row = session.scalar(
                select(Investigation).where(Investigation.id == investigation_id).with_for_update()
            )
            if row is None or row.status in TERMINAL:
                return
            if row.status == "cancelling":
                row.status, row.completed_at, row.updated_at = "cancelled", utcnow(), utcnow()
                return
            if (
                row.status == "running"
                and row.heartbeat_at
                and _aware(row.heartbeat_at) > utcnow() - timedelta(seconds=settings.lease_seconds)
            ):
                return
            if row.attempts >= settings.max_attempts:
                row.status, row.error, row.completed_at = (
                    "failed",
                    "Maximum recovery attempts exhausted",
                    utcnow(),
                )
                return
            repository = session.get(Repository, row.repository_id)
            if repository is None:
                raise ApplicationError(
                    "repository_not_found", "Registered repository no longer exists", 404
                )
            row.attempt_id, row.generation = str(uuid4()), row.generation + 1
            row.attempts += 1
            row.status, row.stage, row.error = "running", "resolving", None
            row.updated_at, row.heartbeat_at = utcnow(), utcnow()
            attempt = Attempt(
                database,
                row.id,
                row.attempt_id,
                row.generation,
                time.monotonic() + settings.investigation_timeout_seconds,
            )
            payload, checkpoint = dict(row.request), row.deterministic_report
        attempt.audit("attempt_started", generation=attempt.generation)
        if payload.get("github", {}).get("ingest") and not checkpoint:
            payload = ingest_github_context(payload, settings, attempt)
        working_capture = load_capture(payload, investigation_id, settings)
        if working_capture is not None:
            if working_capture.get("repository_path") != repository.path:
                raise ApplicationError(
                    "capture_repository_mismatch",
                    "Working capture belongs to a different repository",
                    422,
                )
            path = Path(repository.path)
        else:
            path = registered_path(payload.get("analysis_repo_path", repository.path), settings)
        request = AnalysisRequest(
            repo=str(path),
            base=payload["base"] if working_capture is not None else payload["resolved_base"],
            target="HEAD" if working_capture is not None else payload["resolved_target"],
            comparison=payload.get("analysis_comparison", payload["comparison"]),
            mode=AnalysisMode.DETERMINISTIC,
            source_mode=payload.get("source_mode", "committed"),
            untracked_paths=payload.get("untracked_paths", []),
            limits=AnalysisLimits(
                max_depth=payload["max_depth"],
                max_nodes=payload["max_nodes"],
                timeout_seconds=min(settings.investigation_timeout_seconds, 120),
            ),
        )
        if checkpoint:
            report = load_report(checkpoint, repository.id, settings)
            attempt.audit("deterministic_checkpoint_restored")
        else:
            attempt.update(stage="indexing")
            if working_capture is not None:
                report = analyzer(
                    request,
                    attempt.check,
                    capture_reference=payload["working_capture"],
                    artifact_root=settings.artifact_root,
                    parse_cache_root=settings.cache_root,
                )
            else:
                report = analyzer(
                    request,
                    attempt.check,
                    **(
                        {"parse_cache_root": settings.cache_root}
                        if analyzer is run_analysis_process
                        else {}
                    ),
                )
            report.id = investigation_id
            report.base_ref, report.target_ref = payload["base"], payload["target"]
            attempt.update(
                stage="tracing", deterministic_report=save_report(report, repository.id, settings)
            )
        partial = bool(report.scope.truncated or report.scope.parse_errors)
        if payload.get("github"):
            report.metadata["github"] = payload["github"]
            if payload["github"].get("effective_base_sha"):
                report.base_sha = payload["github"]["base_sha"]
                report.comparison = "merge-base"
        if payload["mode"] != "deterministic":
            attempt.update(stage="investigating")
            try:
                report = _ai_report(report, payload, repository, attempt, settings, working_capture)
                partial = partial or not report.metadata.get("ai", {}).get("complete", False)
            except InvestigationCancelled:
                raise
            except Exception as exc:
                partial = True
                report.mode = AnalysisMode(payload["mode"])
                report.limitations.append(
                    f"AI investigation did not complete ({type(exc).__name__}); deterministic results are preserved."
                )
                attempt.audit("ai_failed", error_type=type(exc).__name__)
        attempt.update(stage="verifying")
        from henka_analysis import verify_report

        # Source hashes and every cited path are checked against pinned Git blobs.
        report = AnalysisReport.model_validate(report.model_dump())
        errors = verify_report(report, repo=path, working_capture=working_capture)
        if errors:
            raise ApplicationError(
                "verification_failed", "Report failed source/evidence verification", 422
            )
        attempt.update(heartbeat_at=utcnow())
        attempt.update(stage="publishing")
        manifest = write_artifacts(report, settings, investigation_id, attempt.attempt_id)
        active_findings = [f for f in report.findings if f.status.value != "rejected"]
        bands = {"unknown": 0, "low": 1, "moderate": 2, "high": 3, "critical": 4}
        risk_band = max(
            (finding.risk_band for finding in active_findings),
            key=lambda band: bands[band],
            default="unknown",
        )
        attempt.update(
            status="partial" if partial else "completed",
            stage="completed",
            report=report.model_dump(mode="json"),
            artifact_manifest=manifest,
            finding_count=len(active_findings),
            risk_band=risk_band,
            completed_at=utcnow(),
        )
        attempt.audit("published", status="partial" if partial else "completed")
    except InvestigationCancelled:
        if attempt:
            clean_source = False
            with database.session() as session:
                session.execute(
                    update(Investigation)
                    .where(
                        Investigation.id == investigation_id,
                        Investigation.attempt_id == attempt.attempt_id,
                        Investigation.generation == attempt.generation,
                        Investigation.status == "cancelling",
                    )
                    .values(status="cancelled", completed_at=utcnow(), updated_at=utcnow())
                )
                current = session.get(Investigation, investigation_id)
                clean_source = bool(
                    current is not None
                    and current.status == "cancelled"
                    and current.attempt_id == attempt.attempt_id
                    and current.generation == attempt.generation
                )
            if clean_source:
                discard_capture(payload, investigation_id, settings)
    except Exception as exc:
        if attempt:
            try:
                message = (
                    exc.message
                    if isinstance(exc, ApplicationError)
                    else f"Investigation failed ({type(exc).__name__})"
                )
                attempt.update(status="failed", error=message, completed_at=utcnow())
                attempt.audit("failed", error_type=type(exc).__name__)
            except InvestigationCancelled:
                pass
        else:
            raise
    finally:
        if own_database:
            database.close()
