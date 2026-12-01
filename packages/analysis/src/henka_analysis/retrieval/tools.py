"""Bounded, snapshot-scoped tools. There is intentionally no shell tool."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from henka_analysis.evidence.ledger import EvidenceLedger
from henka_analysis.snapshots.git import AnalysisError, GitRepository
from henka_analysis.snapshots.working_tree import load_working_capture
from henka_contracts import AnalysisLimits, AnalysisReport, ToolResult


class RepositoryTools:
    def __init__(self, report: AnalysisReport, *, working_capture: dict[str, Any] | None = None):
        self.report = report
        self.symbols = {item.id: item for item in report.symbols}
        self.snapshots = {item.id: item for item in report.snapshots}
        self._blobs: dict[str, Any] = {}
        if working_capture is not None:
            captured = load_working_capture(working_capture)
            if (
                report.metadata.get("working_capture_hash") != captured.manifest_hash
                or report.workspace_hash != captured.target.content_hash
            ):
                raise AnalysisError("Report does not match its working capture")
            self._blobs = {
                snapshot.id: captured.base if snapshot.label == "base" else captured.target
                for snapshot in report.snapshots
            }

    def _result(
        self,
        items: list[dict[str, Any]],
        *,
        evidence_ids: list[str] | None = None,
        snapshot_id: str | None = None,
        error: str | None = None,
        truncated: bool = False,
        limitations: list[str] | None = None,
    ) -> ToolResult:
        return ToolResult(
            tool_call_id=uuid4().hex,
            snapshot_id=snapshot_id,
            items=items[:100],
            evidence_ids=evidence_ids or [],
            error=error,
            truncated=truncated or len(items) > 100,
            limitations=limitations or [],
        )

    def _snapshot(self, snapshot_id: str) -> Any:
        snapshot = self.snapshots.get(snapshot_id)
        if not snapshot:
            raise AnalysisError("unknown_snapshot")
        if snapshot_id not in self._blobs:
            if snapshot.kind == "workspace" or self.report.source_mode == "working-tree":
                raise AnalysisError("immutable_working_capture_required")
            limits = AnalysisLimits.model_validate(self.report.metadata.get("analysis_limits", {}))
            self._blobs[snapshot_id] = GitRepository(
                self.report.repository_path,
                max_files=limits.max_files,
                max_file_bytes=limits.max_file_bytes,
                max_total_bytes=limits.max_total_bytes,
                timeout=limits.timeout_seconds,
            ).snapshot(snapshot.commit_sha)
        return self._blobs[snapshot_id]

    def get_changed_files(self) -> ToolResult:
        return self._result([item.model_dump(mode="json") for item in self.report.changed_files])

    def extract_changed_symbols(self) -> ToolResult:
        return self._result([item.model_dump(mode="json") for item in self.report.changed_symbols])

    def get_diff(self) -> ToolResult:
        items = [
            item.model_dump(mode="json")
            for item in self.report.evidence
            if item.kind == "changed_definition"
        ]
        return self._result(
            items,
            evidence_ids=[item["id"] for item in items[:100]],
            limitations=["Structural old/new definition excerpts, not a full unified textual diff"],
        )

    def find_symbol(self, query: str, snapshot_id: str | None = None) -> ToolResult:
        if not query or len(query) > 200:
            return self._result([], error="invalid_query")
        matches = [
            item.model_dump(mode="json")
            for item in self.report.symbols
            if query.casefold() in item.qualified_name.casefold()
            and (snapshot_id is None or item.snapshot_id == snapshot_id)
        ]
        return self._result(matches, snapshot_id=snapshot_id)

    def get_symbol_definition(self, symbol_id: str) -> ToolResult:
        symbol = self.symbols.get(symbol_id)
        if not symbol:
            return self._result([], error="not_found")
        return self.get_file_context(
            symbol.snapshot_id, symbol.path, symbol.start_line, symbol.end_line
        )

    def get_file_context(
        self, snapshot_id: str, path: str, start_line: int = 1, end_line: int = 80
    ) -> ToolResult:
        if start_line < 1 or end_line < start_line:
            return self._result([], error="invalid_span")
        try:
            snapshot = self._snapshot(snapshot_id)
            if path not in snapshot.files:
                return self._result([], snapshot_id=snapshot_id, error="not_found_or_excluded")
            blob = snapshot.files[path]
            if start_line > max(1, len(blob.lines)):
                return self._result([], snapshot_id=snapshot_id, error="invalid_span")
            ledger = EvidenceLedger(
                {snapshot_id: (snapshot.sha, snapshot.files)},
                source_kinds={snapshot_id: snapshot.kind},
            )
            evidence_id = ledger.add(
                snapshot_id,
                path,
                start_line,
                end_line,
                "file_context",
                description="Immutable snapshot excerpt",
                reliability="observed",
            )
            item = ledger.records[evidence_id]
            if not any(existing.id == evidence_id for existing in self.report.evidence):
                self.report.evidence.append(item)
            return self._result(
                [item.model_dump(mode="json")],
                evidence_ids=[evidence_id],
                snapshot_id=snapshot_id,
                truncated=end_line > item.end_line,
            )
        except (AnalysisError, OSError) as exc:
            return self._result([], error=f"source_unavailable: {exc}")

    def find_callers(self, symbol_id: str) -> ToolResult:
        return self._edges(symbol_id, incoming=True)

    def find_dependencies(self, symbol_id: str) -> ToolResult:
        return self._edges(symbol_id, incoming=False)

    def _edges(self, symbol_id: str, *, incoming: bool) -> ToolResult:
        if symbol_id not in self.symbols:
            return self._result([], error="not_found")
        edges = [
            item
            for item in self.report.relationships
            if (item.target_id if incoming else item.source_id) == symbol_id
            and item.relation != "contains"
        ]
        return self._result(
            [item.model_dump(mode="json") for item in edges],
            evidence_ids=list(
                dict.fromkeys(value for item in edges[:100] for value in item.evidence_ids)
            ),
            snapshot_id=self.symbols[symbol_id].snapshot_id,
        )

    def trace_impact(self, symbol_id: str) -> ToolResult:
        paths = [item for item in self.report.impact_paths if item.changed_symbol_id == symbol_id]
        return self._result(
            [item.model_dump(mode="json") for item in paths],
            limitations=[
                "Only paths discovered within the original investigation limits are returned"
            ],
        )

    def find_tests(self, symbol_id: str | None = None) -> ToolResult:
        tests = [
            item
            for item in self.report.tests
            if symbol_id is None or symbol_id in item.related_symbol_ids
        ]
        return self._result(
            [item.model_dump(mode="json") for item in tests],
            evidence_ids=list(
                dict.fromkeys(value for item in tests[:100] for value in item.evidence_ids)
            ),
        )

    def read_test(self, symbol_id: str) -> ToolResult:
        if symbol_id not in self.symbols or not self.symbols[symbol_id].is_test:
            return self._result([], error="not_found")
        return self.get_symbol_definition(symbol_id)

    def search_repository(
        self, query: str, snapshot_id: str | None = None, limit: int = 30
    ) -> ToolResult:
        if not query or len(query) > 200 or not 1 <= limit <= 100:
            return self._result([], error="invalid_query_or_limit")
        snapshot_id = snapshot_id or next(
            item.id for item in self.report.snapshots if item.label == "target"
        )
        try:
            snapshot = self._snapshot(snapshot_id)
            matches: list[dict[str, Any]] = []
            evidence_ids: list[str] = []
            folded = query.casefold()
            for path, blob in sorted(snapshot.files.items()):
                for line_number, line in enumerate(blob.lines, 1):
                    if folded in line.casefold():
                        if len(matches) >= limit:
                            return self._result(
                                matches,
                                evidence_ids=evidence_ids,
                                snapshot_id=snapshot_id,
                                truncated=True,
                            )
                        context = self.get_file_context(snapshot_id, path, line_number, line_number)
                        matches.extend(context.items)
                        evidence_ids.extend(context.evidence_ids)
            return self._result(
                matches,
                evidence_ids=evidence_ids,
                snapshot_id=snapshot_id,
                limitations=["Literal lexical matches; a match is not a confirmed dependency"],
            )
        except (AnalysisError, OSError) as exc:
            return self._result([], error=f"source_unavailable: {exc}")

    def get_coverage(self) -> ToolResult:
        return self._result(
            [],
            error="unsupported",
            limitations=[
                "No matching executed coverage artifact was supplied; static test relationships are not measured coverage"
            ],
        )

    def semantic_search(self, query: str) -> ToolResult:
        return self._result(
            [],
            error="unsupported",
            limitations=[
                "Semantic retrieval is disabled until a configured embedding index is available"
            ],
        )

    def get_git_history(self) -> ToolResult:
        return self._result(
            [
                {
                    "base_sha": self.report.base_sha,
                    "target_sha": self.report.target_sha,
                    "effective_base_sha": self.report.effective_base_sha,
                }
            ],
            limitations=[
                "Only the pinned comparison commits are included; broader history retrieval is not enabled"
            ],
        )

    def run_targeted_tests(self) -> ToolResult:
        return self._result(
            [],
            error="execution_disabled",
            limitations=["Repository execution requires the separately configured sandbox runner"],
        )
