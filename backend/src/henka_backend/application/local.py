"""The CLI and worker share the deterministic engine and report format."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from henka_contracts import AnalysisMode, AnalysisReport, AnalysisRequest

from henka_backend.application.artifacts import atomic_write


def analyze_local(
    request: AnalysisRequest,
    *,
    provider_profile: str | None = None,
    local_only: bool = True,
    review_policy: str = "standard",
    capture_output: Path | None = None,
) -> AnalysisReport:
    from henka_analysis import analyze, capture_working_tree, verify_report

    from henka_backend.bootstrap.settings import Settings

    if review_policy not in {"quick", "standard", "deep"}:
        raise ValueError("Review policy must be quick, standard, or deep")
    settings = Settings.from_env()
    working_capture = None
    if request.source_mode == "working-tree":
        if capture_output is not None and capture_output.resolve().is_relative_to(
            Path(request.repo).resolve()
        ):
            raise ValueError("Working review output must be outside the selected repository")
        if settings.cache_root.resolve().is_relative_to(Path(request.repo).resolve()):
            raise ValueError("Working review cache must be outside the selected repository")
        working_capture = capture_working_tree(request)
        if capture_output is not None:
            atomic_write(
                capture_output / "source-capture.json",
                json.dumps(
                    working_capture, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode(),
            )

    report = analyze(
        request.model_copy(update={"mode": AnalysisMode.DETERMINISTIC}),
        working_capture=working_capture,
        parse_cache=settings.cache_root,
    )
    if request.mode != AnalysisMode.DETERMINISTIC:
        from henka_ai import enhance_report

        from henka_backend.persistence.local_review_stores import LocalReviewDocuments

        report = asyncio.run(
            enhance_report(
                report,
                profile=provider_profile,
                mode="single" if request.mode == AnalysisMode.SINGLE_AGENT else "multi",
                local_only=local_only,
                review_policy=review_policy,
                working_capture=working_capture,
                cache_store=LocalReviewDocuments(
                    settings.cache_root,
                    repository=request.repo,
                    review_policy=review_policy,
                    source_mode=request.source_mode,
                ),
                payload_store=LocalReviewDocuments(
                    settings.cache_root,
                    repository=request.repo,
                    review_policy=review_policy,
                    source_mode=request.source_mode,
                    payload=True,
                ),
            )
        )
    errors = verify_report(report, repo=request.repo, working_capture=working_capture)
    if errors:
        raise ValueError("Report failed source/evidence verification: " + "; ".join(errors[:5]))
    return report


def export_local(report: AnalysisReport, output: Path) -> None:
    from henka_analysis import render_markdown

    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    files = {"report.json": report.model_dump_json(indent=2), "report.md": render_markdown(report)}
    manifest: dict[str, Any] = {
        "schema_version": report.schema_version,
        "analyzer_version": report.analyzer_version,
        "repository_path": report.repository_path,
        "base_ref": report.base_ref,
        "target_ref": report.target_ref,
        "base_sha": report.base_sha,
        "target_sha": report.target_sha,
        "effective_base_sha": report.effective_base_sha,
        "comparison": report.comparison,
        "mode": report.mode.value,
        "metadata": report.metadata,
        "files": {},
    }
    for name, body in files.items():
        destination = output / name
        atomic_write(destination, body.encode())
        manifest["files"][name] = {
            "sha256": hashlib.sha256(body.encode()).hexdigest(),
            "bytes": len(body.encode()),
        }
    captured = output / "source-capture.json"
    if report.source_mode == "working-tree" and captured.is_file():
        content = captured.read_bytes()
        manifest["workspace_hash"] = report.workspace_hash
        manifest["files"][captured.name] = {
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        }
    atomic_write(output / "manifest.json", json.dumps(manifest, indent=2, default=str).encode())
