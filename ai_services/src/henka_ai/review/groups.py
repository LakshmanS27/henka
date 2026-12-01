"""Deterministic semantic change groups: production impact precedes test-only work."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from henka_contracts import AnalysisReport


def fingerprint(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def change_groups(report: AnalysisReport) -> list[dict[str, Any]]:
    symbols = {s.id: s for s in report.symbols}
    changes = {c.id: c for c in report.changed_symbols}
    buckets: dict[tuple[str, bool], list] = defaultdict(list)
    symbol_change: dict[str, str] = {}
    impact: dict[str, int] = defaultdict(int)
    for path in report.impact_paths:
        impact[path.changed_symbol_id] += max(1, 5 - path.depth)
    for change in changes.values():
        symbol = symbols.get(change.target_symbol_id or change.base_symbol_id or "")
        if symbol is None:
            continue
        buckets[(symbol.path, symbol.is_test)].append(change)
        for sid in (change.base_symbol_id, change.target_symbol_id):
            if sid:
                symbol_change[sid] = change.id
    # Within a file, prioritize observable downstream impact. Bound every group so a
    # large test fixture or module cannot consume one giant common context packet.
    chunks: list[list] = []
    for (_path, _is_test), members in sorted(buckets.items()):
        members.sort(
            key=lambda c: (
                -impact[c.target_symbol_id or c.base_symbol_id or ""],
                symbols[c.target_symbol_id or c.base_symbol_id].qualified_name,
                c.change_kind,
            )
        )
        chunks.extend([member] for member in members)
    evidence_by_symbol: dict[str, list] = defaultdict(list)
    for item in report.evidence:
        if item.symbol_id:
            evidence_by_symbol[item.symbol_id].append(item)

    # Merge only tiny, observed production call relationships. Container membership
    # does not make a whole module/class and all its methods one review packet.
    owner = {c.id: i for i, chunk in enumerate(chunks) for c in chunk}
    for edge in sorted(
        report.relationships,
        key=lambda e: (
            symbols[e.source_id].path if e.source_id in symbols else "",
            e.target_name,
            e.relation,
        ),
    ):
        if edge.relation not in {"calls", "references"}:
            continue
        left, right = symbol_change.get(edge.source_id), symbol_change.get(edge.target_id or "")
        if not left or not right or left == right:
            continue
        a, b = owner[left], owner[right]
        if a == b or not chunks[a] or not chunks[b] or len(chunks[a]) + len(chunks[b]) > 3:
            continue
        sa = symbols[chunks[a][0].target_symbol_id or chunks[a][0].base_symbol_id]
        sb = symbols[chunks[b][0].target_symbol_id or chunks[b][0].base_symbol_id]
        if (
            sa.is_test
            or sb.is_test
            or sa.kind in {"module", "class"}
            or sb.kind in {"module", "class"}
        ):
            continue
        source_size = sum(
            len(e.snippet.encode())
            for member in chunks[a] + chunks[b]
            for sid in (member.base_symbol_id, member.target_symbol_id)
            if sid
            for e in evidence_by_symbol.get(sid, [])
            if e.kind == "changed_hunk"
        )
        if not source_size or source_size > 600:
            continue
        chunks[a].extend(chunks[b])
        for change in chunks[b]:
            owner[change.id] = a
        chunks[b] = []
    result: list[dict[str, Any]] = []
    for members in chunks:
        if not members:
            continue
        members.sort(
            key=lambda c: (
                symbols[c.target_symbol_id or c.base_symbol_id].path,
                symbols[c.target_symbol_id or c.base_symbol_id].qualified_name,
            )
        )
        touched = {sid for c in members for sid in (c.base_symbol_id, c.target_symbol_id) if sid}
        paths = sorted({symbols[s].path for s in touched})
        production = any(not symbols[s].is_test for s in touched)
        consumers = {
            p.consumer_symbol_id for p in report.impact_paths if p.changed_symbol_id in touched
        }
        direct = {
            e.source_id
            for e in report.relationships
            if e.target_id in touched
            and e.source_id not in touched
            and e.relation in {"calls", "references"}
        }
        score = (
            len(consumers) * 4
            + len(direct) * 2
            + sum(c.change_kind in {"deleted", "modified"} for c in members)
        )
        semantic_key = [
            (
                symbols[c.target_symbol_id or c.base_symbol_id].path,
                symbols[c.target_symbol_id or c.base_symbol_id].qualified_name,
                c.change_kind,
            )
            for c in members
        ]
        result.append(
            {
                "id": "group-" + fingerprint(semantic_key)[:20],
                "change_ids": [c.id for c in members],
                "symbol_ids": sorted(touched),
                "paths": paths,
                "kind": "production" if production else "test",
                "priority": score,
                "container": all(symbols[s].kind in {"module", "class"} for s in touched),
                "reason": f"{len(consumers)} observed downstream consumers; {len(direct)} direct callers",
            }
        )
    # Independent changed hunks are meaningful review boundaries. Their parent
    # definition is fully reviewed only when every part receives independent review.
    expanded: list[dict[str, Any]] = []
    for group in result:
        if len(group["change_ids"]) != 1:
            expanded.append(group)
            continue
        change = changes[group["change_ids"][0]]
        before = sorted(
            [
                e
                for e in evidence_by_symbol.get(change.base_symbol_id or "", [])
                if e.kind == "changed_hunk"
            ],
            key=lambda e: e.start_line,
        )
        after = sorted(
            [
                e
                for e in evidence_by_symbol.get(change.target_symbol_id or "", [])
                if e.kind == "changed_hunk"
            ],
            key=lambda e: e.start_line,
        )
        parts = max(len(before), len(after))
        if parts <= 1:
            expanded.append(group)
            continue
        for index in range(parts):
            hunk_ids = [values[index].id for values in (before, after) if index < len(values)]
            expanded.append(
                group
                | {
                    "id": group["id"] + f"-part-{index + 1}",
                    "evidence_ids": hunk_ids,
                    "part": index + 1,
                    "parts": parts,
                }
            )
    result = expanded
    result.sort(
        key=lambda g: (
            g["kind"] != "production",
            g["container"],
            -g["priority"],
            g["paths"],
            sorted(symbols[s].qualified_name for s in g["symbol_ids"]),
            g.get("part", 0),
        )
    )
    return result


def reference_map(report: AnalysisReport) -> dict[str, str]:
    """Stable semantic references permit safe reuse across report/snapshot namespaces."""
    snapshots = {s.id: s.label for s in report.snapshots}
    result: dict[str, str] = {}
    for symbol in report.symbols:
        result[symbol.id] = "ref:symbol:" + fingerprint(
            [
                snapshots.get(symbol.snapshot_id, symbol.snapshot_id),
                symbol.path,
                symbol.qualified_name,
                symbol.kind,
                symbol.syntax_hash,
            ]
        )
    for item in report.evidence:
        result[item.id] = "ref:evidence:" + fingerprint(
            [
                snapshots.get(item.snapshot_id, item.snapshot_id),
                item.commit_sha,
                item.blob_sha,
                item.path,
                item.start_line,
                item.end_line,
                item.snippet_hash,
            ]
        )
    for edge in report.relationships:
        result[edge.id] = "ref:edge:" + fingerprint(
            [
                result.get(edge.source_id),
                result.get(edge.target_id or ""),
                edge.relation,
                str(edge.resolution),
                edge.target_name,
            ]
        )
    for path in report.impact_paths:
        result[path.id] = "ref:path:" + fingerprint(
            [
                [result.get(s) for s in path.symbol_ids],
                [result.get(e) for e in path.relationship_ids],
                str(path.resolution),
            ]
        )
    for change in report.changed_symbols:
        result[change.id] = "ref:change:" + fingerprint(
            [
                result.get(change.base_symbol_id or ""),
                result.get(change.target_symbol_id or ""),
                change.change_kind,
            ]
        )
    for test in report.tests:
        result[test.id] = "ref:test:" + fingerprint(
            [
                result.get(test.symbol_id),
                test.path,
                test.name,
                test.assertions,
                [result.get(e) for e in test.evidence_ids],
            ]
        )
    return result


def rewrite_references(value: Any, mapping: dict[str, str], *, strict: bool = False) -> Any:
    if isinstance(value, str):
        if strict and value.startswith("ref:") and value not in mapping:
            raise ValueError("Cached reference is unavailable in the current immutable report")
        return mapping.get(value, value)
    if isinstance(value, list):
        return [rewrite_references(v, mapping, strict=strict) for v in value]
    if isinstance(value, dict):
        return {k: rewrite_references(v, mapping, strict=strict) for k, v in value.items()}
    return value
