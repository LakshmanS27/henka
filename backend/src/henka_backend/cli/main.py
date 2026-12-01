"""HENKA commands. Deterministic analysis needs neither a server nor a model key."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal, cast

import typer
from rich.console import Console

app = typer.Typer(
    name="henka",
    no_args_is_help=True,
    help="Investigate the impact of a Git change with traceable evidence.",
)
console = Console(stderr=True)


@app.command("analyze")
def analyze_command(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False, help="Local Git repository")],
    base: Annotated[str, typer.Option(help="Base commit or ref")] = "main",
    target: Annotated[str, typer.Option(help="Target commit or ref")] = "HEAD",
    comparison: Annotated[str, typer.Option(help="direct or merge-base")] = "direct",
    mode: Annotated[
        str, typer.Option(help="deterministic, single-agent, or multi-agent")
    ] = "deterministic",
    output: Annotated[Path, typer.Option(help="Artifact output directory")] = Path(
        "artifacts/latest"
    ),
    provider_profile: Annotated[
        str | None, typer.Option(help="Configured AI provider profile ID")
    ] = None,
    allow_cloud: Annotated[
        bool, typer.Option(help="Permit source transfer to the selected configured cloud model")
    ] = False,
    max_depth: Annotated[int, typer.Option(min=1, max=10)] = 3,
    max_nodes: Annotated[int, typer.Option(min=1, max=10000)] = 1000,
    timeout: Annotated[float, typer.Option(min=1, max=1800)] = 120,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print the report as JSON to stdout")
    ] = False,
    source_mode: Annotated[str, typer.Option(help="committed or working-tree")] = "committed",
    untracked_paths: Annotated[
        list[str] | None,
        typer.Option(
            "--untracked",
            help="Explicit relative untracked Python file to include; repeat for several files",
        ),
    ] = None,
    review_policy: Annotated[
        str, typer.Option(help="quick, standard, or deep AI review budget")
    ] = "standard",
) -> None:
    from henka_contracts import AnalysisLimits, AnalysisMode, AnalysisRequest

    from henka_backend.application.local import analyze_local, export_local

    try:
        request = AnalysisRequest(
            repo=str(repo.resolve()),
            base=base,
            target=target,
            comparison=cast(Literal["direct", "merge-base"], comparison),
            mode=AnalysisMode(mode),
            source_mode=cast(Literal["committed", "working-tree"], source_mode),
            untracked_paths=untracked_paths or [],
            limits=AnalysisLimits(
                max_depth=max_depth, max_nodes=max_nodes, timeout_seconds=timeout
            ),
        )
        report = analyze_local(
            request,
            provider_profile=provider_profile,
            local_only=not allow_cloud,
            review_policy=review_policy,
            capture_output=output if source_mode == "working-tree" else None,
        )
        export_local(report, output)
    except Exception as exc:
        console.print(f"[red]Analysis failed:[/red] {type(exc).__name__}: {exc}")
        raise typer.Exit(1) from None
    if json_output:
        typer.echo(report.model_dump_json(indent=2))
    else:
        console.print(f"[bold]HENKA[/bold]  {report.base_sha[:8]} → {report.target_sha[:8]}")
        console.print(report.summary)
        console.print(
            f"Changed symbols: {len(report.changed_symbols)} · Impact paths: {len(report.impact_paths)} · Findings: {len(report.findings)} · Related tests: {len(report.tests)}"
        )
        console.print(f"Report: {output.resolve() / 'report.md'}")
        if report.limitations:
            console.print(
                f"[yellow]{len(report.limitations)} analysis limitations recorded in the report.[/yellow]"
            )


@app.command("serve")
def serve(
    host: Annotated[str, typer.Option(help="Bind address; loopback by default")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8000,
) -> None:
    import uvicorn

    from henka_backend.bootstrap.settings import Settings

    if not Settings.from_env().api_token.get_secret_value():
        console.print("[red]Set HENKA_API_TOKEN before starting the API.[/red]")
        raise typer.Exit(1)
    uvicorn.run(
        "henka_backend.api.app:create_app", factory=True, host=host, port=port, log_level="info"
    )


@app.command("worker")
def worker(concurrency: Annotated[int, typer.Option(min=1, max=16)] = 2) -> None:
    from henka_backend.bootstrap.settings import Settings
    from henka_backend.jobs.queue import run_worker

    run_worker(Settings.from_env(), concurrency)


@app.command("migrate")
def migrate() -> None:
    """Apply application migrations and initialize a new queue schema."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from henka_backend.bootstrap.settings import Settings
    from henka_backend.jobs.queue import queue_app
    from henka_backend.persistence.database import Database

    configuration = Path(__file__).resolve().parents[1] / "alembic.ini"
    if not configuration.is_file():
        configuration = Path(__file__).resolve().parents[3] / "alembic.ini"
    if not configuration.is_file():
        console.print(
            "[red]Migrations require the source distribution with backend/alembic.ini.[/red]"
        )
        raise typer.Exit(1)
    command.upgrade(Config(str(configuration)), "head")
    settings = Settings.from_env()
    database = Database(settings.database_url)
    try:
        with database.session() as session:
            exists = session.scalar(text("SELECT to_regclass('public.procrastinate_jobs')"))
        if not exists:
            queue = queue_app(settings.psycopg_dsn)
            with queue.open():
                queue.schema_manager.apply_schema()
    finally:
        database.close()
    console.print("Application and queue schemas are ready.")


