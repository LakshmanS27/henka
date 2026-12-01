# HENKA deterministic analysis

`henka-analysis` investigates committed or captured working Python changes without importing the
analyzed package, collecting tests, installing dependencies, checking out branches,
or invoking an LLM. The CLI and background worker use this same engine. Its only
runtime package dependencies are shared HENKA contracts and NetworkX.

## Analyze and render

```python
from pathlib import Path

from henka_analysis import analyze, render_markdown, verify_report
from henka_contracts import AnalysisLimits, AnalysisRequest

report = analyze(
    AnalysisRequest(
        repo="/absolute/path/to/repository",
        base="main",
        target="feature/change",
        comparison="direct",  # or merge-base for branch/PR intent
        source_roots=[".", "src"],
        limits=AnalysisLimits(max_depth=3, max_consumers=100),
    ),
    progress=lambda stage: print(stage),
)

errors = verify_report(report, repo=report.repository_path)
if errors:
    raise ValueError(errors)

Path("report.json").write_text(report.model_dump_json(indent=2))
Path("report.md").write_text(render_markdown(report))
```

Invoke this code from an importable module with the usual
`if __name__ == "__main__":` guard when writing a standalone script: parsing uses a
separate spawned Python process. The installed HENKA CLI already handles this.
The progress callback runs between stages and may raise to cancel the operation.
The backend additionally runs the entire deterministic engine in a killable child.

Requested refs are resolved once into commit IDs. Direct mode compares the exact
tips. Merge-base mode compares their common ancestor with the target. Both
snapshots remain separate throughout indexing, path traversal, evidence, and
reporting. A deleted function's former consumers can therefore remain visible even
when its target-side references no longer resolve.

## Working changes

```python
from henka_analysis import capture_working_tree, preview_working_tree

preview = preview_working_tree("/absolute/repository", base="HEAD")
request = AnalysisRequest(
    repo="/absolute/repository",
    base="HEAD",
    source_mode="working-tree",
    untracked_paths=["new_module.py"],
)
bundle = capture_working_tree(request)
report = analyze(request, working_capture=bundle)
assert verify_report(report, working_capture=bundle) == []
```

Tracked membership comes from the index; bytes come from the filesystem, combining
staged and unstaged edits. Only explicitly selected, nonignored untracked paths
are admitted. The base can be HEAD for uncommitted edits alone or an earlier
branch/commit to include committed feature work. The working target must be HEAD.
No commits, stashes, index entries, or source files are written.

Every source ancestor is opened without following symlinks. Files are checked
before/after reads and revalidated at capture end; observed source/index/HEAD
races fail capture. Secret paths, recognizable credential content, binary data,
symlinks, unsupported encodings, and excess source are excluded explicitly.
Secret detection is conservative and best effort, not a guarantee that arbitrary
source contains no credentials. Non-Python changes have metadata but no inferred
behavioral dependencies.

The portable bundle uses bounded JSON/base64, source blob hashes, and a canonical
manifest hash. Persist it only in deployment-owned private storage; the backend
also pins its artifact checksum. Workers replay those bytes without accessing the
mutable workspace, even if it has moved or disappeared. Workspace snapshots and
evidence are explicitly tagged; their commit SHA is the real HEAD anchor, while
`workspace_hash` identifies the captured content. It never claims the edits were
committed. Preview returns the same capture hash for the same selected input.

`RepositoryTools(report, working_capture=bundle)` reads the same frozen source.
Workspace evidence verification requires that bundle and never falls back to
reading HEAD or the live filesystem.

## Persistent syntax cache

```python
report = analyze(request, working_capture=bundle, parse_cache="/private/henka-cache")
```

`ParseCache` stores snapshot-neutral extraction in atomic, bounded JSON files.
Keys include extractor version, Python minor version, source blob, path, and
source roots. Entries have checksums and are never unpickled. Invalid or unavailable
cache data falls back to extraction. The directory must be private and worker-owned;
a path inside the analyzed repository is disabled before creating it. Binding
resolution always runs against the selected snapshot. Cold and warm runs use the
same extraction budgets and source priority, preserving substantive results.

Changed files receive parsing priority in both snapshots. A reusable isolated
worker handles files individually and can be restarted after a difficult file,
so one exhausted file does not discard every later file. Global limits remain
visible through scope diagnostics. Reports expose parser/cache metrics, stable
related-change groups, and `incomplete_changes` with explicit unknown correspondence.

## Supported relationships

- Module, function, async function, class, method, and nested definition extraction.
- Import aliases, absolute/relative imports, conventional `src` layouts, and bounded
  re-export lookup under configured source roots.
- Direct lexical calls and qualified module calls when their bindings are resolved.
- Explicit local class construction and ordinary method lookup under documented
  static assumptions.
- Class base relationships and module-level configuration/data references at module
  granularity.
- Lexical shadowing, parameters, local assignment, exception bindings, and match
  capture bindings. Calls before a local binding are not treated as resolved.
- Observed attribute monkeypatches downgrade corresponding calls to candidates.
- Related test functions and direct assertions found through bounded reverse paths.

Every relationship is `resolved_static`, `candidate`, or `unresolved`.
`resolved_static` means resolution under the recorded assumptions, rather than a
proof of runtime execution. `self.method()` dispatch remains a candidate because a
subclass can override it. Decorators, inheritance/metaclass behavior, ambiguous
rebinding, and dynamic callable expressions preserve uncertainty.

The graph stores caller-to-dependency edges. Report paths deliberately run in the
opposite direction: changed symbol, direct consumer, indirect consumer. Every path
stays inside its declared snapshot. Containment edges describe structure and do
not themselves propagate impact. Cycles are visited once per seed; traversal does
not enumerate all possible paths.

