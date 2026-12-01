"""One immutable deterministic report shared by stage and graph references."""

from __future__ import annotations

from typing import Any

from henka_contracts import AnalysisReport

from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.json_blobs import PrivateJSONBlobs


def save_report(report: AnalysisReport, repository_id: str, settings: Settings) -> dict[str, Any]:
    reference = PrivateJSONBlobs(settings.artifact_root).put(
        "ai-payloads", repository_id, report.model_dump(mode="json")
    )
    return {"kind": "deterministic-report", "document": reference}


def load_report(value: dict[str, Any], repository_id: str, settings: Settings) -> AnalysisReport:
    if value.get("kind") == "deterministic-report":
        reference = value.get("document", {})
        if reference.get("namespace") != "ai-payloads" or reference.get("owner") != repository_id:
            raise ValueError("Deterministic checkpoint belongs to a different repository")
        return AnalysisReport.model_validate(
            PrivateJSONBlobs(settings.artifact_root).read(reference)
        )
    # Read application checkpoints produced before compact payload references.
    return AnalysisReport.model_validate(value)
