"""Resource-bounded syntax extraction. Analyzed modules are never imported."""

from __future__ import annotations

import ast
import copy
import hashlib
import multiprocessing
import os
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from henka_analysis.snapshots.git import Blob, stable_id

if TYPE_CHECKING:
    from henka_analysis.parsing.cache import ParseCache


@dataclass
class ParsedFile:
    path: str
    module: str
    symbols: list[dict[str, Any]] = field(default_factory=list)
    scopes: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    imports: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)
    mutations: list[dict[str, Any]] = field(default_factory=list)
    assertions: dict[str, list[str]] = field(default_factory=dict)
    branches: dict[str, list[str]] = field(default_factory=dict)
    returns: dict[str, list[str]] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)


def module_name(path: str, source_roots: list[str]) -> str:
    relative = path
    roots = sorted((root.strip("/") for root in source_roots if root != "."), key=len, reverse=True)
    for root in roots:
        if relative.startswith(root + "/"):
            relative = relative[len(root) + 1 :]
            break
    relative = relative[:-3]
    if relative.endswith("/__init__"):
        relative = relative[: -len("/__init__")]
    elif relative == "__init__":
        relative = ""
    return relative.replace("/", ".")


class _StripNestedBodies(ast.NodeTransformer):
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.body = [ast.Pass()]
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        node.body = [ast.Pass()]
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.body = [ast.Pass()]
        return node


def _fingerprint(node: ast.AST) -> str:
    clone = copy.deepcopy(node)
    # The parent has its own change only if its own statements or child signatures
    # change. Nested implementation edits are represented by their own symbols.
    if hasattr(clone, "body"):
        stripper = _StripNestedBodies()
        clone.body = [stripper.visit(child) for child in clone.body]  # type: ignore[attr-defined]
    return hashlib.sha256(ast.dump(clone, include_attributes=False).encode()).hexdigest()


def _expression(node: ast.AST) -> str:
    try:
        return ast.unparse(node)[:2000]
    except (RecursionError, ValueError):
        return "<unsupported-expression>"