Identical path/blob syntax is reused across snapshots, with every symbol and scope
identity rebased. Binding resolution runs again against each snapshot because an
unchanged import can acquire a different meaning after another file changes.

## Evidence and publication checks

Evidence comes from pinned Git blobs and includes their object IDs, commit context,
exact source lines, excerpt hashes, and producing tool. Git object content hashes
are recomputed before use. Call sites on the same source line retain distinct
relationship IDs. Definitions with duplicate qualified names retain separate IDs;
cross-snapshot correspondence is explicitly marked ambiguous.
Actual changed hunks are also cited with nearby context, including edits beyond
the definition header excerpt. Clipped or omitted changed evidence is recorded
as incomplete; it is not silently presented as fully reviewed source.

`verify_report(report)` checks references, hashes, snapshot membership, path
direction, score/band consistency, and execution-artifact requirements. Passing
`repo=` additionally rereads the actual pinned blobs and checks source coordinates
and excerpt content. The current publication policy rejects AI-confirmed findings
and redacted source evidence without a trusted audited transformation.

These checks establish provenance and structural consistency. They do not prove
that arbitrary natural-language claims are supported or that a runtime regression
exists. Conditional deterministic risks remain conditional. AI semantic review is
an optional separate package.

## Read-only repository tools

```python
from henka_analysis import RepositoryTools

tools = RepositoryTools(report)
matches = tools.find_symbol("calculate_discount")
target = next(snapshot for snapshot in report.snapshots if snapshot.label == "target")
excerpt = tools.get_file_context(target.id, "pricing.py", 1, 30)
search = tools.search_repository("calculate_discount", snapshot_id=target.id, limit=20)
```

Tools return versioned `ToolResult` envelopes with evidence IDs, truncation,
limitations, and explicit errors. Source reads and lexical search use the immutable
snapshot even if the worktree changes. New excerpts are added to the report's
evidence ledger. The facade also supports changed files/symbols, definitions,
callers, dependencies, recorded impact paths, and related tests. `get_diff` supplies
structural old/new excerpts and labels that scope explicitly.

There is no shell tool. Semantic search, broader Git history, coverage retrieval,
and test execution return explicit unsupported/disabled results until their
separate integrations supply those capabilities. Static test inspection is never
reported as execution or measured coverage.

## Protective limits

Default request limits are 5,000 Python files, 500,000 bytes per file, 50 MB per
snapshot, depth three, 1,000 visited impact nodes, 5,000 examined impact edges,
100 reported consumers, and a 120-second analysis budget. `AnalysisLimits` defines
validated configurable bounds.

Additional fixed protections include:

- Bounded Git stdout/stderr and per-command deadlines; process groups are killed
  on timeout or excess output.
- No inherited Git configuration environment, replace refs, executable diff/text
  helpers, or allowed remote transports. Exact selected repository paths are
  supplied as command-local safe directories for read-only Docker mounts.
- A parser child with 768 MiB address-space and 30-second CPU limits, cleared host
  environment, 150,000 AST nodes per file, depth 100, and 100,000 extracted facts
  per file. Per-file wall time is ten seconds; the reusable worker can be replaced
  within the remaining investigation budget. Each snapshot retains at most
  500,000 facts, with changed files first.
- Exclusion of source lines larger than 16 KiB; source excerpts limited to 80 lines
  and 16 KiB; total evidence excerpts limited to 20 MB.

Skipped source, parse diagnostics, graph frontiers, and stop reasons appear in the
report. Evidence exhaustion omits uncitable results and marks scope truncated.
Unavailable syntax on an existing snapshot is not reinterpreted as proof that
every definition was added or deleted. Useful completed analysis remains available
where the input itself is readable.
Impact traversal shares work across related changed groups and both snapshots
before allowing one high-fanout change to consume the complete budget. Related
validation hypotheses are grouped; changes to test helpers do not produce
production missing-test warnings. This suppression does not establish coverage.

## Immutable export for optional execution

```python
from pathlib import Path
from henka_analysis.snapshots.git import GitRepository

reader = GitRepository("/absolute/path/to/repository")
manifest = reader.export_snapshot(
    "pinned-commit-sha",
    Path("/managed/private-parent/empty-source-directory"),
)
```

Export reads all regular tracked blob bytes, including non-Python fixtures and
configuration. It does not apply Git archive attributes, checkout filters, LFS
fetching, or executable bits. The destination must be empty. Limits fail before
writing source, and the manifest records skipped symlinks/gitlinks and exported
blob IDs. Default export bounds are 20,000 files, 10 MB per file, and 100 MB total.

Exported files are mode `0444`; the export root and its subdirectories are `0755`
so a nonroot container can read a bind mount. Keep their managed parent private
on the host. Export alone is not an execution sandbox: the optional backend runner
owns network isolation, resource limits, credentials, cancellation, and cleanup.

## Known limitations and validation

The engine does not construct a sound or complete Python runtime call graph.
Reflection, dynamic imports, callbacks, plugin wiring, advanced dataflow, complex
comprehension scopes, framework/ORM relationships, and cross-repository consumers
remain incomplete. Parsing supports the running Python grammar; newer unsupported
syntax produces diagnostics. Non-Python changes are listed without inferred
behavioral dependencies. Tests may exist outside discovered static relationships.

The package tests cover snapshot immutability, deletions/renames, aliases and
shadowing, cycles, dynamic dispatch, corrupt evidence, hostile Git helper settings,
missing promisor objects, source/resource limits, exports, and publication checks.
Run `uv run pytest packages/analysis/tests` from the workspace. Controlled benchmark
definitions, ground truth, saved results, and the optional matched AI runner live
in `benchmarks/`. Their small fixture-set results do not establish broad repository
accuracy or superiority over existing tools.