@app.command("providers")
def providers() -> None:
    from henka_backend.application.providers import public_profiles
    from henka_backend.bootstrap.settings import Settings

    typer.echo(json.dumps(public_profiles(Settings.from_env()), indent=2))


@app.command("run-tests")
def run_tests(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)],
    image: Annotated[
        str, typer.Option(help="Pinned prebuilt local image ID or image@sha256:digest")
    ],
    tests: Annotated[
        list[str], typer.Option("--test", help="Relative test path or pytest node ID")
    ],
    target: Annotated[str, typer.Option()] = "HEAD",
    collect_only: Annotated[
        bool, typer.Option(help="Collect tests inside the sandbox without running test functions")
    ] = False,
    timeout: Annotated[float, typer.Option(min=1, max=600)] = 60,
    output: Annotated[Path, typer.Option()] = Path("artifacts/test-execution.json"),
) -> None:
    """Explicitly execute/collect selected tests in a disposable local sandbox."""
    from henka_backend.application.sandbox import run_targeted_tests

    try:
        result = run_targeted_tests(
            repo,
            target,
            image=image,
            selectors=tests,
            collect_only=collect_only,
            timeout_seconds=timeout,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(result.model_dump_json(indent=2))
    except Exception as exc:
        console.print(f"[red]Sandbox unavailable:[/red] {type(exc).__name__}: {exc}")
        raise typer.Exit(1) from None
    console.print(f"Test execution: {result.status}. Artifact: {output.resolve()}")
    if result.status not in {"passed", "collection_completed"}:
        raise typer.Exit(1)


@app.command("analyze-pr")
def analyze_pr(
    repository: Annotated[str, typer.Option(help="Configured GitHub owner/repository")],
    number: Annotated[int, typer.Option(min=1, max=1_000_000_000)],
    output: Annotated[Path, typer.Option()] = Path("artifacts/pull-request"),
    mode: Annotated[str, typer.Option()] = "deterministic",
    provider_profile: Annotated[str | None, typer.Option()] = None,
    allow_cloud: Annotated[bool, typer.Option()] = False,
) -> None:
    """Read a PR using a configured GitHub App and analyze immutable snapshots."""
    import asyncio

    from henka_contracts import AnalysisMode, AnalysisRequest

    from henka_backend.application.local import analyze_local, export_local

    snapshot = None
    github_settings = None
    try:
        from henka_backend.integrations.github_app import (
            GitHubAppClient,
            GitHubAppSettings,
            discard_snapshot,
        )

        selected_mode = AnalysisMode(mode)
        github_settings = GitHubAppSettings.from_env()
        snapshot = asyncio.run(
            GitHubAppClient(github_settings).ingest_pull_request(repository, number)
        )
        report = analyze_local(
            AnalysisRequest(
                repo=str(snapshot.mirror_path),
                base=snapshot.effective_base_sha,
                target=snapshot.head_sha,
                comparison="direct",
                mode=selected_mode,
            ),
            provider_profile=provider_profile,
            local_only=not allow_cloud,
        )
        report.metadata["github"] = {
            "repository": snapshot.repository,
            "number": snapshot.number,
            "base_sha": snapshot.base_sha,
            "head_sha": snapshot.head_sha,
            "effective_base_sha": snapshot.effective_base_sha,
            "comparison_strategy": "github-api-merge-base",
        }
        report.base_ref, report.base_sha, report.comparison = (
            snapshot.base_sha,
            snapshot.base_sha,
            "merge-base",
        )
        export_local(report, output)
    except Exception as exc:
        if snapshot is not None and github_settings is not None:
            try:
                discard_snapshot(snapshot, github_settings)
            except (OSError, ValueError):
                pass
        console.print(f"[red]PR analysis failed:[/red] {type(exc).__name__}")
        raise typer.Exit(1) from None
    console.print(
        f"Analyzed {repository} PR #{number} at {snapshot.head_sha[:8]}. Report: {output.resolve() / 'report.md'}"
    )


if __name__ == "__main__":
    app()
