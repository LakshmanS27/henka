"""Fair bounded reverse traversal across related changes and both snapshots."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

import networkx as nx
from henka_analysis.snapshots.git import stable_id
from henka_contracts import (
    AnalysisLimits,
    ChangedSymbol,
    ImpactPath,
    Relationship,
    ResolutionState,
    Scope,
    Symbol,
)


def _logical(symbol: Symbol) -> tuple[str, str, str]:
    return symbol.path, symbol.qualified_name, symbol.kind


def _group(symbol: Symbol) -> tuple[str, str]:
    return symbol.path, "<module>" if symbol.kind == "module" else symbol.qualified_name.split(".")[
        0
    ]


@dataclass
class _Frontier:
    node: str
    nodes: list[str]
    edges: list[str]
    resolution: ResolutionState
    position: int = 0


@dataclass
class _Seed:
    seed: str
    frontier: deque[_Frontier]
    visited: set[str] = field(default_factory=set)


def trace_impact(
    symbols: list[Symbol],
    relationships: list[Relationship],
    changed: list[ChangedSymbol],
    limits: AnalysisLimits,
    scope: Scope,
) -> list[ImpactPath]:
    graph: nx.MultiDiGraph[str] = nx.MultiDiGraph()
    index = {symbol.id: symbol for symbol in symbols}
    graph.add_nodes_from(index)
    for edge in relationships:
        if edge.target_id and edge.relation in ("calls", "imports", "inherits", "references"):
            graph.add_edge(edge.source_id, edge.target_id, key=edge.id, edge=edge)
    seeds = {
        value
        for change in changed
        for value in (change.target_symbol_id, change.base_symbol_id)
        if value
    }
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    for seed in seeds:
        grouped[_group(index[seed])].append(seed)
    incoming_cache: dict[str, list[Relationship]] = {}

    def incoming(node: str) -> list[Relationship]:
        if node not in incoming_cache:
            incoming_cache[node] = sorted(
                (data["edge"] for _, _, data in graph.in_edges(node, data=True)),
                key=lambda edge: (
                    edge.resolution != ResolutionState.RESOLVED_STATIC,
                    index[edge.source_id].kind == "module",
                    index[edge.source_id].is_test,
                    _logical(index[edge.source_id]),
                    edge.id,
                ),
            )
        return incoming_cache[node]

    def group_order(key: tuple[str, str]) -> tuple:
        members = [index[value] for value in grouped[key]]
        test_group = all(
            symbol.is_test
            or any(part in ("tests", "test") for part in symbol.path.split("/"))
            or symbol.path.rsplit("/", 1)[-1].startswith("test_")
            for symbol in members
        )
        return (
            test_group,
            key[1] == "<module>",
            -sum(graph.in_degree(symbol.id) for symbol in members),
            key,
        )

    active: deque[deque[_Seed]] = deque()
    for key in sorted(grouped, key=group_order):
        members = sorted(
            grouped[key],
            key=lambda seed: (index[seed].kind in ("module", "class"), _logical(index[seed]), seed),
        )
        active.append(
            deque(
                _Seed(
                    seed,
                    deque([_Frontier(seed, [seed], [], ResolutionState.RESOLVED_STATIC)]),
                    {seed},
                )
                for seed in members
            )
        )
    paths: list[ImpactPath] = []
    examined = 0
    visited_global: set[tuple[str, str, str]] = set()
    consumers_global: set[tuple[str, str, str]] = set()

    def limited(reason: str, frontier: int = 1) -> None:
        scope.truncated = True
        scope.frontier_count += frontier
        if reason not in scope.stop_reasons:
            scope.stop_reasons.append(reason)

    while active:
        group_states = active.popleft()
        state = group_states.popleft()
        current = state.frontier.popleft()
        candidates = incoming(current.node)
        if len(current.edges) >= limits.max_depth:
            unseen = {edge.source_id for edge in candidates if edge.source_id not in state.visited}
            if unseen:
                limited("maximum impact depth", len(unseen))
        elif current.position < len(candidates):
            edge = candidates[current.position]
            current.position += 1
            if current.position < len(candidates):
                state.frontier.appendleft(current)
            examined += 1
            if examined > limits.max_edges:
                limited(
                    "maximum examined impact edges",
                    sum(len(states) for states in active) + len(group_states) + 1,
                )
                break
            caller = edge.source_id
            if (
                caller not in state.visited
                and index[caller].snapshot_id == index[state.seed].snapshot_id
            ):
                state.visited.add(caller)
                node_key = _logical(index[caller])
                new_node = node_key not in visited_global
                new_consumer = node_key not in consumers_global
                if (new_node and len(visited_global) >= limits.max_nodes) or (
                    new_consumer and len(consumers_global) >= limits.max_consumers
                ):
                    limited("maximum impact nodes or consumers")
                else:
                    visited_global.add(node_key)
                    consumers_global.add(node_key)
                    node_ids, edge_ids = [*current.nodes, caller], [*current.edges, edge.id]
                    resolution = (
                        ResolutionState.CANDIDATE
                        if ResolutionState.CANDIDATE in (current.resolution, edge.resolution)
                        else current.resolution
                    )
                    paths.append(
                        ImpactPath(
                            id=stable_id(state.seed, *edge_ids),
                            snapshot_id=index[state.seed].snapshot_id,
                            changed_symbol_id=state.seed,
                            consumer_symbol_id=caller,
                            symbol_ids=node_ids,
                            relationship_ids=edge_ids,
                            depth=len(edge_ids),
                            resolution=resolution,
                        )
                    )
                    state.frontier.append(_Frontier(caller, node_ids, edge_ids, resolution))
        if state.frontier:
            group_states.append(state)
        if group_states:
            active.append(group_states)
    return sorted(
        paths,
        key=lambda item: (
            item.depth,
            index[item.changed_symbol_id].path,
            index[item.changed_symbol_id].qualified_name,
            item.id,
        ),
    )
