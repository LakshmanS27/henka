"""Conservative lexical/import resolution; no repository dependencies are loaded."""

from __future__ import annotations

import re
from dataclasses import dataclass

from henka_analysis.evidence.ledger import EvidenceLedger
from henka_analysis.parsing.parser import ParsedFile
from henka_analysis.snapshots.git import stable_id
from henka_contracts import Relationship, ResolutionState, Symbol


@dataclass
class Binding:
    symbol_id: str | None
    qualified: str = ""
    instance: bool = False
    state: ResolutionState = ResolutionState.RESOLVED_STATIC
    reason: str = "lexical binding"


class CallResolver:
    def __init__(self, parsed: list[ParsedFile], symbols: list[Symbol], ledger: EvidenceLedger):
        self.files = {item.path: item for item in parsed}
        self.symbols = {item.id: item for item in symbols}
        self.scopes = {key: value for item in parsed for key, value in item.scopes.items()}
        self.module_files: dict[str, list[ParsedFile]] = {}
        self.names: dict[tuple[str, str], list[str]] = {}
        self.scope_files = {key: item for item in parsed for key in item.scopes}
        for item in parsed:
            self.module_files.setdefault(item.module, []).append(item)
            for symbol in item.symbols:
                self.names.setdefault((item.module, symbol["qualified_name"]), []).append(
                    symbol["id"]
                )
        self.ledger = ledger

    def _lookup(self, scope_id: str, name: str, line: int, depth: int = 0) -> Binding:
        if depth > 8:
            return Binding(None, state=ResolutionState.UNRESOLVED, reason="binding recursion limit")
        scope = self.scopes[scope_id]
        events = scope["bindings"].get(name, [])
        events = [event for event in events if event["line"] <= line]
        if events:
            distinct = {(event["type"], event["value"]) for event in events}
            if len(distinct) != 1 or any(event["conditional"] for event in events):
                return Binding(
                    None,
                    state=ResolutionState.UNRESOLVED,
                    reason="ambiguous or conditional rebinding",
                )
            event = events[-1]
            if event["type"] == "symbol":
                symbol = self.symbols[event["value"]]
                state = (
                    ResolutionState.CANDIDATE
                    if self.scopes[symbol.id]["decorated"]
                    else ResolutionState.RESOLVED_STATIC
                )
                return Binding(symbol.id, state=state, reason="lexical definition")
            if event["type"] == "qualified":
                return self._qualified(event["value"], depth + 1)
            if event["type"] == "instance":
                return Binding(
                    event["value"],
                    instance=True,
                    state=ResolutionState.CANDIDATE,
                    reason="method receiver under static dispatch assumptions",
                )
            if event["type"] == "constructed":
                constructor = self.expression(scope_id, event["value"], event["line"], depth + 1)
                if constructor.symbol_id and self.symbols[constructor.symbol_id].kind == "class":
                    constructor.instance = True
                    constructor.reason = "local construction under static dispatch assumptions"
                    return constructor
            return Binding(
                None,
                qualified=f"{self.scope_files[scope_id].module}.{name}"
                if scope["kind"] == "module" and event["value"] == "assignment"
                else "",
                state=ResolutionState.UNRESOLVED,
                reason=event["value"],
            )
        if name in scope["locals"]:
            return Binding(
                None,
                state=ResolutionState.UNRESOLVED,
                reason="local name is not bound at this call site",
            )
        parent_id = scope["parent"]
        # A function body is not lexically nested in its containing class namespace.
        while parent_id and self.scopes[parent_id]["kind"] == "class":
            parent_id = self.scopes[parent_id]["parent"]
        if parent_id:
            # Global/free names in function bodies can resolve to later module
            # definitions. This assumes invocation occurs after module initialization.
            parent_line = 10**9 if scope["kind"] not in ("module", "class") else line
            return self._lookup(parent_id, name, parent_line, depth + 1)
        return Binding(
            None, state=ResolutionState.UNRESOLVED, reason="external, dynamic, or unknown binding"
        )

    def _qualified(self, qualified: str, depth: int) -> Binding:
        if depth > 8:
            return Binding(None, state=ResolutionState.UNRESOLVED, reason="import recursion limit")
        if qualified in self.module_files:
            files = self.module_files[qualified]
            if len(files) == 1 and files[0].symbols:
                return Binding(
                    files[0].symbols[0]["id"], qualified=qualified, reason="indexed module import"
                )
            return Binding(
                None, state=ResolutionState.UNRESOLVED, reason="ambiguous module source roots"
            )
        parts = qualified.split(".")
        for split in range(len(parts) - 1, -1, -1):
            module = ".".join(parts[:split])
            name = ".".join(parts[split:])
            if module not in self.module_files or len(self.module_files[module]) != 1:
                continue
            matches = self.names.get((module, name), [])
            if len(matches) == 1:
                symbol_id = matches[0]
                state = (
                    ResolutionState.CANDIDATE
                    if self.scopes[symbol_id]["decorated"]
                    else ResolutionState.RESOLVED_STATIC
                )
                return Binding(symbol_id, state=state, reason="indexed import/qualified definition")
            if "." not in name:
                imported_file = self.module_files[module][0]
                if imported_file.symbols:
                    return self._lookup(imported_file.symbols[0]["id"], name, 10**9, depth + 1)
        return Binding(
            None,
            qualified=qualified,
            state=ResolutionState.UNRESOLVED,
            reason="external or unresolved import",
        )

    def expression(self, scope_id: str, expression: str, line: int, depth: int = 0) -> Binding:
        if depth > 8 or not re.fullmatch(r"[\w]+(?:\.[\w]+)*", expression):
            return Binding(
                None, state=ResolutionState.UNRESOLVED, reason="dynamic callable expression"
            )
        parts = expression.split(".")
        binding = self._lookup(scope_id, parts[0], line, depth + 1)
        if len(parts) == 1:
            return binding
        remainder = ".".join(parts[1:])
        if binding.qualified:
            return self._qualified(f"{binding.qualified}.{remainder}", depth + 1)
        if not binding.symbol_id:
            return binding
        symbol = self.symbols[binding.symbol_id]
        if symbol.kind in ("class", "module"):
            module = self.scope_files[symbol.id].module
            qualified = (
                remainder if symbol.kind == "module" else f"{symbol.qualified_name}.{remainder}"
            )
            result = self._qualified(
                ".".join(part for part in (module, qualified) if part), depth + 1
            )
            if result.symbol_id and symbol.kind == "class":
                if (
                    self.scopes[symbol.id]["bases"]
                    or self.scopes[symbol.id]["decorated"]
                    or self.scopes[symbol.id]["dynamic_class"]
                    or binding.state == ResolutionState.CANDIDATE
                ):
                    result.state = ResolutionState.CANDIDATE
                    result.reason = "method dispatch may vary with inheritance/decorators"
                else:
                    result.reason = binding.reason
            return result
        return Binding(
            None,
            state=ResolutionState.UNRESOLVED,
            reason="attribute target has unknown runtime type",
        )

    def resolve(self) -> list[Relationship]:
        relationships: list[Relationship] = []
        mutated_targets = {
            result.symbol_id
            for file in self.files.values()
            for mutation in file.mutations
            if (
                result := self.expression(
                    mutation["scope_id"], mutation["expression"], mutation["line"]
                )
            ).symbol_id
        }
        for parsed in self.files.values():
            if not parsed.symbols:
                continue
            snapshot_id = parsed.symbols[0]["snapshot_id"]
            for symbol in parsed.symbols:
                if symbol["parent_id"]:
                    relationships.append(
                        Relationship(
                            id=stable_id(
                                snapshot_id, "contains", symbol["parent_id"], symbol["id"]
                            ),
                            snapshot_id=snapshot_id,
                            source_id=symbol["parent_id"],
                            target_id=symbol["id"],
                            target_name=symbol["qualified_name"],
                            relation="contains",
                            resolution=ResolutionState.RESOLVED_STATIC,
                            resolution_method="AST lexical containment; not impact propagation",
                        )
                    )
                if symbol["kind"] == "class":
                    for base in self.scopes[symbol["id"]]["bases"]:
                        parent_id = self.scopes[symbol["id"]]["parent"]
                        definition_line = self.scopes[symbol["id"]]["definition_line"]
                        result = self.expression(parent_id, base, definition_line)
                        evidence_id = self.ledger.try_add(
                            snapshot_id,
                            parsed.path,
                            definition_line,
                            definition_line,
                            "inheritance",
                            symbol_id=symbol["id"],
                            description=f"Class base expression: {base}",
                        )
                        if evidence_id is None:
                            break
                        relationships.append(
                            Relationship(
                                id=stable_id(symbol["id"], "inherits", base),
                                snapshot_id=snapshot_id,
                                source_id=symbol["id"],
                                target_id=result.symbol_id,
                                target_name=base,
                                relation="inherits",
                                resolution=result.state,
                                resolution_method=result.reason,
                                evidence_ids=[evidence_id],
                                assumptions=[
                                    "Static class base expression; runtime metaclass/decorator behavior is not evaluated"
                                ],
                            )
                        )
            for call in parsed.calls:
                result = self.expression(call["scope_id"], call["expression"], call["line"])
                if result.symbol_id in mutated_targets:
                    result.state = ResolutionState.CANDIDATE
                    result.reason = "Observed attribute rebinding may replace this static callable"
                evidence_id = self.ledger.try_add(
                    snapshot_id,
                    parsed.path,
                    call["line"],
                    call["end_line"],
                    "call",
                    symbol_id=call["scope_id"],
                    description=f"Syntactic call to {call['expression']}",
                )
                if evidence_id is None:
                    break
                relationships.append(
                    Relationship(
                        id=stable_id(
                            snapshot_id,
                            parsed.path,
                            "call",
                            call["line"],
                            call["column"],
                            call["expression"],
                            call["scope_id"],
                        ),
                        snapshot_id=snapshot_id,
                        source_id=call["scope_id"],
                        target_id=result.symbol_id,
                        target_name=call["expression"],
                        relation="calls",
                        resolution=result.state,
                        resolution_method=result.reason,
                        evidence_ids=[evidence_id],
                        assumptions=[
                            "No runtime rebinding, monkey patching, or import-path overrides"
                        ]
                        if result.symbol_id
                        else [],
                    )
                )
            for imported in parsed.imports:
                result = self._qualified(imported["name"], 0)
                evidence_id = self.ledger.try_add(
                    snapshot_id,
                    parsed.path,
                    imported["line"],
                    imported["end_line"] or imported["line"],
                    "import",
                    symbol_id=imported["scope_id"],
                    description=f"Import of {imported['name']}",
                )
                if evidence_id is None:
                    break
                relationships.append(
                    Relationship(
                        id=stable_id(
                            snapshot_id, parsed.path, "import", imported["line"], imported["name"]
                        ),
                        snapshot_id=snapshot_id,
                        source_id=imported["scope_id"],
                        target_id=result.symbol_id,
                        target_name=imported["name"],
                        relation="imports",
                        resolution=result.state,
                        resolution_method=result.reason,
                        evidence_ids=[evidence_id],
                        assumptions=["Configured source roots match runtime import paths"]
                        if result.symbol_id
                        else [],
                    )
                )
            seen_references: set[tuple[str, str, int]] = set()
            for reference in parsed.references:
                result = self.expression(
                    reference["scope_id"], reference["expression"], reference["line"]
                )
                target_id = result.symbol_id
                if not target_id and result.qualified:
                    parts = result.qualified.split(".")
                    module = ".".join(parts[:-1])
                    matches = self.module_files.get(module, [])
                    if len(matches) == 1 and matches[0].symbols:
                        module_id = matches[0].symbols[0]["id"]
                        bindings = self.scopes[module_id]["bindings"].get(parts[-1], [])
                        if bindings and all(
                            item["type"] == "unknown"
                            and item["value"] == "assignment"
                            and not item["conditional"]
                            for item in bindings
                        ):
                            target_id = module_id
                if (
                    not target_id
                    or self.symbols[target_id].kind != "module"
                    or target_id == reference["scope_id"]
                ):
                    continue
                key = (reference["scope_id"], target_id, reference["line"])
                if key in seen_references:
                    continue
                seen_references.add(key)
                evidence_id = self.ledger.try_add(
                    snapshot_id,
                    parsed.path,
                    reference["line"],
                    reference["end_line"],
                    "reference",
                    symbol_id=reference["scope_id"],
                    description=f"Module/data reference: {reference['expression']}",
                )
                if evidence_id is None:
                    break
                relationships.append(
                    Relationship(
                        id=stable_id(snapshot_id, "reference", *key),
                        snapshot_id=snapshot_id,
                        source_id=reference["scope_id"],
                        target_id=target_id,
                        target_name=reference["expression"],
                        relation="references",
                        resolution=ResolutionState.RESOLVED_STATIC,
                        resolution_method="lexical module/data reference at module granularity",
                        evidence_ids=[evidence_id],
                        assumptions=[
                            "Module-level binding and configured import paths are not replaced at runtime"
                        ],
                    )
                )
        return sorted({item.id: item for item in relationships}.values(), key=lambda item: item.id)
