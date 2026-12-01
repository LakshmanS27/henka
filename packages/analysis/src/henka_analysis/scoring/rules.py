"""Transparent rule-based findings. Runtime defects are not inferred from syntax."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from henka_analysis.changes.groups import is_test_context, related_group
from henka_analysis.parsing.parser import ParsedFile
from henka_analysis.snapshots.git import stable_id
from henka_contracts import (
    ChangedSymbol,
    Finding,
    FindingStatus,
    ImpactPath,
    Relationship,
    Symbol,
    TestAssessment,
)

RiskBand = Literal["low", "moderate", "high", "critical", "unknown"]


def score(impact: int | None, likelihood: int | None) -> tuple[int | None, RiskBand]:
    if impact is None or likelihood is None:
        return None, "unknown"
    value = impact * likelihood
    band: RiskBand = (
        "low" if value <= 4 else "moderate" if value <= 9 else "high" if value <= 15 else "critical"
    )
    return value, band


def create_findings(
    changed: list[ChangedSymbol],
    symbols: list[Symbol],
    paths: list[ImpactPath],
    edges: list[Relationship],
    tests: list[TestAssessment],
    parsed: list[ParsedFile],
) -> list[Finding]:
    index = {symbol.id: symbol for symbol in symbols}
    path_index: dict[str, list[ImpactPath]] = defaultdict(list)
    for path in paths:
        path_index[path.changed_symbol_id].append(path)
    edge_index = {edge.id: edge for edge in edges}
    protected_ids = {value for test in tests for value in test.related_symbol_ids}
    returns = {key: value for file in parsed for key, value in file.returns.items()}
    branches = {key: value for file in parsed for key, value in file.branches.items()}
    findings: list[Finding] = []
    gaps: dict[tuple[str, str], list[Finding]] = defaultdict(list)
    changed_ids = {
        value for item in changed for value in (item.base_symbol_id, item.target_symbol_id) if value
    }
    changed_parent_ids = {
        item.parent_id for item in symbols if item.id in changed_ids and item.parent_id
    }
    for change in changed:
        before = index.get(change.base_symbol_id or "")
        after = index.get(change.target_symbol_id or "")
        symbol = after or before
        if not symbol or is_test_context(symbol) or symbol.kind == "module":
            continue
        related_paths = [
            *path_index.get(change.base_symbol_id or "", []),
            *path_index.get(change.target_symbol_id or "", []),
        ]
        consumers = [
            path
            for path in related_paths
            if not index[path.consumer_symbol_id].is_test
            and index[path.consumer_symbol_id].kind != "module"
        ]
        direct = [path for path in consumers if path.depth == 1]
        # Base and target copies of the same consumer count once in the narrative.
        consumer_names = sorted(
            {
                f"{index[path.consumer_symbol_id].path}:{index[path.consumer_symbol_id].qualified_name}"
                for path in consumers
            }
        )
        signature_changed = bool(before and after and before.signature != after.signature)
        returns_changed = bool(
            before and after and returns.get(before.id, []) != returns.get(after.id, [])
        )
        if consumers:
            if change.change_kind == "deleted":
                title = f"Removed definition has existing consumers: {symbol.qualified_name}"
                description = f"The base snapshot contains {len(consumer_names)} statically connected consumer(s) of this removed definition. Their target versions require validation; base paths alone do not establish a target runtime failure."
                category = "removed-contract"
            elif signature_changed:
                title = f"Signature change reaches consumers: {symbol.qualified_name}"
                description = f"{change.reason}. {len(consumer_names)} consumer(s) are connected by static paths. Argument compatibility and any adapters must be checked in the target snapshot."
                category = "signature-contract"
            elif returns_changed:
                assert before is not None and after is not None
                title = f"Return behavior changed: {symbol.qualified_name}"
                description = f"Return expressions changed from {returns.get(before.id, [])!r} to {returns.get(after.id, [])!r}. {len(consumer_names)} statically connected consumer(s) may depend on the previous return contract. The intended units/types and existence of a defect are not established by syntax."
                category = "return-contract"
            else:
                title = f"Changed implementation reaches consumers: {symbol.qualified_name}"
                description = f"The definition's normalized syntax changed and {len(consumer_names)} consumer(s) have static dependency paths. Validate consumer behavior under the changed implementation."
                category = "behavioral-impact"
            evidence_ids = list(change.evidence_ids)
            for path in direct[:10]:
                for edge_id in path.relationship_ids:
                    evidence_ids.extend(edge_index[edge_id].evidence_ids)
            all_resolved = all(path.resolution == "resolved_static" for path in consumers)
            # The score is a declared provisional prioritization rubric, not an
            # empirical probability estimate or a model confidence score.
            impact = 3
            likelihood = 3 if signature_changed or change.change_kind == "deleted" else 2
            risk_score, band = score(impact, likelihood)
            findings.append(
                Finding(
                    id=stable_id(change.id, category),
                    title=title[:300],
                    category=category,
                    status=FindingStatus.SUPPORTED_RISK
                    if all_resolved
                    else FindingStatus.HYPOTHESIS,
                    confidence="high" if all_resolved else "low",
                    description=description[:12000],
                    conditions=[
                        "Runtime import paths and bindings match the recorded static assumptions",
                        "Consumers rely on the changed behavior rather than an intentional compatibility adapter",
                    ],
                    recommended_action=f"Inspect {', '.join(consumer_names[:5])} and add or run focused contract regression tests before relying on the changed behavior.",
                    affected_symbol_ids=sorted(
                        {symbol.id, *[path.consumer_symbol_id for path in consumers]}
                    )[:100],
                    evidence_ids=list(dict.fromkeys(evidence_ids)),
                    impact_path_ids=[path.id for path in consumers[:100]],
                    impact=impact,
                    likelihood=likelihood,
                    risk_score=risk_score,
                    risk_band=band,
                    scoring_reasons=[
                        "Rubric v1: moderate potential functional impact (3)",
                        f"Rubric v1: {'possible contract incompatibility (3)' if likelihood == 3 else 'behavioral incompatibility not demonstrated (2)'}; ordinal prioritization, not a calibrated probability",
                    ],
                    verification_status="validated",
                    verification_notes=[
                        "Source provenance and static path membership validated; runtime consequence remains conditional"
                    ],
                )
            )
        relevant_ids = {
            value for value in (change.base_symbol_id, change.target_symbol_id) if value
        }
        has_changed_child = bool(relevant_ids & changed_parent_ids)
        if not relevant_ids & protected_ids and not has_changed_child:
            condition_text = branches.get(symbol.id, [])[:3]
            scenario = (
                f"Exercise both outcomes of {', '.join('`' + value + '`' for value in condition_text)}"
                if condition_text
                else f"Verify `{symbol.qualified_name}{symbol.signature}` at its changed contract boundary"
            )
            gaps[related_group(symbol)].append(
                Finding(
                    id=stable_id(change.id, "validation-gap"),
                    title=f"Validation to identify for {symbol.qualified_name}"[:300],
                    category="test-gap",
                    status=FindingStatus.HYPOTHESIS,
                    confidence="low",
                    description="No related test was identified within the analyzed static dependency scope. This does not establish that tests or runtime coverage are absent.",
                    conditions=[
                        "Relevant tests may use dynamic fixtures, external suites, or unsupported relationships"
                    ],
                    recommended_action=scenario
                    + "; inspect assertions and any indirect test helpers before adding focused regression tests.",
                    affected_symbol_ids=[symbol.id],
                    evidence_ids=change.evidence_ids,
                    verification_status="validated",
                    verification_notes=[
                        "Limited static-search result; no tests were collected or executed"
                    ],
                )
            )
    for (_, group_name), records in gaps.items():
        first = records[0]
        if len(records) > 1:
            first.id = stable_id("validation-group", *(sorted(item.id for item in records)))
            first.title = (
                f"Validation to identify for {group_name} ({len(records)} related changes)"[:300]
            )
            first.affected_symbol_ids = list(
                dict.fromkeys(value for item in records for value in item.affected_symbol_ids)
            )
            first.evidence_ids = list(
                dict.fromkeys(value for item in records for value in item.evidence_ids)
            )
            first.recommended_action = " ".join(
                dict.fromkeys(item.recommended_action for item in records)
            )[:4000]
            first.verification_notes.append(
                "Related missing-validation hypotheses grouped; no claim that other scenarios are covered"
            )
        findings.append(first)
    return sorted(
        findings,
        key=lambda item: (
            -(item.risk_score or 0),
            index[item.affected_symbol_ids[0]].path if item.affected_symbol_ids else "",
            item.title,
            item.id,
        ),
    )
