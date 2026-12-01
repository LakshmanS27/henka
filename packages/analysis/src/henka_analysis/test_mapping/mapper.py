"""Static test relationships and recommendations, never measured coverage."""

from __future__ import annotations

from collections import defaultdict

from henka_analysis.evidence.ledger import EvidenceLedger
from henka_analysis.parsing.parser import ParsedFile
from henka_analysis.snapshots.git import stable_id
from henka_contracts import ChangedSymbol, ImpactPath, Symbol, TestAssessment


def map_tests(
    symbols: list[Symbol],
    paths: list[ImpactPath],
    changed: list[ChangedSymbol],
    parsed: list[ParsedFile],
    ledger: EvidenceLedger,
) -> list[TestAssessment]:
    symbol_index = {symbol.id: symbol for symbol in symbols}
    assertions = {key: value for file in parsed for key, value in file.assertions.items()}
    branches = {key: value for file in parsed for key, value in file.branches.items()}
    related: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        if symbol_index[path.consumer_symbol_id].is_test:
            related[path.consumer_symbol_id].add(path.changed_symbol_id)
    for change in changed:
        for symbol_id in (change.base_symbol_id, change.target_symbol_id):
            if symbol_id and symbol_index[symbol_id].is_test:
                related[symbol_id].add(symbol_id)
    assessments: list[TestAssessment] = []
    for test_id, changed_ids in sorted(related.items()):
        test = symbol_index[test_id]
        evidence_id = ledger.try_add(
            test.snapshot_id,
            test.path,
            test.start_line,
            test.end_line,
            "test_definition",
            symbol_id=test_id,
            description="Statically inspected related test; not collected or executed",
        )
        if evidence_id is None:
            continue
        scenarios = []
        for symbol_id in sorted(changed_ids):
            target = symbol_index[symbol_id]
            for condition in branches.get(symbol_id, [])[:5]:
                scenarios.append(
                    f"Validate both outcomes of `{condition}` in `{target.qualified_name}`; static inspection does not establish branch coverage."
                )
        if not assertions.get(test_id):
            scenarios.append(
                "Inspect delegated assertion helpers: no direct assert statement was identified in this test body."
            )
        assessments.append(
            TestAssessment(
                id=stable_id(test_id, "static-assessment"),
                symbol_id=test_id,
                path=test.path,
                name=test.qualified_name,
                relation_method="static reverse dependency path"
                if test_id not in changed_ids
                else "changed test definition",
                assertions=assertions.get(test_id, [])[:30],
                evidence_ids=[evidence_id],
                related_symbol_ids=sorted(changed_ids),
                recommended_scenarios=scenarios[:20],
            )
        )
    return assessments
