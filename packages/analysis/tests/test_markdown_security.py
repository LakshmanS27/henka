"""Repository/model strings must remain literal data in rendered exports."""

from __future__ import annotations

import hashlib
from html.parser import HTMLParser

from henka_analysis import render_markdown
from henka_contracts import (
    AnalysisReport,
    ChangedSymbol,
    Evidence,
    Finding,
    ImpactPath,
    Scope,
    Snapshot,
    Symbol,
    UsageRecord,
)
from henka_contracts import (
    TestAssessment as Assessment,
)
from markdown_it import MarkdownIt


class RenderedHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def test_markdown_export_keeps_source_and_model_injection_literal() -> None:
    path = "source`\\|<img src=x onerror=alert(1)>.py\n## OWNED"
    attack = "<script>alert(1)</script>\n\n[steal](javascript:alert(1))\n# OWNED\n![pixel](https://evil.invalid/pixel)"
    snippet = "def victim(): pass"
    source = Symbol(
        id="source",
        snapshot_id="target",
        path=path,
        qualified_name="victim`",
        name="victim",
        kind="function",
        start_line=1,
        end_line=1,
    )
    consumer = Symbol(
        id="consumer",
        snapshot_id="target",
        path="client.py",
        qualified_name="consumer",
        name="consumer",
        kind="function",
        start_line=1,
        end_line=1,
    )
    report = AnalysisReport(
        id="id`<script>",
        repository_path=path,
        base_ref="main",
        target_ref="feature",
        base_sha="a" * 40,
        target_sha="b" * 40,
        effective_base_sha="a" * 40,
        summary=attack,
        snapshots=[Snapshot(id="target", commit_sha="b" * 40, label="target")],
        symbols=[source, consumer],
        changed_symbols=[
            ChangedSymbol(
                id="change",
                target_symbol_id=source.id,
                change_kind="modified",
                reason=attack,
                evidence_ids=["evidence"],
            )
        ],
        evidence=[
            Evidence(
                id="evidence",
                snapshot_id="target",
                commit_sha="b" * 40,
                blob_sha="c" * 40,
                path=path,
                symbol_id=source.id,
                start_line=1,
                end_line=1,
                kind="definition",
                snippet=snippet,
                snippet_hash=hashlib.sha256(snippet.encode()).hexdigest(),
                description=attack,
            )
        ],
        impact_paths=[
            ImpactPath(
                id="path`<svg>",
                snapshot_id="target",
                changed_symbol_id=source.id,
                consumer_symbol_id=consumer.id,
                symbol_ids=[source.id, consumer.id],
                relationship_ids=["edge"],
                depth=1,
            )
        ],
        findings=[
            Finding(
                id="finding",
                title="Title ` # OWNED <svg/onload=alert(1)>",
                category="test",
                description=attack,
                recommended_action=attack,
                conditions=[attack],
                evidence_ids=["evidence"],
                verification_notes=[attack],
            )
        ],
        tests=[
            Assessment(
                id="test",
                symbol_id=source.id,
                path=path,
                name="test_`victim",
                relation_method=attack,
                assertions=['value == "``<script>"'],
                recommended_scenarios=[attack],
            )
        ],
        recommendations=[attack],
        limitations=[attack],
        scope=Scope(skipped_files=[attack], parse_errors=[attack], stop_reasons=[attack]),
        usage=[UsageRecord(provider=attack, model=attack, role=attack, status=attack)],
        metadata={"configuration_hash": "hash```<svg>", "duration_seconds": attack},
    )
    original_json = report.model_dump_json()
    markdown = render_markdown(report)
    # markdown-it is already a Rich dependency. Enable tables to exercise GFM's
    # special pipe splitting as well as CommonMark HTML/link parsing.
    rendered = MarkdownIt("commonmark").enable("table").render(markdown)
    parsed = RenderedHTML()
    parsed.feed(rendered)
    assert not {"script", "img", "svg", "a", "iframe", "style"} & set(parsed.tags)
    assert "<h1>OWNED" not in rendered
    assert path.replace("\n", " ") in "".join(parsed.text)
    assert 'value == "``<script>"' in "".join(parsed.text)
    assert "HENKA Change Impact Report" in "".join(parsed.text)
    assert "table" in parsed.tags
    assert report.model_dump_json() == original_json
