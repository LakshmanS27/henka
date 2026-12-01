"""Deterministic provenance gates complement, rather than trust, semantic review."""

from __future__ import annotations

import hashlib
import re

from henka_contracts import AnalysisReport

from henka_ai.models import FindingDraft


def validate_evidence(report: AnalysisReport) -> list[str]:
    errors: list[str] = []
    snapshots = {s.id: s.commit_sha for s in report.snapshots}
    symbols = {s.id: s for s in report.symbols}
    relationships = {r.id: r for r in report.relationships}
    if len({e.id for e in report.evidence}) != len(report.evidence):
        errors.append("duplicate evidence identity")
    for e in report.evidence:
        if snapshots.get(e.snapshot_id) != e.commit_sha:
            errors.append(f"evidence {e.id}: snapshot mismatch")
        if (
            e.start_line > e.end_line
            or hashlib.sha256(e.snippet.encode()).hexdigest() != e.snippet_hash
        ):
            errors.append(f"evidence {e.id}: invalid excerpt hash/span")
        if e.symbol_id:
            symbol = symbols.get(e.symbol_id)
            if not symbol or symbol.snapshot_id != e.snapshot_id or symbol.path != e.path:
                errors.append(f"evidence {e.id}: symbol mismatch")
    for path in report.impact_paths:
        if len(path.symbol_ids) != len(path.relationship_ids) + 1 or path.depth != len(
            path.relationship_ids
        ):
            errors.append(f"path {path.id}: invalid depth")
            continue
        if (
            not path.symbol_ids
            or path.symbol_ids[0] != path.changed_symbol_id
            or path.symbol_ids[-1] != path.consumer_symbol_id
        ):
            errors.append(f"path {path.id}: invalid endpoints")
        for index, rid in enumerate(path.relationship_ids):
            rel = relationships.get(rid)
            if (
                not rel
                or rel.snapshot_id != path.snapshot_id
                or rel.source_id != path.symbol_ids[index + 1]
                or rel.target_id != path.symbol_ids[index]
            ):
                errors.append(f"path {path.id}: invalid relationship")
    return errors


def check_draft(draft: FindingDraft, report: AnalysisReport, seen_evidence: set[str]) -> list[str]:
    known_evidence = {e.id for e in report.evidence}
    known_symbols = {s.id for s in report.symbols}
    known_paths = {p.id for p in report.impact_paths}
    errors = []
    if not set(draft.evidence_ids) <= known_evidence:
        errors.append("unknown evidence IDs")
    if not set(draft.evidence_ids) <= seen_evidence:
        errors.append("evidence was not retrieved")
    if not set(draft.affected_symbol_ids) <= known_symbols:
        errors.append("unknown affected symbols")
    if not set(draft.impact_path_ids) <= known_paths:
        errors.append("unknown impact paths")
    executed = any(t.status == "executed" and t.execution_artifact_id for t in report.tests)
    if not executed and re.search(
        r"\b(?:tests?\s+(?:passed|failed|ran|were executed)|executed\s+(?:the\s+)?tests?)\b",
        draft.description,
        re.I,
    ):
        errors.append("unsupported executed-test claim")
    if (draft.impact is not None or draft.likelihood is not None) and not draft.scoring_reasons:
        errors.append("risk inputs lack scoring reasons")
    return errors
