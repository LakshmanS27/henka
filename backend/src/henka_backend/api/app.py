"""Authenticated local API. Importing this module does not connect to the database."""

from __future__ import annotations

import hmac
from collections import deque
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from henka_contracts import Evidence, Finding
from sqlalchemy import text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from henka_backend import __version__
from henka_backend.api.body_limit import BodyLimitMiddleware
from henka_backend.api.schemas import (
    GraphView,
    HealthView,
    InvestigationCreate,
    InvestigationPreview,
    InvestigationView,
    Page,
    ProviderView,
    RepositoryCreate,
    RepositoryView,
)
from henka_backend.application.errors import ApplicationError
from henka_backend.application.providers import public_profiles
from henka_backend.application.service import InvestigationService
from henka_backend.bootstrap.settings import Settings, get_settings
from henka_backend.persistence.database import Database

_AUTHENTICATION = Depends(HTTPBearer(auto_error=False))


def create_app(
    settings: Settings | None = None, database: Database | None = None, enqueue: Any = None
) -> FastAPI:
    settings = settings or get_settings()
    database = database or Database(settings.database_url)
    if enqueue is None:
        from henka_backend.jobs.queue import enqueue_investigation

        def enqueue_default(session, investigation_id):
            return enqueue_investigation(session, investigation_id, settings)

        enqueue = enqueue_default
    service = InvestigationService(database, settings, enqueue)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        database.close()

    app = FastAPI(
        title="HENKA API",
        version=__version__,
        description="Evidence-backed engineering change impact investigations",
        lifespan=lifespan,
    )
    app.state.settings, app.state.database, app.state.service = settings, database, service
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def request_boundary(request: Request, call_next: Any):
        origin = request.headers.get("origin")
        if origin and origin not in settings.allowed_origins:
            return JSONResponse(
                {"error": {"code": "origin_not_allowed", "message": "Origin is not permitted"}},
                status_code=403,
            )
        length = request.headers.get("content-length")
        if length:
            try:
                oversized = int(length) > 1_000_000
            except ValueError:
                return JSONResponse(
                    {
                        "error": {
                            "code": "invalid_content_length",
                            "message": "Invalid request length",
                        }
                    },
                    status_code=400,
                )
            if oversized:
                return JSONResponse(
                    {
                        "error": {
                            "code": "request_too_large",
                            "message": "Request exceeds one megabyte",
                        }
                    },
                    status_code=413,
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(ApplicationError)
    async def application_error(_request: Request, exc: ApplicationError):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        # Pydantic's input field can contain credentials or source; do not echo it.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(
            {
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "details": errors,
                }
            },
            status_code=422,
        )

    def authorize(credentials: HTTPAuthorizationCredentials | None = _AUTHENTICATION) -> None:
        token = settings.api_token.get_secret_value()
        if not token:
            raise ApplicationError(
                "authentication_unconfigured", "Set HENKA_API_TOKEN before using the API", 503
            )
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials.encode(), token.encode())
        ):
            raise ApplicationError("unauthorized", "A valid local access token is required", 401)

    auth = [Depends(authorize)]

    @app.get("/health", response_model=HealthView)
    def health() -> HealthView:
        return HealthView(status="ok", version=__version__)

    @app.get("/health/ready", response_model=HealthView)
    def ready() -> HealthView:
        try:
            with database.session() as session:
                session.execute(text("SELECT 1"))
        except Exception as exc:
            raise ApplicationError("database_unavailable", "Database is not ready", 503) from exc
        return HealthView(status="ok", version=__version__, database="ready")

    @app.post("/api/v1/integrations/github/webhook", status_code=202)
    async def github_webhook(request: Request):
        from starlette.concurrency import run_in_threadpool

        from henka_backend.integrations.github import receive_pull_request

        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 1_000_000:
                raise ApplicationError(
                    "request_too_large", "Webhook payload exceeds one megabyte", 413
                )
            chunks.append(chunk)
        body = b"".join(chunks)
        return await run_in_threadpool(
            receive_pull_request,
            body,
            request.headers.get("x-hub-signature-256"),
            request.headers.get("x-github-delivery"),
            request.headers.get("x-github-event"),
            service,
            settings,
        )

    @app.get("/api/v1/providers", response_model=Page[ProviderView], dependencies=auth)
    def providers() -> Page[ProviderView]:
        return Page(items=[ProviderView.model_validate(p) for p in public_profiles(settings)])

    @app.post(
        "/api/v1/repositories", response_model=RepositoryView, status_code=201, dependencies=auth
    )
    def add_repository(request: RepositoryCreate) -> RepositoryView:
        return service.add_repository(request)

    @app.get("/api/v1/repositories", response_model=Page[RepositoryView], dependencies=auth)
    def repositories(
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=50, ge=1, le=100),
    ) -> Page[RepositoryView]:
        return service.repositories(cursor, limit)

    @app.post(
        "/api/v1/investigations/preview",
        response_model=InvestigationPreview,
        dependencies=auth,
    )
    def preview_investigation(request: InvestigationCreate) -> InvestigationPreview:
        return service.preview(request)

    @app.post(
        "/api/v1/investigations",
        response_model=InvestigationView,
        status_code=202,
        dependencies=auth,
    )
    def create_investigation(
        request: InvestigationCreate,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> InvestigationView:
        return service.create(request, idempotency_key)

    @app.get("/api/v1/investigations", response_model=Page[InvestigationView], dependencies=auth)
    def investigations(
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=30, ge=1, le=100),
        status: str | None = Query(default=None, max_length=24),
        repository_id: str | None = Query(default=None, max_length=36),
    ) -> Page[InvestigationView]:
        return service.list(cursor, limit, status, repository_id)

    @app.get(
        "/api/v1/investigations/{investigation_id}",
        response_model=InvestigationView,
        dependencies=auth,
    )
    def investigation(investigation_id: str) -> InvestigationView:
        return service.detail(investigation_id)

    @app.post(
        "/api/v1/investigations/{investigation_id}/cancel",
        response_model=InvestigationView,
        dependencies=auth,
    )
    def cancel(investigation_id: str) -> InvestigationView:
        return service.cancel(investigation_id)

    @app.get(
        "/api/v1/investigations/{investigation_id}/findings",
        response_model=Page[Finding],
        dependencies=auth,
    )
    def findings(
        investigation_id: str,
        offset: int = Query(default=0, ge=0, le=10000),
        limit: int = Query(default=50, ge=1, le=100),
        cursor: str | None = Query(default=None, pattern=r"^[0-9]{1,5}$"),
        status: str | None = Query(default=None, max_length=32),
        risk_band: str | None = Query(default=None, max_length=24),
    ) -> Page[Finding]:
        if cursor is not None:
            offset = int(cursor)
            if offset > 10000:
                raise ApplicationError("invalid_cursor", "Finding cursor exceeds its limit", 422)
        items = service.report(investigation_id).get("findings", [])
        items = [
            item
            for item in items
            if (status is None or item["status"] == status)
            and (risk_band is None or item["risk_band"] == risk_band)
        ]
        return Page(
            items=[Finding.model_validate(item) for item in items[offset : offset + limit]],
            next_cursor=str(offset + limit) if offset + limit < len(items) else None,
        )

    @app.get(
        "/api/v1/investigations/{investigation_id}/evidence/{evidence_id}",
        response_model=Evidence,
        dependencies=auth,
    )
    def evidence(investigation_id: str, evidence_id: str) -> Evidence:
        item = next(
            (
                e
                for e in service.report(investigation_id).get("evidence", [])
                if e["id"] == evidence_id
            ),
            None,
        )
        if item is None:
            raise ApplicationError(
                "evidence_not_found", "Evidence was not found in this investigation", 404
            )
        return Evidence.model_validate(item)

    @app.get(
        "/api/v1/investigations/{investigation_id}/graph",
        response_model=GraphView,
        dependencies=auth,
    )
    def graph(
        investigation_id: str,
        symbol_id: str | None = Query(default=None, max_length=256),
        snapshot_id: str | None = Query(default=None, max_length=256),
        path_id: str | None = Query(default=None, max_length=256),
        depth: int = Query(default=2, ge=0, le=5),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> GraphView:
        report = service.report(investigation_id)
        symbols = {
            node["id"]: node
            for node in report.get("symbols", [])
            if snapshot_id is None or node["snapshot_id"] == snapshot_id
        }
        edges = [
            e
            for e in report.get("relationships", [])
            if e.get("target_id") in symbols and e["source_id"] in symbols
        ]
        paths = [
            p
            for p in report.get("impact_paths", [])
            if snapshot_id is None or p["snapshot_id"] == snapshot_id
        ]
        selected: set[str] = set()
        truncated = False
        if path_id:
            chosen = next((p for p in paths if p["id"] == path_id), None)
            if chosen is None:
                raise ApplicationError("path_not_found", "Impact path was not found", 404)
            selected.update(chosen["symbol_ids"])
            paths = [chosen]
        else:
            seeds = (
                [symbol_id]
                if symbol_id
                else [
                    c.get("target_symbol_id") or c.get("base_symbol_id")
                    for c in report.get("changed_symbols", [])
                ]
            )
            seeds = [seed for seed in seeds if seed in symbols]
            if symbol_id and not seeds:
                raise ApplicationError(
                    "symbol_not_found", "Symbol was not found in the selected snapshot", 404
                )
            queue = deque((seed, 0) for seed in seeds)
            neighbors: dict[str, set[str]] = {}
            for edge in edges:
                neighbors.setdefault(edge["source_id"], set()).add(edge["target_id"])
                neighbors.setdefault(edge["target_id"], set()).add(edge["source_id"])
            while queue:
                node_id, level = queue.popleft()
                if node_id in selected:
                    continue
                if len(selected) >= limit:
                    truncated = True
                    break
                selected.add(node_id)
                if level < depth:
                    queue.extend(
                        (neighbor, level + 1) for neighbor in sorted(neighbors.get(node_id, []))
                    )
        ordered = sorted(selected)
        if len(ordered) > limit:
            truncated = True
            ordered = ordered[:limit]
        selected = set(ordered)
        return GraphView(
            nodes=[symbols[node_id] for node_id in ordered],
            edges=[
                edge
                for edge in edges
                if edge["source_id"] in selected and edge["target_id"] in selected
            ],
            paths=[p for p in paths if set(p["symbol_ids"]).issubset(selected)],
            truncated=truncated,
            snapshot_id=snapshot_id,
        )

    @app.get("/api/v1/investigations/{investigation_id}/report", dependencies=auth)
    def report(investigation_id: str, format: Literal["json", "markdown"] = "json"):
        content = service.report(investigation_id)
        filename = f"henka-{investigation_id}.{'md' if format == 'markdown' else 'json'}"
        if format == "markdown":
            from henka_analysis import render_markdown
            from henka_contracts import AnalysisReport

            return PlainTextResponse(
                render_markdown(AnalysisReport.model_validate(content)),
                media_type="text/markdown",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        return JSONResponse(
            content, headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )

    return app
