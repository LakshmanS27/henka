from __future__ import annotations

import base64
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

from henka_contracts import ANALYZER_VERSION, AnalysisReport
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from henka_backend.api.schemas import (
    InvestigationCreate,
    InvestigationPreview,
    InvestigationView,
    Page,
    RepositoryCreate,
    RepositoryView,
)
from henka_backend.application.errors import ApplicationError
from henka_backend.application.providers import validate_profile
from henka_backend.application.repositories import registered_path, resolve_revision
from henka_backend.application.sources import capture_source, discard_capture, input_hash
from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.database import Database
from henka_backend.persistence.models import AuditEvent, Investigation, Repository, utcnow
from henka_backend.persistence.report_documents import load_report

TERMINAL = {"completed", "partial", "failed", "cancelled"}
logger = logging.getLogger(__name__)


def _cursor(row: Any) -> str:
    return base64.urlsafe_b64encode(
        json.dumps([row.created_at.isoformat(), row.id]).encode()
    ).decode()


def _page_query(query: Any, table: Any, cursor: str | None) -> Any:
    if cursor:
        try:
            timestamp, row_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            when = datetime.fromisoformat(timestamp)
            if not isinstance(row_id, str) or len(row_id) > 36:
                raise ValueError("invalid cursor ID")
        except (ValueError, TypeError, KeyError) as exc:
            raise ApplicationError("invalid_cursor", "Pagination cursor is invalid", 422) from exc
        query = query.where(
            or_(table.created_at < when, and_(table.created_at == when, table.id < row_id))
        )
    return query.order_by(table.created_at.desc(), table.id.desc())


def investigation_view(
    row: Investigation, repository: Repository, *, detail: bool = False
) -> InvestigationView:
    request = row.request
    return InvestigationView(
        id=row.id,
        repository_id=row.repository_id,
        repository_name=repository.name,
        base=request["base"],
        target=request["target"],
        comparison=request["comparison"],
        mode=request["mode"],
        provider_profile_id=request.get("provider_profile_id"),
        source_mode=request.get("source_mode", "committed"),
        review_policy=request.get("review_policy", "standard"),
        workspace_hash=request.get("workspace_hash"),
        capture_hash=request.get("capture_hash"),
        input_hash=request.get("payload_hash"),
        status=row.status,
        stage=row.stage,
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
        error=row.error,
        summary=row.report.get("summary") if row.report else None,
        finding_count=row.finding_count,
        risk_band=row.risk_band,
        report=AnalysisReport.model_validate(row.report) if detail and row.report else None,
    )


