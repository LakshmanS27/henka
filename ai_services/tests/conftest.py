import hashlib

import pytest
from henka_ai.config import ProviderProfile
from henka_contracts import AnalysisReport, ChangedSymbol, Evidence, Snapshot, Symbol


@pytest.fixture
def profile():
    return ProviderProfile(
        id="local", provider="local", model="test-model", base_url="http://localhost:11434/v1"
    )


@pytest.fixture
def report():
    snippet = "def discount(total):\n    return 5\n"
    symbol = Symbol(
        id="s1",
        snapshot_id="target",
        path="pricing.py",
        qualified_name="pricing.discount",
        name="discount",
        kind="function",
        start_line=1,
        end_line=2,
    )
    evidence = Evidence(
        id="e1",
        snapshot_id="target",
        commit_sha="b" * 40,
        blob_sha="c" * 40,
        path="pricing.py",
        symbol_id="s1",
        start_line=1,
        end_line=2,
        kind="definition",
        snippet=snippet,
        snippet_hash=hashlib.sha256(snippet.encode()).hexdigest(),
    )
    return AnalysisReport(
        id="r1",
        repository_path="/tmp/fixture",
        base_ref="main",
        target_ref="feature",
        base_sha="a" * 40,
        target_sha="b" * 40,
        effective_base_sha="a" * 40,
        summary="One function changed.",
        snapshots=[Snapshot(id="target", commit_sha="b" * 40, label="target")],
        symbols=[symbol],
        evidence=[evidence],
        changed_symbols=[
            ChangedSymbol(
                id="c1", target_symbol_id="s1", change_kind="modified", reason="return changed"
            )
        ],
    )


@pytest.fixture
def draft():
    return {
        "title": "Callers may assume a monetary return",
        "category": "contract",
        "description": "The return value changed; monetary consumers may need validation.",
        "evidence_ids": ["e1"],
        "affected_symbol_ids": ["s1"],
        "impact_path_ids": [],
        "conditions": ["If consumers expect an amount computed from total"],
        "recommended_action": "Validate a non-default order total against the caller contract.",
        "impact": 3,
        "likelihood": None,
        "scoring_reasons": ["Return contract is used by consumers."],
    }
