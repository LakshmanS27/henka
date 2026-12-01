"""Stable related-change groups for prioritization and concise validation advice."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from henka_analysis.snapshots.git import stable_id
from henka_contracts import ChangedSymbol, ImpactPath, Symbol


def is_test_context(symbol: Symbol) -> bool:
    parts = symbol.path.split("/")
    return (
        symbol.is_test
        or any(part in {"test", "tests", "testing", "fixtures"} for part in parts[:-1])
        or parts[-1] == "conftest.py"
        or parts[-1].startswith("test_")
        or parts[-1].endswith("_test.py")
    )


def related_group(symbol: Symbol) -> tuple[str, str]:
    return symbol.path, "<module>" if symbol.kind == "module" else symbol.qualified_name.split(".")[
        0
    ]


def change_groups(
    changed: list[ChangedSymbol],
    symbols: list[Symbol],
    paths: list[ImpactPath],
    incomplete: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    index = {symbol.id: symbol for symbol in symbols}
    groups: dict[tuple[str, str], list[ChangedSymbol]] = defaultdict(list)
    for change in changed:
        symbol = index.get(change.target_symbol_id or change.base_symbol_id or "")
        if symbol:
            groups[related_group(symbol)].append(change)
    result = []
    incomplete_ids = {item.get("change_id") for item in incomplete if item.get("change_id")}
    incomplete_paths = {item["path"] for item in incomplete if not item.get("change_id")}
    consumers: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for item in paths:
        consumer = index[item.consumer_symbol_id]
        if consumer.kind != "module":
            consumers[item.changed_symbol_id].add((consumer.path, consumer.qualified_name))
    for (path, name), records in groups.items():
        symbol_ids = {
            value
            for item in records
            for value in (item.base_symbol_id, item.target_symbol_id)
            if value
        }
        impacted = {component for value in symbol_ids for component in consumers.get(value, set())}
        production = any(not is_test_context(index[value]) for value in symbol_ids)
        result.append(
            {
                "id": stable_id("related-change", path, name),
                "label": f"{path}:{name}",
                "kind": "production" if production else "tests",
                "file_paths": [path],
                "change_ids": [item.id for item in records],
                "symbol_ids": sorted(symbol_ids),
                "evidence_ids": list(
                    dict.fromkeys(value for item in records for value in item.evidence_ids)
                ),
                "observed_consumer_count": len(impacted),
                "source_complete": path not in incomplete_paths
                and not any(item.id in incomplete_ids for item in records),
            }
        )
    return sorted(
        result,
        key=lambda item: (
            item["kind"] != "production",
            -item["observed_consumer_count"],
            item["label"],
        ),
    )
