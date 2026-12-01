# HENKA Implementation Plan

Prepared 24 November 2026 from the complete HENKA project brief. Updated 25 November 2026 with the implemented budgeted-review and immutable working-source architecture; specialist reviews covered repository analysis, AI evaluation, and application architecture.

The implemented local release and its verified boundaries are recorded in [implementation status](IMPLEMENTATION_STATUS.md). Run instructions are in [README](../README.md).

**Recommendation:** build a Python repository intelligence engine first, expose it through a CLI and FastAPI application, and add bounded LangGraph investigations over its evidence. Keep frontend, backend, and AI code in separate folders in one monorepo. The first release should analyze local Python Git repositories and produce reproducible JSON and Markdown reports. A dashboard follows once the reports are useful and measured.

The principal engineering challenge is accurate, honest dependency resolution in dynamic Python. The principal AI question is whether specialized investigations improve results enough to justify their added cost. Neither should be hidden behind a polished interface.

**1. Product scope and differentiation**

HENKA should make a specific promise: investigate a pinned change, identify supported impact paths, explain potential consequences, and show the evidence and remaining uncertainty. Its initial operating model is a single developer using local repositories. Shared hosting and multiple organizations require a later security and ingestion milestone.

There is substantial existing overlap. CodeQL extracts code relationships and reports query results, including paths; Sourcegraph provides symbol navigation and dependency exploration; Semgrep Code supports cross-file analysis. HENKA should treat these as potential complementary inputs and competitors, rather than claim that graphs or AI code investigation are new. [CodeQL](https://codeql.github.com/docs/codeql-overview/about-codeql/), [Sourcegraph](https://sourcegraph.com/docs/code-navigation), [Semgrep](https://docs.semgrep.dev/semgrep-code/semgrep-pro-engine-intro)

The proposed distinction is the complete change investigation: base versus target behavior, downstream consumers, validation recommendations, a versioned evidence ledger, explicit uncertainty, independent challenges to findings, and measured comparisons among deterministic, single-agent, and multi-agent approaches. This is a product hypothesis to validate with useful reports and benchmarks.

The initial release includes Python structural analysis, direct and bounded indirect consumers, static test discovery, optional AI interpretation, evidence verification, and exports. Python frontend/API/model relationships are included only where supported by explicit rules. JavaScript frontend consumers, arbitrary ORM semantics, reflection, external repositories, and cross-service runtime propagation remain outside the first release. Framework adapters and language adapters expand that boundary later.

**2. Technology decisions**

| Area | Decision | Reason and introduction point |
| --- | --- | --- |
| Python runtime | Python 3.12 initially | Conservative compatibility starting point; verify the complete dependency set in milestone zero. |
| Python dependencies | uv workspace and one lockfile | Separate installable packages with consistent dependency resolution. |
| Shared contracts | Pydantic v2 | Versioned inputs, tool results, findings, reports, and API schemas. |
| Deterministic analysis | Python ast, Git CLI, NetworkX MultiDiGraph | Native Python syntax extraction, immutable Git input, typed relationships with multiple call sites. |
| Lexical retrieval | Bounded snapshot search, with ripgrep where a safe snapshot export is useful | Search must use the pinned snapshot, not the developer's changing worktree. |
| CLI | Typer and Rich | Practical local workflow and readable progress; JSON remains machine-readable. |
| API | FastAPI | Typed HTTP interface and OpenAPI generation. |
| Persistence | PostgreSQL, SQLAlchemy 2, Alembic | Introduce with API/history; use JSON artifacts before this milestone. |
| Background work | Procrastinate with PostgreSQL | Durable jobs without introducing a Redis dependency or writing a queue implementation. |
| AI orchestration | LangGraph StateGraph with bounded specialist nodes | Explicit change-group state, independent critique, bounded follow-up, and checkpointed recovery; provider access remains first-party. |
| Model access | Shared provider interface with OpenAI, Anthropic, and custom local model adapters | Select provider/model through configuration; keep investigation logic provider-independent and record model and prompt versions. |
| Frontend | React, TypeScript, Vite | An application dashboard has no initial server-rendering requirement. |
| Client data and routing | TanStack Query and React Router | Server-state caching, polling, and navigable investigation views. |
| UI styling | Tailwind CSS with accessible reusable components | Small consistent interface; choose component dependencies during the UI milestone. |
| Graph UI | React Flow | Interactive, bounded impact neighborhoods and evidence paths. |
| Semantic retrieval | Optional pgvector plus configurable embeddings | Add only after structural and lexical retrieval are benchmarked. |
| Quality | Pytest, Ruff, mypy; Vitest, Testing Library, Playwright | Focused correctness, integration, and user journey checks. |
| Delivery | Docker Compose and GitHub Actions | Reproducible local application and CI without a cluster requirement. |

uv supports workspace packages with individual manifests and one shared lockfile. Pin compatible Python 3.12 dependencies in that lockfile. LangGraph provides explicit state and control flow without requiring LangChain agent or model wrappers, so existing provider adapters remain independent. [uv workspaces](https://docs.astral.sh/uv/concepts/projects/workspaces/), [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview)

Keep the deterministic CLI install free of LangGraph, embedding models, and frontend tooling. Avoid mandatory graph databases, Redis, Kubernetes, Kafka, GPU services, a separate vector database, or an independent HTTP service for each agent. Add infrastructure only when measured requirements justify it.

**3. Repository layout and dependency boundaries**

This is the target layout. Create directories as their milestone introduces working code; do not populate the repository with empty abstractions.

```text
henka/
├── README.md
├── CONTRIBUTING.md
├── frontend/
│   ├── src/
│   │   ├── app/
│   │   ├── api/generated/
│   │   ├── components/
│   │   └── features/
│   │       ├── investigations/
│   │       ├── findings/
│   │       ├── evidence/
│   │       ├── test-analysis/
│   │       └── impact-graph/
│   ├── tests/
│   ├── package.json
│   └── package-lock.json
├── backend/
│   ├── src/henka_backend/
│   │   ├── api/
│   │   ├── application/
│   │   ├── cli/
│   │   ├── persistence/
│   │   ├── jobs/
│   │   └── bootstrap/
│   ├── migrations/
│   ├── tests/
│   └── pyproject.toml
├── ai_services/
│   ├── src/henka_ai/
│   │   ├── flows/
│   │   │   └── investigation.py
│   │   ├── agents/
│   │   ├── tools/
│   │   ├── providers/
│   │   │   ├── base.py
│   │   │   ├── openai.py
│   │   │   ├── anthropic.py
│   │   │   └── local.py
│   │   ├── prompts/
│   │   ├── budgets/
│   │   └── verification/
│   ├── tests/
│   └── pyproject.toml
├── packages/
│   ├── contracts/
│   │   ├── src/henka_contracts/
│   │   ├── tests/
│   │   └── pyproject.toml
│   └── analysis/
│       ├── src/henka_analysis/
│       │   ├── snapshots/
│       │   ├── parsing/
│       │   ├── resolution/
│       │   ├── changes/
│       │   ├── graph/
│       │   ├── retrieval/
│       │   ├── test_mapping/
│       │   ├── evidence/
│       │   ├── scoring/
│       │   └── reports/
│       ├── tests/
│       └── pyproject.toml
├── benchmarks/
│   ├── fixtures/
│   ├── ground_truth/
│   ├── runners/
│   └── results/
├── docs/
│   ├── HENKA_Project_Brief_for_Codex.md
│   ├── IMPLEMENTATION_PLAN.md
│   ├── IMPLEMENTATION_STATUS.md
│   ├── ROADMAP.md
│   └── adr/
├── infra/docker/
├── scripts/
├── .github/workflows/
├── pyproject.toml
├── uv.lock
├── compose.yaml
└── .env.example
```

`contracts` contains infrastructure-neutral schemas and the few necessary boundary protocols. `analysis` depends on contracts and analysis libraries; it imports neither FastAPI, SQLAlchemy, nor LangGraph. `ai_services` depends on contracts and injected repository tools; it does not import backend database code. `backend` composes analysis, persistence, and the optional AI strategy, injecting the durable graph checkpointer and budget persistence boundary. The frontend consumes generated OpenAPI contracts. These directions prevent circular dependencies and duplicated domain logic.

The CLI and worker call the same application use case. The CLI does not call an HTTP server to analyze a repository. The AI folder represents code ownership and an optional Python distribution; its tasks run inside the investigation worker initially.

**4. Execution architecture**

```mermaid
flowchart TD
    CLI[CLI] --> APP[Investigation application]
    UI[React dashboard] --> API[FastAPI]
    API --> DB[(PostgreSQL and durable job queue)]
    DB --> WORKER[Investigation worker]
    WORKER --> APP
    APP --> SNAP[Immutable base and target snapshots]
    SNAP --> CORE[AST index and dependency resolution]
    CORE --> TRACE[Bounded impact and test analysis]
    TRACE --> LEDGER[Evidence ledger]
    TRACE --> AI[Optional LangGraph investigation]
    AI <--> CHECKPOINT[(PostgreSQL graph checkpoints and budget ledger)]
    AI --> VERIFY[Provenance checks and independent critique]
    LEDGER --> VERIFY
    VERIFY --> REPORT[Versioned JSON and Markdown reports]
    REPORT --> API
```

For the first CLI milestone, execute synchronously and write an artifact bundle. Introduce PostgreSQL, API, and the separate worker when investigation history and asynchronous requests arrive. Long investigations should run outside FastAPI request processing. FastAPI's own guidance distinguishes small background tasks from heavier work that benefits from separate execution. [FastAPI background tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/)

At the API milestone, atomically save an investigation request and enqueue its job using Procrastinate's external-transaction support. Verify connector compatibility in the initial persistence spike. If the selected database adapter cannot share the transaction, use an investigation/outbox transaction and a small idempotent relay rather than an unprotected enqueue after commit. Stage outputs are committed before completion markers. Fence writes by the active attempt/generation ID so a cancelled or expired worker cannot publish after a retry resumes. Retries resume from completed stages rather than repeat the entire investigation. Use bounded retry policies for transient errors. Procrastinate documents shared transactions, persisted retries, and cooperative cancellation. [External transactions](https://procrastinate.readthedocs.io/en/main/howto/production/external_connection.html), [Retries](https://procrastinate.readthedocs.io/en/stable/howto/advanced/retry.html), [Cancellation](https://procrastinate.readthedocs.io/en/main/howto/advanced/cancellation.html)

Treat processing as at least once. Unique investigation/stage/artifact keys prevent duplicate publication. External model requests may still be charged twice after an ambiguous network failure; record such uncertainty instead of promising exactly-once inference.

**5. Immutable Git ingestion**

Resolve requested refs once. Store requested base and target refs, their SHAs, the effective comparison-base SHA, and comparison mode. Support `direct` for comparing exact tips and `merge-base` for branch/PR intent. Default the initial local CLI to direct comparison and make the effective mode visible. Git documents these distinct comparison semantics. [Git diff](https://git-scm.com/docs/git-diff)

Read tracked trees and blobs through fixed Git argument arrays, using NUL-delimited metadata and batched object reads. Do not check out branches, import source, install dependencies, initialize submodules, fetch LFS data, or mutate the user's worktree. Disable external diff, text conversion, pagers, and executable helpers; sanitize the Git environment and account for untrusted repository configuration. Disable partial-clone lazy fetching, using GIT_NO_LAZY_FETCH where supported, and report missing objects instead of implicitly contacting a remote. Maintain explicit size, process-time, and output limits. [Git object access](https://git-scm.com/docs/git-cat-file)

Index both base and target. Deleted functions can disappear from a target-only graph while unchanged consumers still call them. Discover former consumers in the base graph, inspect their target versions, and report whether migration is observed, unresolved, or unsupported. Keep each impact path inside one snapshot; represent cross-snapshot correspondence separately.

Handle additions, deletions, modifications, bounded rename detection, empty diffs, Unicode and unusual filenames, parse failures, binary/oversized files, symlinks, and submodules. Excluded content appears in a scope manifest. Working-tree analysis captures a separately identified immutable bundle before enqueueing, including tracked edits/deletions and explicitly selected safe untracked Python files. Preserve files, index, HEAD, branches, and stash. Reject inconsistent reads, path escapes, symlinks, and sparse/skip-worktree captures. Preview lists included/excluded paths and binds creation to the same capture hash. Workspace evidence uses content hashes and retains the real HEAD anchor instead of inventing a Git commit.

**6. Python intelligence and graph analysis**

Extract functions, async functions, classes, methods, lexical scopes, module initialization, imports and aliases, signatures, defaults, annotations, decorators, call sites, references, test definitions, and assertions. Map removed hunks into base AST spans and added hunks into target spans. Include changes to decorators, module-level configuration, and default expressions. Compare normalized syntax where useful to distinguish comments/formatting from structural changes.

Use snapshot symbol identities based on repository, commit, path, qualified name, and definition span. A separate correspondence record matches definitions across snapshots with a method and certainty. A rename heuristic must not silently turn into a proven identity.

Python AST establishes syntax. A syntactic call is different from a proven runtime target. Resolve lexical bindings, supported imports, aliases, module attribute calls, and straightforward local constructions conservatively. Respect shadowing, reassignment, nested scopes, relative imports, and package layout. Start with conventional source roots and explicit trusted configuration; never import the analyzed package to resolve it.

Every relationship has a resolution state: `resolved_static`, `candidate`, or `unresolved`. Here, `resolved_static` means resolved under documented static assumptions. Dynamic dispatch, decorators, callbacks, monkey patching, dependency injection, reflection, ambiguous inheritance, unknown external packages, and framework magic can remain unresolved. A matching function name or a type annotation alone does not justify a definite call edge.

Record parser-version and supported-syntax limitations. The initial runtime does not automatically parse every future Python grammar. AST source coordinates require care with UTF-8 byte offsets. [Python AST](https://docs.python.org/3.12/library/ast.html)

Use a NetworkX MultiDiGraph per snapshot. Store durable normalized node/edge records or versioned JSON, with NetworkX serving as the in-memory traversal view. Multiple call sites and relationship types can connect the same symbols. [NetworkX graph types](https://networkx.org/documentation/stable/reference/classes/index.html)

Store dependency edges in source-to-dependency direction: `checkout CALLS calculate_discount`. Trace affected consumers in reverse: `calculate_discount ← checkout ← test_checkout`. Use cycle-safe reverse breadth-first traversal, deterministic tie-breaking, and a few shortest explanatory paths. Do not enumerate every simple path. Containment and module imports have separate propagation policies; importing a module does not prove that every contained function is affected.

Initial protective limits: depth 3, 1,000 visited nodes, 5,000 examined edges, and 100 reported consumers. Always return truncation, frontier counts, skipped scope, unresolved relationships, and stop reasons. These limits are starting configurations, not measured performance guarantees.

Expose small interfaces: `SnapshotReader`, `PythonParser`, `ImportResolver`, `CallResolver`, `ChangeMapper`, `ImpactTracer`, `TestMapper`, and `EvidenceValidator`. Introduce protocols at real boundaries; ordinary internal code can remain simple functions and modules.

**7. Test analysis and evidence quality**

Begin with static test discovery and assertion inspection. Identify tests through naming, parsed project configuration, call paths, and resolvable fixtures. Store the method supporting each test relationship. State what assertions appear to validate and which proposed scenario lacks identified validation within the analyzed scope.

Maintain distinct statuses for identified, inspected, recommended, collected, and executed tests. Static relationships do not establish measured line/branch coverage. Aggregate coverage does not identify individual protecting tests. Optional imported coverage must match the snapshot and carry command/environment provenance; per-test contexts can strengthen mapping, while line execution alone still does not prove assertion quality. [Coverage contexts](https://coverage.readthedocs.io/en/latest/contexts.html)

Neither `pytest --collect-only` nor importing `conftest.py` is safe static discovery. Collection loads repository code and plugins, so collection and execution both require the optional execution sandbox. [Pytest plugin loading](https://docs.pytest.org/en/stable/how-to/writing_plugins.html)

For the brief's discount example, the structural engine can identify consumers and tests. AI may explain that callers treating the return as money could be incompatible with a changed contract. The intended unit and existence of a defect require evidence; the report must not invent either from the numeric values alone.

**8. Domain records and publication rules**

| Record | Essential fields |
| --- | --- |
| Repository | ID, registered root or remote identity, ingestion policy, configuration |
| Snapshot | Repository, commit SHA, tree identity, manifest, analyzer/config versions |
| ChangeSet | Requested/resolved revisions, effective base, mode, file/hunk changes |
| Symbol | Snapshot ID, path, qualified name, kind, span, signature, syntax hash |
| Relationship | Snapshot, source/target, type, call site, resolution method/state, assumptions, evidence IDs |
| SymbolCorrespondence | Base/target symbol IDs, matching method, certainty |
| Evidence | Snapshot, blob hash, path, symbol, span, snippet/hash, type, source tool, redaction metadata |
| Claim | Statement, type, evidence IDs, supporting/contradicting links, uncertainty |
| Finding | Claims, category, status, affected paths, conditions, impact/likelihood inputs, action, verification history |
| TestAssessment | Test identity, relationship method, assertions inspected, proposed scenarios, execution status |
| Investigation | Mode, status, stage, versions, limits, usage, artifacts, limitations |
| StageAttempt and Usage | Attempt key, timing, tool/model IDs, tokens, retries, errors, estimated cost |
| Artifact and AuditEvent | URI, checksum, schema version, producer, event sequence and timestamp |

An evidence record is created by trusted tooling. Agents can reference its ID; they cannot invent commit IDs, source spans, graph edges, or executed-test outcomes. Store factual claims separately from interpretations so each can be checked.

Publication has three checks. First verify provenance: correct snapshot, valid coordinates, matching blob/snippet hashes, existing graph edges, and execution artifacts where claimed. Then verify that the cited material supports the particular claim. Finally, use an independent semantic critic to seek counterexamples, migration adapters, guards, and contradictory tests. An existing citation is not sufficient evidence of support.

Application rules assign final statuses. `confirmed` requires a narrow deterministic proof or an appropriate reproducible observation; critic agreement alone is insufficient. `supported-risk` requires a grounded path and plausible consequence under explicit conditions. `hypothesis` remains speculative. `unresolved` preserves insufficient or conflicting evidence. `rejected` remains auditable and is excluded from normal finding counts.

Use impact 1–5 and likelihood 1–5 with the brief's product score and bands: 1–4 low, 5–9 moderate, 10–15 high, 16–25 critical. Preserve inputs, supporting reasons, and rubric version. The multiplication is deterministic; the inputs can still involve judgment. Unknown inputs yield an unscored finding. Test absence must not automatically imply likely failure. Show evidence strength separately using an initial categorical rubric, without pretending it is a calibrated probability.

Reports include revisions and scope; change summary; impact paths; prioritized findings; per-claim evidence; test analysis; validation recommendations; unresolved questions; truncation; parser/framework limits; and duration/model/tool/cost metadata. Empty findings mean none identified within scope, rather than a guarantee of safety. Render JSON, Markdown, and the dashboard from the same report model.

**9. AI strategy and bounded workflow**

Implement three interchangeable strategies: deterministic, single-agent, and multi-agent. Deterministic is the default CLI mode and works without a provider key. Provider/data-transfer policy must be configured before external inference. Select a model using the benchmark; keep provider, model revision, structured-output behavior, latency, and price configuration explicit. M4 single-agent reports remain experimental until independent semantic verification arrives in M5; deterministic provenance checks apply from the first AI run.

Support **OpenAI, Anthropic, and custom local models** from the first AI milestone. Define a shared `ModelProvider` interface for structured generation, tool-call responses, capability discovery, and normalized usage/errors. Implement adapters in `ai_services/src/henka_ai/providers/` as shown above; graph nodes and application code use the interface rather than provider-specific request formats. LangGraph controls scheduling and state; it never opens a separate model, tool, or credential path.

Use configured provider profiles containing provider type, model ID, credential environment-variable reference, endpoint where applicable, timeouts, token limits, and pricing metadata. Select a default profile at deployment and allow an investigation to select an authorized profile; optional role-specific overrides can use a different configured model for the critic. Record the effective profile/model per call. Credentials remain server-side and never appear in reports, frontend responses, or logs.

The custom local adapter initially targets a configurable OpenAI-compatible inference endpoint; other local protocols can add an adapter without changing investigation logic. Local inference runs independently of HENKA, so the application does not require a bundled model server or GPU. Endpoint URLs are deployment-controlled. Capability checks must validate the required tool-calling and structured-output behavior; unsupported combinations fail clearly or use an explicitly configured bounded schema-validation path. Do not assume every model supports the same features.

Provider fallback is opt-in and limited to configured profiles permitted by the repository's data policy. A local-only investigation must never silently send source to a cloud provider. Normalize retryable errors, cancellation, usage, and budgets across all adapters; mark unavailable local token/cost measurements explicitly rather than inventing them.

The implemented workflow is immutable comparison → deterministic indexing → prioritized related change groups → bounded evidence packet → focused analyst → synthesis → independent critic → optional targeted follow-up and fresh criticism → next selected group → source verification and publication. Both AI strategies use this workflow; multi-agent mode can choose a dependency or test specialist for a useful follow-up. Every role shares one investigation budget. Unselected, unsupported, incomplete, oversized, or failed scope remains explicit. A completed review can validly contain no findings.

Keep all six responsibilities from the brief, but activate roles only when useful. Start with a single-agent baseline, then Change Analyst, Dependency Investigator, Test Analyst, and Critic. Use deterministic risk rules and report templates initially. Add specialized Risk Analyst and Impact Synthesizer tasks when evaluating their contribution; more roles do not automatically improve quality. Skip tasks for empty or irrelevant scope.

Compile an actual LangGraph `StateGraph` for both AI strategies in `ai_services/src/henka_ai/flows/investigation.py`. Version-two `InvestigationState` stores compact progress, bounded outputs, review decisions, accounting, and immutable report/packet references. Store sensitive source-bearing payloads once outside repeated checkpoints. `GraphRuntime` holds provider clients, locks, tools, and callbacks without serializing them. Conditional edges permit one targeted follow-up only when another independent verification fits. See [budgeted-review decision](adr/0004-budgeted-change-reviews.md).

The worker injects a PostgreSQL-backed LangGraph checkpointer with one stable thread identity per investigation. Persist graph checkpoints synchronously and retain pending node writes under the current investigation generation fence. Resume interrupted graph execution with the same thread, preserving completed group reviews and pending writes. Bind an immutable identity covering the report, resolved profiles, limits, policy, and graph/prompt versions before reading saved execution state. Procrastinate continues to own job scheduling, worker attempts, leases, and cancellation; LangGraph owns execution within the AI stage. A standalone CLI uses `InMemorySaver`, which supports in-process graph execution but no restart durability. No hosted graph service or cross-investigation memory is required. [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

Agent outputs use strict, bounded Pydantic schemas: `GroupOutput`, `GroupDraft`, `FindingDraft`, `VerificationOutput`, and `VerificationDecision`. Validate again at the application boundary. Provider adapters normalize structured outputs; each graph node validates its result before updating state. Allow one bounded output-repair attempt through the same provider and budget boundary. Graph retries cannot create unmetered model requests.

Controlled tools cover diff retrieval, symbol definitions, callers, dependencies, impact paths, tests, lexical/semantic search, file context, and history. A trusted context supplies repository/snapshot identity. Models supply bounded symbol IDs, queries, and line ranges. Every response includes evidence IDs, scope, truncation, limitations, and a typed error when applicable. No matches, unsupported analysis, and failed retrieval are distinct outcomes.

The critic receives finding claims and evidence, without the investigator's full narrative, and can perform bounded independent retrieval. Preserve rejection/downgrade reasons. This improves independence of assessment without assuming statistical independence between models.

Review policies enforce cumulative ceilings: Quick reviews at most two groups with four inference calls, 16,000 input and 4,096 output tokens; Standard permits four groups, 12 calls, 60,000 input and 12,000 output tokens; Deep permits eight groups, 24 calls, 120,000 input and 24,000 output tokens. Analyst input per request is capped at 4,096 / 8,192 / 12,000 respectively; Quick criticism can use 6,144 to retain the finding and evidence. Per-call output ceilings are 1,024 / 1,536 / 2,048 and shrink for small deployment windows. Every complete prepared request includes source, schemas, tools, and conversation history within input + reserved output + safety margin. Use a matching configured counter or label the conservative UTF-8 fallback. The absolute AI deadline defaults to 180 seconds and monetary ceiling to $2; required cloud pricing/egress policies remain enforced. Local models retain time, token, tool, and call limits without invented monetary prices. Protect independent criticism before dispatch. All retries and repairs share the original aggregate budget; a truncated response fails explicitly instead of repeating the same request.

Reserve estimated input and maximum output usage before dispatch. Persist that reservation before an external request; aggregate input/output tokens, calls, cost, and the original deadline across worker attempts and parallel branches. Keep ambiguous interrupted requests conservatively charged rather than releasing their reservation on restart. Restore the durable budget ledger before resuming graph execution. Checkpoint replay does not guarantee exactly-once provider calls: a worker can stop after the provider accepts a request and before its result is persisted. Stop dispatching on exhaustion, cancel what can be cancelled, and retain verified partial results. Disable agent delegation, broad code execution, unrestricted shell, external browsing, and cross-investigation memory. [LangGraph fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)

**10. API, persistence, and dashboard behavior**

Separate operational status from analysis stage. Statuses are `queued`, `running`, `cancelling`, `completed`, `partial`, `failed`, and `cancelled`. Stages are `resolving`, `indexing`, `tracing`, `investigating`, `verifying`, `reinvestigating`, and `publishing`. Deterministic mode skips irrelevant AI stages. A completed investigation can still carry declared static-analysis limitations; partial means a requested material stage or scope could not complete.

Persist cancellation requests and check them before stages, tools, and model calls. Terminate bounded subprocess groups on deadlines and prevent late results from being published. A provider outage preserves deterministic results. Retry only classified transient failures; unsupported syntax and invalid input do not benefit from blind retries.

Initial endpoints:

```text
POST /api/v1/repositories
GET  /api/v1/repositories
POST /api/v1/investigations                 -> 202 plus investigation ID
GET  /api/v1/investigations
GET  /api/v1/investigations/{id}
POST /api/v1/investigations/{id}/cancel
GET  /api/v1/investigations/{id}/findings
GET  /api/v1/investigations/{id}/graph        -> bounded neighborhood or path
GET  /api/v1/investigations/{id}/evidence/{evidence_id}
GET  /api/v1/investigations/{id}/report?format=json|markdown
```

Use cursor pagination, stable ordering, bounded graph queries, typed errors, and idempotency keys for creation. Evidence reads verify investigation ownership and return immutable source excerpts. Generate TypeScript API types; check drift in CI. Start progress updates with polling; add SSE if the product needs it.

Build the UI around a real investigation: register a permitted repository, select revisions/mode, see progress, inspect findings, follow evidence, and export. Then add history, filtering, test recommendations, and the graph. Each finding shows conditions, evidence strength, score inputs, and verification status. Tests retain their actual inspection/execution status.

The graph initially opens a selected change/finding with a small neighborhood. Support incremental expansion, direct/indirect paths, explicit unresolved relationships, and separate base/target views. Paginate large lists and memoize appropriate graph components. Never render the entire repository graph by default. [React Flow performance](https://reactflow.dev/learn/advanced-use/performance)

**11. Security and deployment boundaries**

Repository content, documentation, comments, tool outputs, and imported artifacts are untrusted data. They must not become agent instructions. Prompt wording helps, but capability restrictions, scoped reads, schema validation, and publication checks enforce the boundary.

Use registered repository roots and snapshot-bound reads; reject path traversal and avoid following repository symlinks. Apply source byte limits and parser/graph subprocess resource bounds. Redact likely credentials before external model calls and mark redacted evidence without losing local hashes. Redaction is best effort; provider policy determines whether source egress is permitted. Disable automatic framework telemetry that would transmit source or prompts unless explicitly configured.

The local API binds to loopback, requires a local access token, limits allowed origins, and never accepts arbitrary server filesystem paths from an untrusted browser. Hosted ingestion uses a registered clone or upload workflow; a path on a user's laptop is not a path on a hosted server. Escape source rendering and sanitize report Markdown.

Optional test execution uses disposable nonroot isolation, read-only source, writable scratch space, no model/host credentials, no host Docker socket, no network by default, and CPU/memory/process/time limits. Dependency preparation is a separately controlled step using pinned prebuilt environments. A failed setup is reported as an execution failure, not an application regression. Hostile multi-tenant execution needs stronger isolation and a separate release gate; ordinary containers alone do not establish that guarantee. [Docker security](https://docs.docker.com/engine/security/)

Start deployment with API, worker, PostgreSQL, and the built frontend/reverse proxy, sharing a managed artifact volume. Store artifact checksums and metadata in PostgreSQL. Add object storage when moving to multiple hosts. Define retention and cleanup policies, keeping published audit metadata while expiring disposable workspaces. Multi-user deployment adds authenticated identities, organization/repository authorization, quotas, credential lifecycle, backup/restore checks, and isolation tests before release.

**12. Performance and codebase optimization**

Optimize the work performed before changing languages or introducing services. Parse each unique blob once using a key of blob hash, parser version, and extraction configuration. Resolve bindings separately because unchanged files can resolve differently when another module changes. Cache deterministic tool results by snapshot, tool version, and arguments.

Use batched Git object reads; bounded reverse traversal; ranked context packs; deduplicated evidence snippets; lazy source reads; selective specialist activation; and small structured outputs. Parse/index in bounded subprocesses outside the API event loop. Keep model concurrency low and enforce one global budget.

Begin with structural and lexical retrieval. Add embeddings only if an ablation shows useful discovery improvements. Semantic similarity remains a discovery signal and never becomes a confirmed dependency edge. Evaluate retrieval relevance before enabling a reranker or a local model that brings a large runtime dependency.

Defer full incremental graph updates until a full rebuild is correct. Then invalidate import/export dependents and compare incremental output against full-rebuild output on the same snapshots. Keep full rebuild as the reference implementation.

Record cold/warm indexing time, peak memory, graph size, resolution rate, truncation, retrieval latency, model cost, and report latency on declared machines and repositories. Establish a measured baseline in milestone one and regression budgets after it. Avoid claiming support for million-line repositories before testing them.

**13. Evaluation from the first milestone**

Create 30 controlled changes across independent repository/template families, starting with a small seed set in milestone zero. Include signature and return-contract changes, exceptions, deleted/moved symbols, aliases and shadowing, indirect consumers/cycles, schema/config changes, test scenarios, dynamic dispatch, and at least six benign controls. Some cases must have deliberately unresolved ground truth.

Ground truth distinguishes structural relationships, potentially affected components, demonstrated regressions, relevant tests, validation recommendations, and known uncertainty. Pin fixture histories and keep annotations outside investigator-accessible repository tools. Framework cases are adapter milestones and are scored separately from the supported generic Python subset.

Split by repository/template family and mutation lineage: 18 development, six validation, six locked holdout cases. Tune on development, use validation to select a release candidate, and report holdout once. Grouping matters more than the exact counts. Grow the external set after initial learning; 30 cases cannot establish broad superiority.

Compare deterministic, single-agent, and multi-agent strategies on the same snapshots and tools. Use the same model configuration where applicable and compare both matched aggregate budgets and practical chosen configurations. Repeat AI runs at least three times per scenario. Macro-average by scenario and publish variability, rather than let one large fixture dominate.

Run shared provider contract tests against OpenAI, Anthropic, and local adapters, covering structured outputs, tool-call normalization, capability failures, retries, cancellation, redaction, and usage reporting. Use recorded or mocked responses in ordinary CI and opt-in live smoke tests for configured endpoints. Report benchmark results by provider/model; keep provider selection fixed within each strategy comparison.

Measure impact precision/recall, complete-path correctness, finding precision, false positives on benign changes, citation validity, substantive claim support, test recommendation relevance, appropriate abstention, overstatement, completion rate, median/p95 latency, calls, tokens, and cost. Freeze supported-case membership before evaluation. Abstention, truncation, and failed runs still count as recall misses for expected in-scope impacts; report abstention and completion separately. Human rubric review is the reference for substantive support; a second reviewer adjudicates a sample. An LLM judge can assist but is not the sole authority.

Provisional quality gates, to ratify before tuning: all published evidence references valid; zero fabricated execution claims; at least 85% impact precision and 80% recall on the explicitly supported controlled subset; at least 95% manually judged support for published factual claims. Report difficult cases and abstentions separately. These are proposed targets, not achieved results.

Promote multi-agent mode only when it provides useful measured gains over the single-agent baseline at acceptable cost and latency. A five-percentage-point recall gain with no more than a two-point precision loss is an initial investigation target, not a statistically established requirement or guarantee. Run ablations for critic, graph traversal, semantic retrieval, specialization, and reinvestigation. Retain rejected findings to measure what verification actually changes.

**14. Delivery milestones and acceptance**

| Milestone | Deliverable | Acceptance gate |
| --- | --- | --- |
| M0 Foundations | Dependency compatibility spike, package boundaries, contract draft, fixture builder, seed cases, CI | Deterministic package imports without LangGraph; locked dependencies resolve; fixtures create reproducible Git histories. |
| M1 Snapshot and syntax engine | Local CLI, pinned comparison, both snapshots, changed files/symbols, imports/calls, diagnostics, JSON/Markdown | Correct supported changed-symbol fixtures, valid source evidence, unchanged user worktree, no repository execution or external network. |
| M2 Deterministic impact MVP | Conservative resolution, reverse paths, static tests, rule-based findings, scope-aware reports | Expected supported edges/paths; cycles bounded; dynamic cases remain explicit; first deterministic benchmark results published. |
| M3 Application persistence | FastAPI, PostgreSQL schema/migrations, artifacts, durable jobs, cancellation and recovery | Request returns 202; completed stages survive restart; retry cannot duplicate report publication; access/path restrictions tested. |
| M4 Single-agent baseline | OpenAI, Anthropic, and custom local adapters; shared provider interface; typed tools/outputs; global budgets; change/risk interpretation | All three adapters pass shared contract tests; provider selection requires no investigation-code changes; local-only policy prevents cloud fallback; fabricated evidence rejected; provider failures produce useful partial output; usage recorded. |
| M5 Multi-agent verification | Checkpointed LangGraph specialists, independent critic, one reinvestigation, complete audit | Every published claim passes its required checks; interrupted group reviews resume under their original budget; stale/cancelled workers cannot checkpoint or publish; rejected/downgraded history retained; matched baseline comparison available. |
| M6 Dashboard release | Real history/detail/evidence/test views, bounded graph, exports | End-to-end investigation from registered fixture repo to evidence and export; accessible navigation and actual execution labels. |
| M7 Retrieval and indexing improvements | Blob reuse, measured hybrid retrieval, optional pgvector, incremental prototype | Retrieval/latency/cost comparison and ablations; incremental output matches full rebuild; no semantic links mislabeled as dependencies. |
| M8 GitHub integration | GitHub App PR input, signed webhooks, revision-aware analysis, optional report/check output | Delivery deduplication, least-privilege installation scope, head-SHA race protection, source ingest isolation; writing enabled only by configuration. |
| M9 Optional execution and expansion | Sandboxed collection/tests, coverage provenance, framework/language adapters | Isolation and resource tests; setup/runtime failures distinguished; adapter-specific benchmark gates; no unsupported generic completeness claims. |

Evaluation, security checks, and documentation run through every milestone. M7–M9 extend the initial product and must not delay a useful M2 CLI. Multi-user hosting is a separate deployment gate, rather than an implicit capability of the local dashboard release.

Planning estimate for one experienced full-time engineer: approximately 3–5 weeks to a credible deterministic CLI, 10–16 weeks to a measured AI-enabled local dashboard, and a further 4–8 weeks for selected integrations and execution hardening. These are scope-based estimates with substantial uncertainty around resolver accuracy and sandbox requirements. Revise after M1 measurements; AI coding assistance does not remove review and evaluation work.

**15. First implementation slice**

Begin with M0 and M1, keeping AI and frontend implementation deferred until the deterministic path works. The first command is:

```bash
henka analyze \
  --repo ./sample-ecommerce \
  --base main \
  --target feature/discount-update \
  --comparison direct \
  --mode deterministic \
  --output ./artifacts/discount-update
```

Its bundle contains `manifest.json`, `report.json`, and `report.md`. The manifest pins input/version/configuration identity; the report has a schema version and scope diagnostics. Timing/run IDs can vary, but substantive output should remain stable for the same pinned input and configuration.

The initial fixture gate covers direct/indirect consumers, removed functions with surviving callers, a renamed file, aliases/relative imports/shadowing, recursion, nested/duplicate names, unresolved dynamic calls, parse errors with surviving valid modules, Unicode/unusual filenames, an empty diff, import-side-effect traps, and excluded symlink/submodule/oversized content. Verify exact supported edges and evidence locations, not merely that a report file exists.

After M1, demo the discount example with real cited source, publish baseline limitations, and use M2 to improve resolution and test mapping. At each milestone, keep a working command, run relevant tests, record evaluation changes, and document material decisions in short ADRs. The delivered implementation and verification are recorded in the linked implementation status.
