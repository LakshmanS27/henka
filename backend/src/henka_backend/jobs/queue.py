"""PostgreSQL queue registration and transactional enqueueing."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from henka_backend.bootstrap.settings import Settings


@lru_cache(maxsize=4)
def queue_app(dsn: str):
    import procrastinate

    app = procrastinate.App(
        connector=procrastinate.PsycopgConnector(conninfo=dsn, min_size=1, max_size=4)
    )

    @app.task(
        name="henka.investigate",
        queue="investigations",
        retry=procrastinate.RetryStrategy(
            max_attempts=3, wait=5, retry_exceptions={ConnectionError, TimeoutError, OSError}
        ),
    )
    def investigate(investigation_id: str) -> None:
        from henka_backend.jobs.executor import execute_investigation

        settings = Settings.from_env().model_copy(
            update={"database_url": dsn.replace("postgresql://", "postgresql+psycopg://", 1)}
        )
        execute_investigation(investigation_id, settings)

    @app.periodic(cron="* * * * *")
    @app.task(
        name="henka.recover", queue="maintenance", queueing_lock="henka.recover", pass_context=True
    )
    async def recover(context: Any, timestamp: int) -> None:
        # Queue worker heartbeat detects genuinely abandoned tasks; application
        # leases/fences provide a second check before a replacement can publish.
        settings = Settings.from_env()
        stalled = await app.job_manager.get_stalled_jobs(
            seconds_since_heartbeat=settings.lease_seconds
        )
        for job in stalled:
            if job.task_name == "henka.investigate":
                await app.job_manager.retry_job(job)

    return app


def enqueue_investigation(session: Session, investigation_id: str, settings: Settings) -> int:
    app = queue_app(settings.psycopg_dsn)
    raw_connection = session.connection().connection.driver_connection
    return app.configure_task(
        "henka.investigate", connection=raw_connection, lock=f"investigation:{investigation_id}"
    ).defer(investigation_id=investigation_id)


def run_worker(settings: Settings, concurrency: int = 2) -> None:
    queue_app(settings.psycopg_dsn).run_worker(
        concurrency=concurrency,
        queues=["investigations", "maintenance"],
        shutdown_graceful_timeout=15,
    )
