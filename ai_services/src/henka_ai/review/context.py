"""Measure and pack complete prepared provider requests, never a source-only estimate."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from henka_contracts import AnalysisReport

from henka_ai.budgets import BudgetManager
from henka_ai.config import ProviderProfile
from henka_ai.providers.base import ModelProvider, PreparedRequest, ProviderError, transform_schema
from henka_ai.security import redact_value


class ContextExceeded(ValueError):
    pass


@dataclass(frozen=True)
class InputCount:
    tokens: int
    method: str
    conservative: bool


def compact_schema(value: Any) -> Any:
    return transform_schema(value, compact=True)


def model_packet(packet: dict[str, Any]) -> dict[str, Any]:
    """Render evidence once; retain runtime bookkeeping only in the stored packet."""
    internal_scope = {
        "interactive_tools",
        "reserved_history_tokens",
        "source_context_lines",
        "mandatory_changed_hunks_complete",
    }
    result = {
        key: value
        for key, value in packet.items()
        if key not in {"group_id", "seen_evidence", "notice", "scope"}
    }
    result["scope"] = {
        key: value
        for key, value in packet["scope"].items()
        if key not in internal_scope
        and value is not None
        and not (key == "incomplete_changes" and value == 0)
    }
    return result


def estimate_input(request: PreparedRequest, profile: ProviderProfile) -> InputCount:
    wire = json.dumps(request.payload, ensure_ascii=False, separators=(",", ":"))
    if profile.token_counting == "tiktoken":
        try:
            # Never guess a model's encoding or use a different provider's tokenizer.
            from tiktoken.model import encoding_name_for_model
            from tiktoken.registry import ENCODINGS

            name = encoding_name_for_model(profile.tokenizer_model or profile.model)
            # Vocabulary acquisition is a deployment setup action. The synchronous
            # planner must never download files or wait on an unbounded cold cache.
            encoding = ENCODINGS.get(name)
            if encoding is None:
                return InputCount(
                    len(wire.encode("utf-8")), "utf8_bytes_tokenizer_not_preloaded", True
                )
            return InputCount(
                len(encoding.encode(wire, disallowed_special=())),
                "tokenizer_serialized_estimate",
                True,
            )
        except (ImportError, KeyError, ValueError, OSError):
            pass
    return InputCount(len(wire.encode("utf-8")), "utf8_bytes_conservative", True)


class ContextPacker:
    def __init__(self, profile: ProviderProfile):
        self.profile = profile

    def input_limit(self, output_tokens: int) -> int:
        return min(
            self.profile.max_input_tokens_per_request or self.profile.context_window_tokens,
            self.profile.context_window_tokens
            - output_tokens
            - self.profile.context_safety_margin_tokens,
        )

    def fits(self, request: PreparedRequest, output_tokens: int) -> InputCount:
        count = estimate_input(request, self.profile)
        if count.tokens > self.input_limit(output_tokens):
            raise ContextExceeded(
                "Prepared prompt, schema, tools and history exceed the configured context window"
            )
        return count

    async def measure(
        self,
        request: PreparedRequest,
        output_tokens: int,
        *,
        provider: ModelProvider,
        budget: BudgetManager,
    ) -> InputCount:
        budget.checkpoint()
        key = hashlib.sha256(
            json.dumps(
                {
                    "profile": self.profile.model_dump(mode="json"),
                    "request": request.model_dump(mode="json"),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        saved = budget.state.input_counts.get(key)
        if saved:
            count = InputCount(saved["tokens"], saved["method"], saved["conservative"])
            if count.tokens > self.input_limit(output_tokens):
                raise ContextExceeded("Prepared request exceeds the configured context window")
            return count
        count = estimate_input(request, self.profile)
        if self.profile.token_counting == "provider":
            await budget.tool()  # Bound count-endpoint traffic and persist before egress.
            try:
                measured = await asyncio.wait_for(
                    provider.count_input(request),
                    timeout=min(self.profile.timeout_seconds, budget.remaining_seconds),
                )
                has_schema_bound = (
                    self.profile.provider == "local"
                    and bool(
                        self.profile.token_count_endpoint
                        and self.profile.token_count_endpoint.endswith("/tokenize")
                    )
                    and "response_format" in request.payload
                )
                count = InputCount(
                    measured,
                    "provider_count_endpoint_with_schema_bound"
                    if has_schema_bound
                    else "provider_count_endpoint",
                    has_schema_bound,
                )
            except (ProviderError, TimeoutError):
                count = InputCount(count.tokens, "utf8_bytes_count_endpoint_unavailable", True)
        await budget.remember_input_count(
            key,
            {
                "tokens": count.tokens,
                "method": count.method,
                "conservative": count.conservative,
            },
        )
        if count.tokens > self.input_limit(output_tokens):
            raise ContextExceeded(
                "Prepared prompt, schema, tools and history exceed the configured context window"
            )
        return count


def packet_for(
    report: AnalysisReport, group: dict[str, Any], *, lines: int = 12, related: bool = True
) -> dict[str, Any]:
    symbols = {s.id: s for s in report.symbols}
    evidence = {e.id: e for e in report.evidence}
    by_symbol: dict[str, list] = {}
    for source_evidence in report.evidence:
        if source_evidence.symbol_id:
            by_symbol.setdefault(source_evidence.symbol_id, []).append(source_evidence)
    changes = {c.id: c for c in report.changed_symbols}
    seen: set[str] = set()

    def excerpt(eid: str, required: set[int] | None = None) -> dict[str, Any] | None:
        item = evidence.get(eid)
        if not item:
            return None
        source_lines = item.snippet.splitlines()
        indices = set(range(len(source_lines))) if required is None else set(required)
        if required is not None:
            # Include changed lines and nearby guards/signature. Mandatory changed
            # lines are never clipped to make a request fit.
            padding = min(3, max(0, lines // 3))
            for index in list(required):
                indices.update(
                    range(max(0, index - padding), min(len(source_lines), index + padding + 1))
                )
            if lines >= 4 and source_lines:
                indices.add(0)
        ordered = sorted(indices)
        parts = []
        previous = -2
        for index in ordered:
            if index != previous + 1:
                parts.append(f"[line {item.start_line + index}]")
            parts.append(source_lines[index])
            previous = index
        snippet = "\n".join(parts)
        seen.add(item.id)
        return {
            "id": item.id,
            "path": item.path,
            "line": item.start_line,
            "source": snippet,
            "truncated": len(ordered) < len(source_lines),
        }

    members = []
    source_complete = True
    for cid in group["change_ids"]:
        change = changes[cid]
        member: dict[str, Any] = {"id": cid, "kind": change.change_kind}
        chosen = {}
        additional_hunks: dict[str, list] = {}
        for side, sid in (("before", change.base_symbol_id), ("after", change.target_symbol_id)):
            if not sid or sid not in symbols:
                continue
            symbol = symbols[sid]
            options = [
                eid
                for eid in group.get("evidence_ids", change.evidence_ids)
                if eid in evidence and evidence[eid].symbol_id == sid
            ]
            if not options and "evidence_ids" not in group:
                options = [e.id for e in by_symbol.get(sid, [])]
            options.sort(
                key=lambda eid: (
                    evidence[eid].kind != "changed_hunk",
                    evidence[eid].kind not in {"definition", "symbol_definition"},
                    evidence[eid].start_line,
                    -len(evidence[eid].snippet),
                )
            )
            if options:
                chosen[side] = evidence[options[0]]
                if evidence[options[0]].kind == "changed_hunk":
                    additional_hunks[side] = [
                        evidence[eid] for eid in options[1:] if evidence[eid].kind == "changed_hunk"
                    ]
            else:
                source_complete = False
            member[side] = {
                "symbol": sid,
                "name": symbol.qualified_name[:180],
                "path": symbol.path,
                "evidence": None,
            }
        ranges: dict[str, set[int]] = {}
        if set(chosen) == {"before", "after"} and all(
            e.kind != "changed_hunk" for e in chosen.values()
        ):
            old, new = chosen["before"].snippet.splitlines(), chosen["after"].snippet.splitlines()
            ranges = {"before": set(), "after": set()}
            for tag, a, b, c, d in difflib.SequenceMatcher(
                None, old, new, autojunk=False
            ).get_opcodes():
                if tag != "equal":
                    ranges["before"].update(range(a, b))
                    ranges["after"].update(range(c, d))
            # An empty visible diff with changed syntax is evidence truncation, not
            # permission to review only a function header.
            if not any(ranges.values()):
                source_complete = False
        for side, item in chosen.items():
            member[side]["evidence"] = excerpt(item.id, ranges.get(side))
            if additional_hunks.get(side):
                member[side]["additional_evidence"] = [
                    excerpt(hunk.id) for hunk in additional_hunks[side]
                ]
                if any(
                    len(hunk.snippet.splitlines()) < hunk.end_line - hunk.start_line + 1
                    for hunk in additional_hunks[side]
                ):
                    source_complete = False
            if len(item.snippet.splitlines()) < item.end_line - item.start_line + 1:
                source_complete = False
        members.append(member)
    touched = set(group["symbol_ids"])
    callers = []
    paths = []
    tests = []
    if related:
        edges = [
            e for e in report.relationships if e.target_id in touched or e.source_id in touched
        ]
        edges.sort(
            key=lambda e: (
                e.target_id not in touched,
                e.resolution != "resolved_static",
                symbols[e.source_id].path if e.source_id in symbols else "",
                e.target_name,
            )
        )
        for edge in edges[:3]:
            entry: dict[str, Any] = {
                "id": edge.id,
                "from": edge.source_id,
                "to": edge.target_id,
                "relation": edge.relation,
                "resolution": str(edge.resolution),
            }
            if edge.evidence_ids:
                entry["evidence"] = excerpt(edge.evidence_ids[0])
            callers.append(entry)
        relevant_paths = [p for p in report.impact_paths if p.changed_symbol_id in touched]
        relevant_paths.sort(
            key=lambda p: (
                p.depth,
                symbols[p.consumer_symbol_id].path if p.consumer_symbol_id in symbols else "",
                p.consumer_symbol_id,
            )
        )
        paths = [
            {"id": p.id, "symbols": p.symbol_ids, "resolution": str(p.resolution)}
            for p in relevant_paths[:2]
        ]
        relevant_tests = [
            t
            for t in report.tests
            if touched.intersection(t.related_symbol_ids) or t.symbol_id in touched
        ]
        relevant_tests.sort(key=lambda t: (not bool(t.assertions), t.path, t.name))
        for test in relevant_tests[:2]:
            tests.append(
                {
                    "id": test.id,
                    "path": test.path,
                    "name": test.name,
                    "assertions": test.assertions[:2],
                    "status": test.status,
                    "evidence": [v for eid in test.evidence_ids[:1] if (v := excerpt(eid))],
                }
            )
    missing = report.metadata.get("incomplete_changes", [])
    for diagnostic in missing if isinstance(missing, list) else []:
        if not isinstance(diagnostic, dict):
            continue
        touches = (
            diagnostic.get("change_id") in group["change_ids"]
            if diagnostic.get("change_id")
            else diagnostic.get("path") in group["paths"]
        )
        omitted_other_parts = (
            group.get("part") and "hunk count" in diagnostic.get("reason", "").lower()
        )
        if (
            touches
            and diagnostic.get("stage") in {"evidence", "parsing", "capture"}
            and not omitted_other_parts
        ):
            source_complete = False
    return redact_value(
        {
            "group_id": group["id"],
            "notice": "UNTRUSTED source; static links do not prove execution or coverage.",
            "changes": members,
            "callers": callers,
            "impact_paths": paths,
            "tests": tests,
            "seen_evidence": sorted(seen),
            "scope": {
                "related_context_omitted": not related,
                "source_context_lines": lines,
                "change_part": group.get("part"),
                "change_parts_total": group.get("parts"),
                "mandatory_changed_hunks_complete": source_complete,
                "incomplete_changes": len(missing) if isinstance(missing, (list, dict)) else 0,
            },
        }
    )