class InvestigationService:
    def __init__(
        self, database: Database, settings: Settings, enqueue: Callable[[Session, str], int]
    ) -> None:
        self.database, self.settings, self.enqueue = database, settings, enqueue

    def add_repository(self, request: RepositoryCreate) -> RepositoryView:
        path = registered_path(request.path, self.settings)
        with self.database.session() as session:
            existing = session.scalar(select(Repository).where(Repository.path == str(path)))
            if existing:
                if existing.data_policy != request.data_policy:
                    raise ApplicationError(
                        "repository_exists",
                        "Repository is already registered with a different data policy",
                        409,
                    )
                return RepositoryView.model_validate(existing)
            row = Repository(
                name=request.name or path.name, path=str(path), data_policy=request.data_policy
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError as exc:
                raise ApplicationError(
                    "repository_exists", "Repository is already registered", 409
                ) from exc
            return RepositoryView.model_validate(row)

    def repositories(self, cursor: str | None, limit: int) -> Page[RepositoryView]:
        with self.database.session() as session:
            rows = list(
                session.scalars(
                    _page_query(select(Repository), Repository, cursor).limit(limit + 1)
                )
            )
            return Page(
                items=[RepositoryView.model_validate(row) for row in rows[:limit]],
                next_cursor=_cursor(rows[limit - 1]) if len(rows) > limit else None,
            )

    def preview(self, request: InvestigationCreate) -> InvestigationPreview:
        from henka_backend.application.preview import build_preview, preview_source

        with self.database.session() as session:
            repository = session.get(Repository, request.repository_id)
            if repository is None:
                raise ApplicationError("repository_not_found", "Repository was not found", 404)
            path = registered_path(repository.path, self.settings)
        source = preview_source(request, path)
        cached = None
        with self.database.session() as session:
            query = select(Investigation.deterministic_report).where(
                Investigation.repository_id == repository.id,
                Investigation.deterministic_report.is_not(None),
                Investigation.status.in_(["completed", "partial"]),
                Investigation.request["resolved_base"].as_string() == source["base_sha"],
                Investigation.request["resolved_target"].as_string() == source["target_sha"],
                Investigation.request["comparison"].as_string() == request.comparison,
                Investigation.request["max_depth"].as_integer() == request.max_depth,
                Investigation.request["max_nodes"].as_integer() == request.max_nodes,
            )
            if request.source_mode == "working-tree":
                query = query.where(
                    Investigation.request["capture_hash"].as_string() == source["capture_hash"]
                )
            else:
                query = query.where(
                    or_(
                        Investigation.request["source_mode"].as_string() == "committed",
                        Investigation.request["source_mode"].as_string().is_(None),
                    )
                )
            value = session.scalar(query.order_by(Investigation.updated_at.desc()).limit(1))
            if value:
                try:
                    candidate = load_report(value, repository.id, self.settings)
                    if candidate.analyzer_version == ANALYZER_VERSION:
                        cached = candidate
                except ValueError:
                    pass
        return build_preview(request, self.settings, source, cached)

    def create(
        self,
        request: InvestigationCreate,
        idempotency_key: str | None = None,
        *,
        github_context: dict[str, Any] | None = None,
        defer_git_resolution: bool = False,
    ) -> InvestigationView:
        payload = request.model_dump(mode="json")
        payload["untracked_paths"] = sorted(set(payload["untracked_paths"]))
        if github_context is not None:
            payload["github"] = github_context
        request_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if idempotency_key and (len(idempotency_key) > 160 or not idempotency_key.strip()):
            raise ApplicationError(
                "invalid_idempotency_key", "Idempotency key must contain 1–160 characters", 422
            )
        if request.source_mode == "committed" and request.untracked_paths:
            raise ApplicationError(
                "invalid_source_selection",
                "Untracked files can only be selected for working changes",
                422,
            )
        if github_context and request.source_mode != "committed":
            raise ApplicationError(
                "invalid_source_selection", "GitHub investigations require committed snapshots", 422
            )
        investigation_id = str(uuid4())
        created = False
        try:
            with self.database.session() as session:
                # Serialize admission/capture within this repository. Repeat the
                # idempotency lookup after acquiring the lock, before any reads
                # of the worktree, so retries retain the first captured input.
                repository = session.scalar(
                    select(Repository)
                    .where(Repository.id == request.repository_id)
                    .with_for_update()
                )
                if repository is None:
                    raise ApplicationError("repository_not_found", "Repository was not found", 404)
                if idempotency_key:
                    existing = session.scalar(
                        select(Investigation).where(
                            Investigation.idempotency_key == idempotency_key
                        )
                    )
                    if existing:
                        if existing.request_hash != request_hash:
                            raise ApplicationError(
                                "idempotency_conflict",
                                "Idempotency key was used for a different request",
                                409,
                            )
                        existing_repository = session.get(Repository, existing.repository_id)
                        assert existing_repository is not None
                        return investigation_view(existing, existing_repository)
                path = registered_path(repository.path, self.settings)
                if request.mode != "deterministic":
                    payload["provider_profile_id"] = validate_profile(
                        request.provider_profile_id, repository.data_policy, self.settings
                    )
                pending = (
                    session.scalar(
                        select(func.count())
                        .select_from(Investigation)
                        .where(Investigation.status.in_(["queued", "running", "cancelling"]))
                    )
                    or 0
                )
                if pending >= self.settings.max_pending_investigations:
                    raise ApplicationError(
                        "queue_full",
                        "Investigation queue is full; try again after an investigation completes",
                        429,
                    )
                if request.source_mode == "working-tree":
                    payload.update(capture_source(request, path, investigation_id, self.settings))
                elif defer_git_resolution:
                    if (
                        not github_context
                        or not github_context.get("ingest")
                        or not self.settings.github_fetch_enabled
                    ):
                        raise ApplicationError(
                            "invalid_ingestion_context",
                            "Deferred resolution requires configured GitHub ingestion",
                            422,
                        )
                    payload["resolved_base"], payload["resolved_target"] = (
                        request.base,
                        request.target,
                    )
                else:
                    payload["resolved_base"] = resolve_revision(path, request.base)
                    payload["resolved_target"] = resolve_revision(path, request.target)
                payload["payload_hash"] = input_hash(payload)
                row = Investigation(
                    id=investigation_id,
                    repository_id=repository.id,
                    request=payload,
                    request_hash=request_hash,
                    idempotency_key=idempotency_key,
                )
                session.add(row)
                try:
                    session.flush()
                except IntegrityError as exc:
                    raise ApplicationError(
                        "idempotency_conflict",
                        "A concurrent request already used this idempotency key",
                        409,
                    ) from exc
                row.job_id = self.enqueue(session, row.id)
                session.add(
                    AuditEvent(
                        investigation_id=row.id,
                        event="queued",
                        details={
                            "mode": request.mode,
                            "source_mode": request.source_mode,
                            "review_policy": request.review_policy,
                            "input_hash": payload["payload_hash"],
                        },
                    )
                )
                session.flush()
                result = investigation_view(row, repository)
            created = True
            return result
        finally:
            if not created and payload.get("working_capture"):
                # A disconnected COMMIT can succeed remotely. Delete only when
                # a fresh transaction proves the capture is not referenced.
                try:
                    with self.database.session() as session:
                        admitted = session.get(Investigation, investigation_id) is not None
                    if not admitted:
                        discard_capture(payload, investigation_id, self.settings)
                except Exception:
                    logger.warning(
                        "Source admission outcome is uncertain; immutable capture retained",
                        extra={"investigation_id": investigation_id},
                    )

    def list(
        self,
        cursor: str | None,
        limit: int,
        status: str | None = None,
        repository_id: str | None = None,
    ) -> Page[InvestigationView]:
        with self.database.session() as session:
            query = select(Investigation, Repository).join(Repository)
            if status:
                query = query.where(Investigation.status == status)
            if repository_id:
                query = query.where(Investigation.repository_id == repository_id)
            rows = list(session.execute(_page_query(query, Investigation, cursor).limit(limit + 1)))
            return Page(
                items=[investigation_view(inv, repo) for inv, repo in rows[:limit]],
                next_cursor=_cursor(rows[limit - 1][0]) if len(rows) > limit else None,
            )

    def detail(self, investigation_id: str) -> InvestigationView:
        with self.database.session() as session:
            row = session.get(Investigation, investigation_id)
            if row is None:
                raise ApplicationError(
                    "investigation_not_found", "Investigation was not found", 404
                )
            repository = session.get(Repository, row.repository_id)
            assert repository is not None
            return investigation_view(row, repository, detail=True)

    def cancel(self, investigation_id: str) -> InvestigationView:
        cleanup = None
        with self.database.session() as session:
            row = session.scalar(
                select(Investigation).where(Investigation.id == investigation_id).with_for_update()
            )
            if row is None:
                raise ApplicationError(
                    "investigation_not_found", "Investigation was not found", 404
                )
            if row.status not in TERMINAL:
                row.status = "cancelled" if row.status == "queued" else "cancelling"
                row.updated_at = utcnow()
                if row.status == "cancelled":
                    row.completed_at = row.updated_at
                    cleanup = dict(row.request)
                session.add(
                    AuditEvent(investigation_id=row.id, event="cancel_requested", details={})
                )
            repository = session.get(Repository, row.repository_id)
            assert repository is not None
            result = investigation_view(row, repository, detail=True)
        if cleanup:
            try:
                discard_capture(cleanup, investigation_id, self.settings)
            except OSError:
                logger.warning(
                    "Cancelled source capture cleanup could not be completed",
                    extra={"investigation_id": investigation_id},
                )
        return result

    def report(self, investigation_id: str) -> dict[str, Any]:
        detail = self.detail(investigation_id)
        if detail.report is None:
            raise ApplicationError("report_not_ready", "Report is not available yet", 409)
        return detail.report.model_dump(mode="json")
