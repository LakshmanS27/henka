"""The deterministic investigation use case, shared by CLI and background workers."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from henka_contracts import AnalysisMode, AnalysisReport, AnalysisRequest, Scope, Snapshot, Symbol

from henka_analysis.changes.groups import change_groups
from henka_analysis.changes.mapper import map_changes
from henka_analysis.evidence.ledger import EvidenceLedger
from henka_analysis.graph.impact import trace_impact
from henka_analysis.parsing.cache import ParseCache
from henka_analysis.parsing.parser import ParsedFile, fact_count, parse_snapshot, rebase_parsed
from henka_analysis.resolution.resolver import CallResolver
from henka_analysis.scoring.rules import create_findings
from henka_analysis.snapshots.git import AnalysisError, GitRepository, stable_id
from henka_analysis.snapshots.working_tree import capture_working_tree, load_working_capture
from henka_analysis.test_mapping.mapper import map_tests


def analyze(
    request: AnalysisRequest,
    progress: Callable[[str], None] | None = None,
    *,
    working_capture: dict[str, Any] | None = None,
    parse_cache: ParseCache | str | Path | None = None,
) -> AnalysisReport:
    """Investigate two committed Python snapshots, with no LLM or source execution.

    ``progress`` runs between bounded stages and may raise to cancel the operation.
    AI strategies compose this result; they do not alter parsing or graph facts.
    """
    started = time.monotonic()
    deadline = started + request.limits.timeout_seconds

    def stage(name: str) -> None:
        if progress:
            progress(name)
        if time.monotonic() >= deadline:
            raise AnalysisError("Investigation exceeded its configured deadline")

    stage("resolving")
    repo: GitRepository | None = None
    if request.source_mode == "working-tree":
        working_capture = (
            working_capture if working_capture is not None else capture_working_tree(request)
        )
        captured = load_working_capture(working_capture, request)
        repository_path = captured.repository_path
        base_sha, target_sha, effective_base = (
            captured.base_sha,
            captured.head_sha,
            captured.effective_base_sha,
        )
        raw_changes, base, target = captured.changes, captured.base, captured.target
    else:
        if working_capture is not None or request.untracked_paths:
            raise AnalysisError(
                "Workspace capture and untracked selection require working-tree source mode"
            )
        repo = GitRepository(
            request.repo,
            max_files=request.limits.max_files,
            max_file_bytes=request.limits.max_file_bytes,
            max_total_bytes=request.limits.max_total_bytes,
            timeout=request.limits.timeout_seconds,
        )
        repository_path = str(repo.path)
        base_sha, target_sha = repo.resolve(request.base), repo.resolve(request.target)
        effective_base = (
            repo.merge_base(base_sha, target_sha)
            if request.comparison == "merge-base"
            else base_sha
        )
        raw_changes = repo.changed_files(effective_base, target_sha)
        priority_paths = {item[key] for item in raw_changes for key in ("path", "old_path")}
        base = repo.snapshot(effective_base, priority_paths=priority_paths)
        target = (
            base
            if effective_base == target_sha
            else repo.snapshot(target_sha, priority_paths=priority_paths)
        )
    stage("indexing")
    priority_paths = {item[key] for item in raw_changes for key in ("path", "old_path")}
    snapshot_ids = {
        "base": stable_id(repository_path, effective_base, "base"),
        "target": stable_id(repository_path, target.content_hash or target_sha, "target"),
    }
    ledger = EvidenceLedger(
        {
            snapshot_ids["base"]: (effective_base, base.files),
            snapshot_ids["target"]: (target_sha, target.files),
        },
        source_kinds={snapshot_ids["base"]: "git", snapshot_ids["target"]: target.kind},
    )
    parsed_by_label: dict[str, list[ParsedFile]] = {}
    worker_errors: list[str] = []
    syntax_cache: dict[tuple[str, str], ParsedFile] = {}
    syntax_cache_hits = 0
    cache_warnings = []
    if isinstance(parse_cache, (str, Path)) and Path(
        parse_cache
    ).expanduser().resolve().is_relative_to(Path(repository_path)):
        persistent = None
        cache_warnings.append(
            "Parsing cache inside an analyzed repository is disabled before any directory creation"
        )
    else:
        persistent = (
            parse_cache
            if isinstance(parse_cache, ParseCache)
            else ParseCache(parse_cache)
            if parse_cache is not None
            else None
        )
    if persistent is not None and persistent.directory.resolve().is_relative_to(
        Path(repository_path)
    ):
        persistent.enabled = False
        persistent.warnings.append("Parsing cache inside an analyzed repository is disabled")
    parser_metrics: dict[str, dict[str, int]] = {}
    for number, (label, snapshot) in enumerate((("base", base), ("target", target))):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            worker_errors.append(f"{label}: analysis deadline exceeded before parsing")
            parsed_by_label[label] = []
            continue
        reusable = []
        fresh_blobs = []
        for path, blob in sorted(
            snapshot.files.items(), key=lambda item: (item[0] not in priority_paths, item[0])
        ):
            key = (path, blob.sha)
            if key in syntax_cache:
                reusable.append(rebase_parsed(syntax_cache[key], snapshot_ids[label]))
                syntax_cache_hits += 1
            else:
                fresh_blobs.append(blob)
        parser_metrics[label] = {}
        fresh, diagnostics = parse_snapshot(
            fresh_blobs,
            snapshot_ids[label],
            request.source_roots,
            timeout=min(60, remaining / (2 - number)),
            cache=persistent,
            metrics=parser_metrics[label],
        )
        for item in fresh:
            syntax_cache[(item.path, snapshot.files[item.path].sha)] = item
        parsed = []
        snapshot_facts = 0
        for item in sorted(
            [*reusable, *fresh], key=lambda item: (item.path not in priority_paths, item.path)
        ):
            count = fact_count(item)
            if snapshot_facts + count > 500_000:
                diagnostics.append(
                    f"Global snapshot structural fact limit reached at {item.path}; correspondence for remaining files is unknown"
                )
                break
            snapshot_facts += count
            parsed.append(item)
        parser_metrics[label]["snapshot_facts"] = snapshot_facts
        parser_metrics[label]["reused_files"] = len(reusable)
        parsed_by_label[label] = parsed
        worker_errors.extend(f"{label}: {message}" for message in diagnostics)
    all_parsed = [*parsed_by_label["base"], *parsed_by_label["target"]]
    base_symbols = [Symbol(**symbol) for file in parsed_by_label["base"] for symbol in file.symbols]
    target_symbols = [
        Symbol(**symbol) for file in parsed_by_label["target"] for symbol in file.symbols
    ]
    symbols = sorted(
        [*base_symbols, *target_symbols],
        key=lambda item: (item.snapshot_id, item.path, item.start_line, item.id),
    )
    incomplete_changes: list[dict[str, Any]] = []
    # Reserve evidence for actual changes before indexing unrelated call sites.
    file_changes, changed_symbols = map_changes(
        raw_changes,
        base,
        target,
        base_symbols,
        target_symbols,
        ledger,
        incomplete=incomplete_changes,
    )
    relationships = []
    for label, label_symbols in (("base", base_symbols), ("target", target_symbols)):
        relationships.extend(CallResolver(parsed_by_label[label], label_symbols, ledger).resolve())
    for raw in raw_changes:
        for label, path, parsed in (
            ("base", raw["old_path"], parsed_by_label["base"]),
            ("target", raw["path"], parsed_by_label["target"]),
        ):
            if (
                (raw["status"].startswith("A") and label == "base")
                or (raw["status"].startswith("D") and label == "target")
                or not path.endswith(".py")
            ):
                continue
            if not any(file.path == path and file.symbols for file in parsed):
                incomplete_changes.append(
                    {
                        "path": path,
                        "snapshot": label,
                        "stage": "parsing",
                        "reason": "Definition correspondence is unknown because this changed side was excluded or unparsed",
                    }
                )
    skipped = sorted(
        {
            f"{label}:{item['path']}: {item['reason']}"
            for label, snap in (("base", base), ("target", target))
            for item in snap.skipped
        }
    )
    diagnostics = sorted({message for file in all_parsed for message in file.diagnostics})
    scope = Scope(
        analyzed_files=len({file.path for file in all_parsed if file.symbols}),
        skipped_files=skipped,
        parse_errors=[message for message in diagnostics if "parse error" in message]
        + worker_errors,
        unresolved_calls=sum(
            edge.relation == "calls" and edge.resolution == "unresolved" for edge in relationships
        ),
        candidate_calls=sum(
            edge.relation == "calls" and edge.resolution == "candidate" for edge in relationships
        ),
        truncated=bool(worker_errors or any("limit" in item for item in skipped)),
        stop_reasons=[
            *worker_errors,
            *(["repository file/byte limits"] if any("limit" in item for item in skipped) else []),
        ],
    )
    if incomplete_changes:
        scope.truncated = True
        scope.stop_reasons.append(
            "Some changed source or correspondence is incomplete; inspect incomplete_changes metadata"
        )
    if progress:
        progress("tracing")
    paths = trace_impact(symbols, relationships, changed_symbols, request.limits, scope)
    tests = map_tests(symbols, paths, changed_symbols, all_parsed, ledger)
    findings = create_findings(changed_symbols, symbols, paths, relationships, tests, all_parsed)
    if ledger.truncated:
        scope.truncated = True
        scope.stop_reasons.append("evidence ledger byte limit; uncitable results omitted")
    symbol_index = {symbol.id: symbol for symbol in symbols}
    connected_consumers = {
        (
            symbol_index[path.consumer_symbol_id].path,
            symbol_index[path.consumer_symbol_id].qualified_name,
        )
        for path in paths
        if symbol_index[path.consumer_symbol_id].kind != "module"
        or symbol_index[path.changed_symbol_id].kind == "module"
    }
    related_test_count = len({(test.path, test.name) for test in tests})
    label_snapshots = [
        Snapshot(
            id=snapshot_ids[label],
            commit_sha=snap.sha,
            tree_sha=snap.tree_sha,
            label="base" if label == "base" else "target",
            file_count=snap.total_files,
            parsed_count=sum(bool(file.symbols) for file in parsed_by_label[label]),
            skipped_files=[f"{item['path']}: {item['reason']}" for item in snap.skipped],
            kind=snap.kind,
            content_hash=snap.content_hash,
            base_commit_sha=snap.sha if snap.kind == "workspace" else None,
        )
        for label, snap in (("base", base), ("target", target))
    ]
    config_json = request.model_dump_json(exclude={"repo", "base", "target", "mode"})
    config_hash = hashlib.sha256(config_json.encode()).hexdigest()
    limitations = [
        "Python syntax analysis is not a complete runtime call graph; static resolution assumes no monkey patching or import-path overrides.",
        "Tests were statically inspected only; no repository modules, tests, plugins, or dependency installers were executed.",
        "Dynamic dispatch, reflection, decorators, framework wiring, external repositories, and unsupported source are incomplete.",
        "Risk scores use a provisional ordinal rubric, not calibrated failure probabilities.",
        *diagnostics,
    ]
    if any(
        not (change.new_path or change.old_path or "").endswith(".py") for change in file_changes
    ):
        limitations.append(
            "Non-Python changed files are listed but their behavioral dependencies are not analyzed."
        )
    if scope.truncated:
        limitations.append(
            "Investigation scope was truncated; additional consumers may exist beyond the recorded frontier."
        )
    recommendations = list(dict.fromkeys(finding.recommended_action for finding in findings))[:100]
    if changed_symbols and not recommendations:
        recommendations = [
            "Inspect changed definitions and the identified related test assertions; run focused validation in an isolated environment."
        ]
    return AnalysisReport(
        id=stable_id(
            repository_path, effective_base, target.content_hash or target_sha, config_hash
        ),
        repository_path=repository_path,
        base_ref=request.base,
        target_ref="Working changes" if request.source_mode == "working-tree" else request.target,
        base_sha=base_sha,
        target_sha=target_sha,
        effective_base_sha=effective_base,
        comparison=request.comparison,
        mode=AnalysisMode.DETERMINISTIC,
        source_mode=request.source_mode,
        workspace_hash=target.content_hash,
        summary=f"{len(file_changes)} changed file(s), {len(changed_symbols)} structural definition change(s), {len(connected_consumers)} connected consumer(s), and {len(findings)} finding(s) within the analyzed scope.",
        snapshots=label_snapshots,
        changed_files=file_changes,
        changed_symbols=changed_symbols,
        symbols=symbols,
        relationships=relationships,
        impact_paths=paths,
        evidence=sorted(ledger.records.values(), key=lambda item: item.id),
        tests=tests,
        findings=findings,
        limitations=limitations,
        recommendations=recommendations,
        scope=scope,
        metadata={
            "duration_seconds": round(time.monotonic() - started, 4),
            "configuration_hash": config_hash,
            "analysis_limits": request.limits.model_dump(),
            "git_calls": repo.git_calls if repo is not None else 0,
            "working_capture_hash": working_capture.get("manifest_hash")
            if working_capture
            else None,
            "parser_metrics": parser_metrics,
            "parse_cache": {
                "enabled": persistent.enabled,
                "hits": sum(value.get("cache_hits", 0) for value in parser_metrics.values()),
                "warnings": [*cache_warnings, *persistent.warnings],
            }
            if persistent is not None
            else {"enabled": False, "hits": 0, "warnings": cache_warnings},
            "incomplete_changes": incomplete_changes,
            "change_groups": change_groups(changed_symbols, symbols, paths, incomplete_changes),
            "syntax_cache_hits": syntax_cache_hits,
            "evidence_bytes": ledger.total_bytes,
            "logical_consumer_count": len(connected_consumers),
            "related_test_count": related_test_count,
            "parser": "python-ast",
            "parser_runtime": "3.12-compatible syntax; actual runtime recorded below",
            "python_version": __import__("platform").python_version(),
            "test_execution": "not-run",
            "line_counts_scope": "parsed Python blobs only",
            "scoring_rubric": "v1-ordinal",
            "completed_at": datetime.now(UTC).isoformat(),
        },
    )