class _Extractor(ast.NodeVisitor):
    def __init__(self, blob: Blob, snapshot_id: str, roots: list[str]):
        self.blob = blob
        self.snapshot_id = snapshot_id
        self.result = ParsedFile(blob.path, module_name(blob.path, roots))
        self.scope_stack: list[str] = []
        self.node_symbols: dict[int, str] = {}
        self.conditional_depth = 0

    @property
    def scope(self) -> dict[str, Any]:
        return self.result.scopes[self.scope_stack[-1]]

    def symbol(
        self,
        node: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        name: str,
        kind: str,
    ) -> str:
        parent = self.scope_stack[-1] if self.scope_stack else None
        parent_name = self.scope["qualified_name"] if parent else ""
        qualified = f"{parent_name}.{name}" if parent_name else name
        if kind == "module":
            qualified = self.result.module or "<root>"
        elif parent and self.scope["kind"] == "module":
            qualified = name
        start = getattr(node, "lineno", 1)
        if hasattr(node, "decorator_list") and node.decorator_list:  # type: ignore[attr-defined]
            start = min(start, *(item.lineno for item in node.decorator_list))  # type: ignore[attr-defined]
        end = getattr(node, "end_lineno", None) or max(1, len(self.blob.source.splitlines()))
        symbol_id = stable_id(self.snapshot_id, self.blob.path, qualified, start, kind)
        signature = ""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            signature = f"({ast.unparse(node.args)})"
            if node.returns:
                signature += f" -> {ast.unparse(node.returns)}"
        elif isinstance(node, ast.ClassDef):
            signature = "(" + ", ".join(_expression(item) for item in node.bases) + ")"
        is_test = kind not in ("module", "class") and name.startswith("test_")
        self.result.symbols.append(
            {
                "id": symbol_id,
                "snapshot_id": self.snapshot_id,
                "path": self.blob.path,
                "qualified_name": qualified,
                "name": name,
                "kind": kind,
                "start_line": start,
                "end_line": end,
                "signature": signature,
                "syntax_hash": _fingerprint(node),
                "is_test": is_test,
                "parent_id": parent,
                "docstring": (ast.get_docstring(node) or "")[:4000] or None,
            }
        )
        self.result.scopes[symbol_id] = {
            "id": symbol_id,
            "definition_line": getattr(node, "lineno", 1),
            "parent": parent,
            "qualified_name": qualified,
            "kind": kind,
            "bindings": {},
            "locals": set(),
            "decorated": bool(getattr(node, "decorator_list", [])),
            "bases": [_expression(item) for item in getattr(node, "bases", [])],
            "dynamic_class": bool(getattr(node, "keywords", [])),
        }
        self.node_symbols[id(node)] = symbol_id
        return symbol_id

    def bind(self, name: str, target_type: str, value: str, node: ast.AST) -> None:
        self.scope["bindings"].setdefault(name, []).append(
            {
                "type": target_type,
                "value": value,
                "line": getattr(node, "lineno", 1),
                "conditional": self.conditional_depth > 0,
            }
        )
        self.scope["locals"].add(name)

    def visit_Module(self, node: ast.Module) -> None:
        scope_id = self.symbol(node, self.result.module or "<root>", "module")
        self.scope_stack.append(scope_id)
        for child in node.body:
            self.visit(child)
        self.scope_stack.pop()

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
        if self.scope["kind"] == "class":
            kind = "async_method" if kind == "async_function" else "method"
        function_id = self.symbol(node, node.name, kind)
        self.bind(node.name, "symbol", function_id, node)
        # Defaults/decorators execute while defining the function, in the parent.
        for item in [
            *node.decorator_list,
            *node.args.defaults,
            *[v for v in node.args.kw_defaults if v],
        ]:
            self.visit(item)
        self.scope_stack.append(function_id)
        args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        if node.args.vararg:
            args.append(node.args.vararg)
        if node.args.kwarg:
            args.append(node.args.kwarg)
        for arg in args:
            self.bind(arg.arg, "unknown", "parameter", arg)
        if kind in ("method", "async_method") and args and args[0].arg in ("self", "cls"):
            self.scope["bindings"][args[0].arg] = [
                {"type": "instance", "value": self.scope["parent"], "line": 0, "conditional": False}
            ]
        for child in node.body:
            self.visit(child)
        self.scope_stack.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        class_id = self.symbol(node, node.name, "class")
        self.bind(node.name, "symbol", class_id, node)
        for item in [*node.decorator_list, *node.bases, *[kw.value for kw in node.keywords]]:
            self.visit(item)
        self.scope_stack.append(class_id)
        for child in node.body:
            self.visit(child)
        self.scope_stack.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            imported = alias.name if alias.asname else name
            self.bind(name, "qualified", imported, node)
            self.result.imports.append(
                {
                    "scope_id": self.scope["id"],
                    "name": alias.name,
                    "line": node.lineno,
                    "end_line": node.end_lineno,
                }
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        package = self.result.module.split(".")
        if not self.blob.path.endswith("__init__.py"):
            package = package[:-1]
        if node.level:
            if node.level > len(package) + 1:
                prefix = "<invalid-relative>"
            else:
                prefix = ".".join(package[: len(package) - node.level + 1])
            module = ".".join(part for part in (prefix, node.module) if part)
        else:
            module = node.module or ""
        for alias in node.names:
            if alias.name == "*":
                self.result.diagnostics.append(
                    f"{self.blob.path}:{node.lineno}: wildcard import unresolved"
                )
                continue
            qualified = ".".join(part for part in (module, alias.name) if part)
            self.bind(alias.asname or alias.name, "qualified", qualified, node)
            self.result.imports.append(
                {
                    "scope_id": self.scope["id"],
                    "name": qualified,
                    "line": node.lineno,
                    "end_line": node.end_lineno,
                }
            )

    def visit_Call(self, node: ast.Call) -> None:
        self.result.calls.append(
            {
                "scope_id": self.scope["id"],
                "expression": _expression(node.func),
                "line": node.lineno,
                "column": node.col_offset,
                "end_line": node.end_lineno or node.lineno,
                "args": len(node.args),
                "keywords": [item.arg for item in node.keywords],
            }
        )
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self._assignment(target, node.value, node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value:
            self.visit(node.value)
        self._assignment(node.target, node.value, node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.value)
        self._assignment(node.target, None, node)

    def _assignment(self, target: ast.AST, value: ast.AST | None, node: ast.AST) -> None:
        if isinstance(target, ast.Attribute):
            self.result.mutations.append(
                {
                    "scope_id": self.scope["id"],
                    "expression": _expression(target),
                    "line": getattr(node, "lineno", 1),
                }
            )
        for item in ast.walk(target):
            if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                if isinstance(value, ast.Call) and isinstance(target, ast.Name):
                    self.bind(item.id, "constructed", _expression(value.func), node)
                else:
                    self.bind(item.id, "unknown", "assignment", node)

    def visit_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            self._assignment(target, None, node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bind(node.id, "unknown", "assignment", node)
        elif isinstance(node.ctx, ast.Load):
            self.result.references.append(
                {
                    "scope_id": self.scope["id"],
                    "expression": node.id,
                    "line": node.lineno,
                    "end_line": node.end_lineno or node.lineno,
                }
            )

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Load):
            self.result.references.append(
                {
                    "scope_id": self.scope["id"],
                    "expression": _expression(node),
                    "line": node.lineno,
                    "end_line": node.end_lineno or node.lineno,
                }
            )
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.result.assertions.setdefault(self.scope["id"], []).append(_expression(node.test))
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        self.result.returns.setdefault(self.scope["id"], []).append(
            _expression(node.value) if node.value else "None"
        )
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        self.result.branches.setdefault(self.scope["id"], []).append(_expression(node.test))
        self.visit(node.test)
        self.conditional_depth += 1
        for item in [*node.body, *node.orelse]:
            self.visit(item)
        self.conditional_depth -= 1

    def visit_For(self, node: ast.AST) -> None:
        self.conditional_depth += 1
        self.generic_visit(node)
        self.conditional_depth -= 1

    visit_AsyncFor = visit_For
    visit_While = visit_For
    visit_Try = visit_For
    visit_TryStar = visit_For

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.bind(node.name, "unknown", "exception binding", node)
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name:
            self.bind(node.name, "unknown", "pattern binding", node)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name:
            self.bind(node.name, "unknown", "pattern binding", node)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest:
            self.bind(node.rest, "unknown", "pattern binding", node)
        self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        # A lambda body does not execute at definition time; avoid inventing a call
        # from the enclosing scope. Callbacks need a separate callable adapter.
        self.result.diagnostics.append(f"{self.blob.path}:{node.lineno}: lambda body not resolved")

    def visit_Global(self, node: ast.Global | ast.Nonlocal) -> None:
        for name in node.names:
            self.bind(name, "unknown", "global rebinding", node)

    visit_Nonlocal = visit_Global


def _parse(blob: Blob, snapshot_id: str, roots: list[str]) -> ParsedFile:
    result = ParsedFile(blob.path, module_name(blob.path, roots))
    try:
        tree = ast.parse(blob.source, filename=blob.path, type_comments=True)
        count = 0
        stack: list[tuple[ast.AST, int]] = [(tree, 0)]
        while stack:
            node, depth = stack.pop()
            count += 1
            if count > 150_000 or depth > 100:
                raise ValueError("AST node/depth limit exceeded")
            stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        visitor = _Extractor(blob, snapshot_id, roots)
        visitor.visit(tree)
        return visitor.result
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        result.diagnostics.append(f"{blob.path}: parse error: {str(exc)[:300]}")
        return result


def fact_count(parsed: ParsedFile) -> int:
    return sum(
        len(items)
        for items in (
            parsed.symbols,
            parsed.calls,
            parsed.references,
            parsed.imports,
            parsed.mutations,
        )
    ) + sum(
        len(events) for scope in parsed.scopes.values() for events in scope["bindings"].values()
    )


def _worker(connection: Any, snapshot_id: str, roots: list[str]) -> None:
    try:
        import resource

        os.environ.clear()
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (30, 31))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        while True:
            blob = connection.recv()
            if blob is None:
                break
            parsed = _parse(blob, snapshot_id, roots)
            if fact_count(parsed) > 100_000:
                parsed = ParsedFile(
                    blob.path,
                    module_name(blob.path, roots),
                    diagnostics=[
                        f"{blob.path}: parse error: per-file structural fact limit reached"
                    ],
                )
            connection.send(parsed)
    except (EOFError, BrokenPipeError):
        pass
    finally:
        connection.close()


def parse_snapshot(
    blobs: list[Blob],
    snapshot_id: str,
    roots: list[str],
    *,
    timeout: float = 30,
    cache: ParseCache | None = None,
    max_total_facts: int = 500_000,
    metrics: dict[str, int] | None = None,
) -> tuple[list[ParsedFile], list[str]]:
    """A reusable isolated worker with per-file failure recovery and global limits.

    The caller orders changed files first. Cache hits and fresh files consume the
    same global fact budget in that order. A heavy/broken file cannot terminate
    extraction of every remaining file; its worker is replaced within the shared
    wall-clock budget. No repository code or persisted pickle is loaded.
    """
    started = time.monotonic()
    deadline = started + timeout
    parsed: list[ParsedFile] = []
    diagnostics: list[str] = []
    counters = {
        "files_requested": len(blobs),
        "cache_hits": 0,
        "cache_misses": 0,
        "workers_started": 0,
        "facts": 0,
        "files_parsed": 0,
        "unparsed_files": 0,
    }
    context = multiprocessing.get_context("spawn")
    connection: Any = None
    process: Any = None

    def stop_worker() -> None:
        nonlocal connection, process
        if connection is not None:
            connection.close()
            connection = None
        if process is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            process = None

    try:
        for position, blob in enumerate(blobs):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                diagnostics.append(
                    f"Parser deadline reached before {blob.path}; {len(blobs) - position} remaining files were not analyzed"
                )
                counters["unparsed_files"] += len(blobs) - position
                break
            result = cache.get(blob, roots, snapshot_id) if cache is not None else None
            if result is not None:
                counters["cache_hits"] += 1
            else:
                counters["cache_misses"] += 1
                if process is None or not process.is_alive():
                    stop_worker()
                    connection, child = context.Pipe(duplex=True)
                    process = context.Process(
                        target=_worker, args=(child, snapshot_id, roots), daemon=True
                    )
                    process.start()
                    child.close()
                    counters["workers_started"] += 1
                try:
                    connection.send(blob)
                    per_file_deadline = min(deadline, time.monotonic() + 10)
                    while not connection.poll(
                        min(0.25, max(0, per_file_deadline - time.monotonic()))
                    ):
                        if time.monotonic() >= per_file_deadline or not process.is_alive():
                            raise TimeoutError
                    result = connection.recv()
                    if not isinstance(result, ParsedFile):
                        raise ValueError("Invalid parser response")
                    if cache is not None:
                        cache.put(blob, roots, result)
                except (TimeoutError, EOFError, OSError, ValueError):
                    result = ParsedFile(
                        blob.path,
                        module_name(blob.path, roots),
                        diagnostics=[
                            f"{blob.path}: parse error: isolated parser deadline/resource limit reached"
                        ],
                    )
                    stop_worker()
            count = fact_count(result)
            if counters["facts"] + count > max_total_facts:
                diagnostics.append(
                    f"Global structural fact limit reached at {blob.path}; {len(blobs) - position} remaining files were not analyzed"
                )
                counters["unparsed_files"] += len(blobs) - position
                break
            counters["facts"] += count
            counters["files_parsed"] += bool(result.symbols)
            counters["unparsed_files"] += not bool(result.symbols)
            parsed.append(result)
    finally:
        stop_worker()
        if metrics is not None:
            metrics.update(counters)
            metrics["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return parsed, diagnostics


def rebase_parsed(parsed: ParsedFile, snapshot_id: str) -> ParsedFile:
    """Reuse extracted syntax for an identical path/blob, with fresh snapshot IDs.

    Binding resolution is deliberately performed again against each complete
    snapshot: an unchanged import can resolve differently after another file changes.
    """
    cloned = copy.deepcopy(parsed)
    ids = {
        symbol["id"]: stable_id(
            snapshot_id,
            symbol["path"],
            symbol["qualified_name"],
            symbol["start_line"],
            symbol["kind"],
        )
        for symbol in cloned.symbols
    }
    for symbol in cloned.symbols:
        symbol["id"] = ids[symbol["id"]]
        symbol["snapshot_id"] = snapshot_id
        if symbol["parent_id"]:
            symbol["parent_id"] = ids[symbol["parent_id"]]
    scopes = {}
    for old_id, scope in cloned.scopes.items():
        scope["id"] = ids[old_id]
        if scope["parent"]:
            scope["parent"] = ids[scope["parent"]]
        for events in scope["bindings"].values():
            for event in events:
                if event["type"] in ("symbol", "instance"):
                    event["value"] = ids[event["value"]]
        scopes[ids[old_id]] = scope
    cloned.scopes = scopes
    for records in (cloned.calls, cloned.imports, cloned.references, cloned.mutations):
        for record in records:
            record["scope_id"] = ids[record["scope_id"]]
    for attribute in ("assertions", "branches", "returns"):
        setattr(
            cloned,
            attribute,
            {ids[key]: value for key, value in getattr(cloned, attribute).items()},
        )
    return cloned
