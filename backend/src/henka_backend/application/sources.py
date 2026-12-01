"""Capture working content once at admission and retain only an immutable ref."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from henka_contracts import AnalysisLimits, AnalysisRequest

from henka_backend.api.schemas import InvestigationCreate
from henka_backend.application.errors import ApplicationError
from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.json_blobs import PrivateJSONBlobs


def capture_source(
    request: InvestigationCreate, path: Path, investigation_id: str, settings: Settings
) -> dict[str, Any]:
    from henka_analysis import capture_working_tree

    if settings.artifact_root.resolve().is_relative_to(path):
        raise ApplicationError(
            "external_storage_required",
            "Working captures require HENKA_ARTIFACT_ROOT outside the selected repository so source and Git state remain unchanged.",
            422,
        )
    if settings.cache_root.resolve().is_relative_to(path):
        raise ApplicationError(
            "external_storage_required",
            "Working reviews require HENKA_CACHE_ROOT outside the selected repository so source and Git state remain unchanged.",
            422,
        )
    try:
        capture = capture_working_tree(
            AnalysisRequest(
                repo=str(path),
                base=request.base,
                target="HEAD",
                comparison=request.comparison,
                source_mode="working-tree",
                untracked_paths=request.untracked_paths,
                limits=AnalysisLimits(max_depth=request.max_depth, max_nodes=request.max_nodes),
            )
        )
    except (ValueError, OSError) as exc:
        if getattr(exc, "code", None) == "sparse_worktree_unsupported":
            raise ApplicationError(
                "sparse_worktree_unsupported",
                "Working changes require a full Git checkout. Sparse or skip-worktree files cannot be captured reliably; use committed revisions or a full checkout.",
                422,
            ) from exc
        raise ApplicationError(
            "working_capture_failed",
            "Working changes could not be captured consistently. Refresh the preview and try again.",
            409,
        ) from exc
    fingerprint = capture["manifest_hash"]
    if request.expected_capture_hash and request.expected_capture_hash != fingerprint:
        raise ApplicationError(
            "working_changes_changed",
            "Working changes changed after the preview. Refresh the preview before starting this review.",
            409,
        )
    reference = PrivateJSONBlobs(settings.artifact_root).put(
        "working-captures", investigation_id, capture
    )
    return {
        "working_capture": reference,
        "capture_hash": fingerprint,
        "workspace_hash": capture["target_snapshot"]["content_hash"],
        "resolved_base": capture["base_sha"],
        "resolved_target": capture["head_sha"],
    }


def load_capture(
    payload: dict[str, Any], investigation_id: str, settings: Settings
) -> dict[str, Any] | None:
    if payload.get("source_mode", "committed") != "working-tree":
        return None
    reference = payload.get("working_capture")
    if (
        not isinstance(reference, dict)
        or reference.get("namespace") != "working-captures"
        or reference.get("owner") != investigation_id
    ):
        raise ValueError("Working investigation does not have an owned immutable source capture")
    capture = PrivateJSONBlobs(settings.artifact_root).read(reference)
    if capture.get("manifest_hash") != payload.get("capture_hash") or capture.get(
        "target_snapshot", {}
    ).get("content_hash") != payload.get("workspace_hash"):
        raise ValueError("Working investigation capture identity does not match its request")
    return capture


def discard_capture(payload: dict[str, Any], investigation_id: str, settings: Settings) -> None:
    reference = payload.get("working_capture")
    if isinstance(reference, dict):
        PrivateJSONBlobs(settings.artifact_root).discard(
            reference, namespace="working-captures", owner=investigation_id
        )


def input_hash(payload: dict[str, Any]) -> str:
    identity = {
        key: value
        for key, value in payload.items()
        if key not in {"working_capture", "expected_capture_hash", "payload_hash"}
    }
    return hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
