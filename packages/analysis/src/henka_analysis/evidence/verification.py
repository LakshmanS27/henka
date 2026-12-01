"""Deterministic publication checks, optionally verified against Git blobs again."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from henka_analysis.snapshots.git import AnalysisError, GitRepository
from henka_analysis.snapshots.working_tree import load_working_capture
from henka_contracts import AnalysisLimits, AnalysisReport


def verify_report(
    report: AnalysisReport,
    repo: str | Path | None = None,
    *,
    working_capture: dict[str, Any] | None = None,
) -> list[str]:
    errors: list[str] = []
    snapshots = {item.id: item for item in report.snapshots}
    symbols = {item.id: item for item in report.symbols}
    evidence = {item.id: item for item in report.evidence}
    edges = {item.id: item for item in report.relationships}
    paths = {item.id: item for item in report.impact_paths}
    for name, items in (
        ("snapshot", report.snapshots),
        ("symbol", report.symbols),
        ("evidence", report.evidence),
        ("relationship", report.relationships),
        ("path", report.impact_paths),
        ("finding", report.findings),
    ):
        if len({item.id for item in items}) != len(items):
            errors.append(f"Duplicate {name} identities")
    source_snapshots = {}
    if report.source_mode == "working-tree":
        if working_capture is None:
            errors.append("Immutable working capture is required to verify workspace evidence")
        else:
            try:
                captured = load_working_capture(working_capture)
                if (
                    report.metadata.get("working_capture_hash") != captured.manifest_hash
                    or report.workspace_hash != captured.target.content_hash
                    or report.target_sha != captured.head_sha
                    or report.base_sha != captured.base_sha
                    or report.effective_base_sha != captured.effective_base_sha
                ):
                    raise AnalysisError("Report does not match its immutable working capture")
                for declared_snapshot in report.snapshots:
                    captured_snapshot = (
                        captured.base if declared_snapshot.label == "base" else captured.target
                    )
                    if (
                        declared_snapshot.kind != captured_snapshot.kind
                        or declared_snapshot.commit_sha != captured_snapshot.sha
                        or declared_snapshot.content_hash != captured_snapshot.content_hash
                    ):
                        raise AnalysisError("Snapshot identity does not match its working capture")
                    source_snapshots[declared_snapshot.id] = captured_snapshot
            except (AnalysisError, OSError) as exc:
                errors.append(f"Working source verification unavailable: {exc}")
    elif repo is not None:
        try:
            limits = AnalysisLimits.model_validate(report.metadata.get("analysis_limits", {}))
            reader = GitRepository(
                repo,
                max_files=limits.max_files,
                max_file_bytes=limits.max_file_bytes,
                max_total_bytes=limits.max_total_bytes,
                timeout=limits.timeout_seconds,
            )
            for declared_snapshot in report.snapshots:
                source_snapshots[declared_snapshot.id] = reader.snapshot(
                    declared_snapshot.commit_sha
                )
        except (AnalysisError, OSError) as exc:
            errors.append(f"Source verification unavailable: {exc}")
    for symbol in report.symbols:
        if symbol.snapshot_id not in snapshots:
            errors.append(f"Symbol {symbol.id} has unknown snapshot")
        if symbol.parent_id:
            parent = symbols.get(symbol.parent_id)
            if not parent or parent.snapshot_id != symbol.snapshot_id or parent.path != symbol.path:
                errors.append(f"Symbol {symbol.id} has invalid parent")
    for item in report.evidence:
        if item.redacted:
            errors.append(
                f"Evidence {item.id} is redacted without an audited trusted transformation"
            )
        snapshot = snapshots.get(item.snapshot_id)
        if not snapshot or snapshot.commit_sha != item.commit_sha:
            errors.append(f"Evidence {item.id} has incorrect snapshot/commit")
        if snapshot and snapshot.kind != item.source_kind:
            errors.append(f"Evidence {item.id} has incorrect source kind")
        if item.end_line < item.start_line:
            errors.append(f"Evidence {item.id} has reversed source span")
        if hashlib.sha256(item.snippet.encode()).hexdigest() != item.snippet_hash:
            errors.append(f"Evidence {item.id} snippet hash does not match")
        if item.symbol_id:
            cited_symbol = symbols.get(item.symbol_id)
            if (
                not cited_symbol
                or cited_symbol.snapshot_id != item.snapshot_id
                or cited_symbol.path != item.path
            ):
                errors.append(f"Evidence {item.id} has incorrect symbol context")
        if item.snapshot_id in source_snapshots:
            blob = source_snapshots[item.snapshot_id].files.get(item.path)
            if not blob or blob.sha != item.blob_sha:
                errors.append(f"Evidence {item.id} blob is unavailable or mismatched")
            elif item.end_line > max(1, len(blob.lines)):
                errors.append(f"Evidence {item.id} source span is outside its immutable blob")
            elif not item.redacted:
                actual = "\n".join(blob.lines[item.start_line - 1 : item.end_line])
                if actual != item.snippet:
                    errors.append(f"Evidence {item.id} does not match immutable source")
    for edge in report.relationships:
        source = symbols.get(edge.source_id)
        target = symbols.get(edge.target_id or "")
        if not source or source.snapshot_id != edge.snapshot_id:
            errors.append(f"Relationship {edge.id} has invalid source")
        if edge.target_id and (not target or target.snapshot_id != edge.snapshot_id):
            errors.append(f"Relationship {edge.id} crosses snapshots or has invalid target")
        if any(value not in evidence for value in edge.evidence_ids):
            errors.append(f"Relationship {edge.id} cites missing evidence")
        elif any(evidence[value].snapshot_id != edge.snapshot_id for value in edge.evidence_ids):
            errors.append(f"Relationship {edge.id} cites evidence from another snapshot")
    for change in report.changed_symbols:
        for symbol_id in (change.base_symbol_id, change.target_symbol_id):
            if symbol_id and symbol_id not in symbols:
                errors.append(f"Changed definition {change.id} has a missing symbol")
        for symbol_id, expected_label in (
            (change.base_symbol_id, "base"),
            (change.target_symbol_id, "target"),
        ):
            if symbol_id in symbols:
                declared = snapshots.get(symbols[symbol_id].snapshot_id)
                if declared is None or declared.label != expected_label:
                    errors.append(f"Changed definition {change.id} has the wrong snapshot side")
        if not change.evidence_ids or any(value not in evidence for value in change.evidence_ids):
            errors.append(f"Changed definition {change.id} lacks valid evidence")
    for path in report.impact_paths:
        if (
            not path.symbol_ids
            or path.changed_symbol_id != path.symbol_ids[0]
            or path.consumer_symbol_id != path.symbol_ids[-1]
        ):
            errors.append(f"Impact path {path.id} endpoints do not match")
        if len(path.relationship_ids) + 1 != len(path.symbol_ids) or path.depth != len(
            path.relationship_ids
        ):
            errors.append(f"Impact path {path.id} has inconsistent length")
            continue
        if any(
            value not in symbols or symbols[value].snapshot_id != path.snapshot_id
            for value in path.symbol_ids
        ):
            errors.append(f"Impact path {path.id} crosses snapshots or has missing symbols")
        for i, relationship_id in enumerate(path.relationship_ids):
            path_edge = edges.get(relationship_id)
            if (
                not path_edge
                or path_edge.source_id != path.symbol_ids[i + 1]
                or path_edge.target_id != path.symbol_ids[i]
            ):
                errors.append(f"Impact path {path.id} has an invalid dependency step")
    for finding in report.findings:
        if not finding.evidence_ids or any(value not in evidence for value in finding.evidence_ids):
            errors.append(f"Finding {finding.id} lacks valid evidence")
        if any(value not in symbols for value in finding.affected_symbol_ids):
            errors.append(f"Finding {finding.id} references missing symbols")
        if any(value not in paths for value in finding.impact_path_ids):
            errors.append(f"Finding {finding.id} references missing impact paths")
        expected_score = (
            finding.impact * finding.likelihood if finding.impact and finding.likelihood else None
        )
        if finding.risk_score != expected_score:
            errors.append(f"Finding {finding.id} risk score is inconsistent")
        expected_band = (
            "unknown"
            if expected_score is None
            else "low"
            if expected_score <= 4
            else "moderate"
            if expected_score <= 9
            else "high"
            if expected_score <= 15
            else "critical"
        )
        if finding.risk_band != expected_band:
            errors.append(f"Finding {finding.id} risk band is inconsistent")
        if finding.source == "ai" and finding.status == "confirmed":
            errors.append(f"Finding {finding.id} cannot be confirmed solely by AI")
    for test in report.tests:
        if test.symbol_id not in symbols or any(
            value not in evidence for value in test.evidence_ids
        ):
            errors.append(f"Test assessment {test.id} references missing source/evidence")
        if test.status in ("executed", "collected") and not test.execution_artifact_id:
            errors.append(f"Test assessment {test.id} has no execution artifact")
    return errors
