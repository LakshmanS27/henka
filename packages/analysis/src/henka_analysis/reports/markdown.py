"""Render the canonical report model; no independent presentation-only findings."""

from __future__ import annotations

import html
import re

from henka_contracts import AnalysisReport


def _text(value: object) -> str:
    """Render untrusted content as text, never Markdown or raw HTML syntax."""
    escaped = html.escape(str(value), quote=False).replace("\x00", "\ufffd")
    return re.sub(r"([\\`*_{}\[\]()#+.!|~=\->])", r"\\\1", escaped)


def _flat(value: object) -> str:
    return re.sub(r"[\r\n\t\u2028\u2029]+", " ", str(value)).replace("\x00", "\ufffd")


def _inline(value: str) -> str:
    return _text(_flat(value))


def _code(value: object, *, table: bool = False) -> str:
    """Use a fence longer than every source backtick run (CommonMark code span).

    Code spans escape HTML when rendered. Table pipes need additional escaping
    before GFM splits cells, including source backslashes immediately before them.
    """
    literal = _flat(value)
    if table:
        literal = literal.replace("\\", "\\\\").replace("|", "\\|")
    fence = "`" * (max((len(run) for run in re.findall(r"`+", literal)), default=0) + 1)
    if literal.startswith(("`", " ")) or literal.endswith(("`", " ")):
        literal = f" {literal} "
    return f"{fence}{literal}{fence}"


def render_markdown(report: AnalysisReport) -> str:
    symbol_index = {symbol.id: symbol for symbol in report.symbols}
    evidence = {item.id: item for item in report.evidence}
    target_context = (
        f"Working snapshot: {_code(report.workspace_hash)} · HEAD anchor: {_code(report.target_sha)}"
        if report.source_mode == "working-tree"
        else f"Target: {_code(report.target_sha)}"
    )
    lines = [
        "# HENKA Change Impact Report",
        "",
        f"Repository: {_code(report.repository_path)}",
        f"Base: {_code(report.effective_base_sha)} · {target_context} · Comparison: {_text(report.comparison)}",
        f"Mode: {_text(report.mode)} · Schema: {_text(report.schema_version)} · Analyzer: {_text(report.analyzer_version)}",
        "",
        _text(report.summary),
        "",
        "No findings is not a guarantee of safety. Results are limited to the declared analysis scope.",
        "",
        "## Changed definitions",
        "",
        "| Definition | Change | Evidence |",
        "| --- | --- | --- |",
    ]
    for change in report.changed_symbols:
        symbol_id = change.target_symbol_id or change.base_symbol_id
        if symbol_id is None or symbol_id not in symbol_index:
            continue
        symbol = symbol_index[symbol_id]
        lines.append(
            f"| {_code(f'{symbol.path}:{symbol.start_line} {symbol.qualified_name}', table=True)} | {_text(change.change_kind)}: {_inline(change.reason)} | {', '.join(_code(value, table=True) for value in change.evidence_ids)} |"
        )
    if not report.changed_symbols:
        lines.append("| No structural Python definition changes identified | — | — |")
    lines.extend(["", "## Impact paths", ""])
    snapshots = {item.id: item.label for item in report.snapshots}
    for path in report.impact_paths[:200]:
        names = " ← ".join(
            _code(f"{symbol_index[symbol_id].path}:{symbol_index[symbol_id].qualified_name}")
            for symbol_id in path.symbol_ids
        )
        lines.append(
            f"- {_inline(snapshots.get(path.snapshot_id, path.snapshot_id))}: {names} ({_text(path.resolution)}; path {_code(path.id)})"
        )
    if not report.impact_paths:
        lines.append("No connected consumers were identified within the analyzed static scope.")
    lines.extend(["", "## Findings", ""])
    for finding in report.findings:
        lines.extend(
            [
                f"### {_inline(finding.title)}",
                "",
                f"Status: **{_text(finding.status)}** · Evidence strength: {_text(finding.confidence)} · Risk: {_text(finding.risk_band)}"
                + (
                    f" ({finding.impact} × {finding.likelihood} = {finding.risk_score})"
                    if finding.risk_score
                    else " (unscored)"
                ),
                "",
                _text(finding.description),
                "",
                f"Action: {_text(finding.recommended_action)}",
            ]
        )
        if finding.conditions:
            lines.extend(
                ["", "Conditions:", "", *[f"- {_text(value)}" for value in finding.conditions]]
            )
        lines.extend(["", "Evidence:", ""])
        for evidence_id in finding.evidence_ids:
            item = evidence.get(evidence_id)
            if item:
                source_context = (
                    f"workspace {_code(report.workspace_hash)} (HEAD anchor {_code(item.commit_sha)})"
                    if item.source_kind == "workspace"
                    else _code(item.commit_sha)
                )
                lines.append(
                    f"- {_code(f'{item.path}:{item.start_line}–{item.end_line}')} at {source_context} — {_text(item.description)} ({_code(item.id)})"
                )
        lines.extend(
            [
                "",
                f"Verification: {_text(finding.verification_status)}. {_text('; '.join(finding.verification_notes))}",
                "",
            ]
        )
    if not report.findings:
        lines.append("No findings identified within scope.")
    lines.extend(["", "## Related tests", ""])
    for test in report.tests:
        lines.append(
            f"- {_code(f'{test.path}:{test.name}')} — **{_text(test.status)}**, {_text(test.relation_method)}; tests were not executed by static analysis."
        )
        lines.extend(f"  - Assertion: {_code(assertion)}" for assertion in test.assertions)
        lines.extend(
            f"  - Recommended: {_text(scenario)}" for scenario in test.recommended_scenarios
        )
    if not report.tests:
        lines.append("No related tests identified within the analyzed scope; coverage is unknown.")
    lines.extend(
        [
            "",
            "## Recommended validation",
            "",
            *[f"- {_text(item)}" for item in report.recommendations],
        ]
    )
    lines.extend(
        [
            "",
            "## Scope and limitations",
            "",
            f"Analyzed files: {report.scope.analyzed_files}; unresolved calls: {report.scope.unresolved_calls}; candidate calls: {report.scope.candidate_calls}; truncated: {report.scope.truncated}.",
            "",
            *[f"- {_text(value)}" for value in report.limitations],
            *[f"- Skipped: {_text(value)}" for value in report.scope.skipped_files],
            *[f"- Parse diagnostic: {_text(value)}" for value in report.scope.parse_errors],
            *[f"- Stop reason: {_text(value)}" for value in report.scope.stop_reasons],
            "",
            "## Investigation metadata",
            "",
            f"Report {_code(report.id)} · Configuration {_code(report.metadata.get('configuration_hash', 'unknown'))} · Duration {_text(report.metadata.get('duration_seconds', 'unknown'))}s.",
        ]
    )
    if report.usage:
        lines.extend(
            [
                "",
                *[
                    f"- {_inline(usage.role)}: {_inline(usage.provider)}/{_inline(usage.model)}; input={usage.input_tokens}, output={usage.output_tokens}, estimated USD={usage.estimated_cost_usd}; {_inline(usage.status)}"
                    for usage in report.usage
                ],
            ]
        )
    return "\n".join(lines).rstrip() + "\n"
