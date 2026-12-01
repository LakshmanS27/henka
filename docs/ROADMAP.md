# HENKA: project status and contributor roadmap

Reviewed: **1 December 2026**. This roadmap is based on the source tree and the [recorded implementation verification](IMPLEMENTATION_STATUS.md). It proposes future work; the items below have not been implemented merely by appearing here. No release dates or contributor assignments are implied.

## Current status

**HENKA is a functional, local-first MVP for evidence-backed Python change analysis.** It has a usable application and CLI. AI review remains experimental, and the application targets a trusted local workspace rather than a shared production service.

| Area | Available now | Current boundary |
| --- | --- | --- |
| Change inputs | Pinned Git comparisons and immutable captures of tracked working edits/deletions plus explicitly selected untracked Python files | Working capture requires a full checkout; unsupported and unsafe source is excluded or reported |
| Repository analysis | Python AST indexing, conservative relationship resolution, bounded impact traversal, static test/assertion discovery | Dynamic behavior, framework conventions, and other languages are not comprehensively resolved |
| Evidence | Snapshot/content identities, cited source, provenance checks, findings, graph, test observations, Markdown/JSON exports | Static evidence does not prove runtime behavior, a defect, or executed test coverage |
| AI | LangGraph analyst/critic workflow; OpenAI, Anthropic, and local adapters; complete-request accounting; Quick/Standard/Deep budgets | Budgeted groups are selected; substantial scope can remain deferred; model output is not consistently reliable |
| Efficiency | Persistent parsing facts, scoped analyst-result caching with fresh criticism, compact checkpoint references | Dependency resolution is recomputed; persistent incremental graph maintenance is future work |
| Application | React/TypeScript dashboard; FastAPI API/CLI; PostgreSQL, durable workers, cancellation/recovery, Adminer, Docker Compose | Shared-user authentication, repository authorization, and tenant isolation are future work |
| Integrations | GitHub read-only ingestion and optional explicit isolated test execution | Live GitHub account behavior needs deployment validation; PR publication and test coverage ingestion are not delivered |

The latest **recorded** verification is from **25 November 2026**: 217 Python tests, 10 frontend tests, and three browser journeys passed. This documentation review did not rerun those suites, check live services, or invoke a model. See [implementation status](IMPLEMENTATION_STATUS.md) for the exact scope and limitations of those results.

The earlier local-model test completed one analyst/critic review with an AI finding, while later Quick repeats failed format/output limits. The successful run reviewed only one of 190 groups; it did not establish full-repository AI coverage. Controlled benchmark scores likewise do not establish general defect-detection accuracy. Improving useful, reliable review coverage is the first engineering priority.

## What HENKA can become

1. **A dependable change-review tool for individual developers:** understand uncommitted changes, inspect affected consumers and tests, and request a review whose scope and cost are explicit.
2. **An evidence-backed pull-request assistant:** produce reproducible CI reports, explain relevant behavior changes, and suggest specific validation without overwhelming reviewers with unsupported warnings.
3. **A repository and contract intelligence platform:** trace supported API, model, and frontend/backend relationships across languages, retaining the distinction between observed relationships and hypotheses.
4. **An optional team product:** add access control, retention policies, auditability, and deployment isolation once local analysis and evaluation are dependable.

The value should come from supported impact explanations, useful validation, and predictable resource use. More agents, larger prompts, or another database are useful only when measurements justify them.

## Choosing work

Code locations below are relative to the repository root.

Read [CONTRIBUTING.md](../CONTRIBUTING.md) for setup, checks, and pull-request expectations. Reference a roadmap ID when proposing an issue or PR; these IDs are planning references, not existing GitHub issue numbers. All items are proposed and unassigned.

| Priority | Outcome | Suggested order |
| --- | --- | --- |
| P0 | Trustworthy AI output, useful coverage, reproducible evaluation, contribution readiness | HENKA-01 through HENKA-04 |
| P1 | Faster repeated analysis, better coverage control, clearer validation and CI results | HENKA-05 through HENKA-09 |
| P2 | Framework, language, editor, and deployment extensions | HENKA-10 through HENKA-14 |

Small documentation, accessibility, diagnostics, and regression-test contributions can proceed alongside these priorities. Coordinate contract and workflow changes before implementing a large PR.

## P0: reliability and contribution readiness

### HENKA-01 — Establish reliable local-model output contracts

- **Problem:** accepted provider requests can still return missing fields or truncated output. Increasing budgets alone does not establish reliability.
- **Work:** add an explicit, bounded capability diagnostic for configured structured-output modes; distinguish unsupported schemas, invalid fields, refusal, reasoning/output exhaustion, and transport failures. Improve concise output instructions using reviewed examples and measure repeated runs.
- **Start:** `ai_services/src/henka_ai/providers/`, `agents/runner.py`, `review/context.py`, `config.py`, and `ai_services/tests/`.
- **Done when:** diagnostics report what was actually tested; repeated evaluation records valid completion, critic completion, useful claims, truncation, tokens, and latency. Invalid/truncated output never becomes reviewed coverage. No silent cloud fallback, weakened schemas, or unmetered retries.
- **Depends on:** coordinate evaluation definitions with HENKA-03. Provider-specific changes may be developed independently.

### HENKA-02 — Improve useful review coverage within a fixed budget

- **Problem:** a valid review of a small helper is not a review of a large change. A budget ceiling must not hide important unexamined scope.
- **Work:** evaluate group prioritization and splitting against production impact, packet fit, and dependencies; make the selection strategy explainable; identify cases where the bounded candidate search misses useful groups.
- **Start:** `ai_services/src/henka_ai/review/groups.py`, `review/policy.py`, `review/__init__.py`, and `flows/investigation.py`.
- **Done when:** matched-budget tests show which important changes are reviewed, partly reviewed, or deferred; mandatory changed hunks and counterevidence remain intact; independent verification stays reserved. Report supported findings and covered scope alongside cost rather than claiming savings from skipped work.
- **Depends on:** HENKA-03 for quality comparisons; HENKA-01 for live completion measurements.

### HENKA-03 — Expand evaluation beyond synthetic structural cases

- **Work:** add redistributable historical changes and independently reviewed claim labels; define annotation instructions for supported, contradicted, conditional, and unsupported findings. Compare deterministic, single-agent, and multi-agent strategies under matched configurations and budgets.
- **Start:** `benchmarks/fixtures/scenarios.py`, `benchmarks/ground_truth/`, `benchmarks/runners/run.py`, and `benchmarks/README.md`.
- **Done when:** results retain failures and abstentions, report false positives and review coverage, separate structural resolution from semantic claim quality, and record model/configuration versions and repeated-run variability. Ground truth is inaccessible to model tools. Private reports are not committed as benchmark inputs.
- **Constraint:** use development cases for tuning; preserve the existing holdout. New evaluation splits and any final holdout run need an explicit evaluation plan.

### HENKA-04 — Prepare a reproducible public contribution workflow

- **Work:** maintainers choose and add a license (none is present in this snapshot), define release/versioning and issue triage practices, and provide sanitized issue/PR templates and troubleshooting examples. Review publication inputs for local configuration and source-bearing artifacts.
- **Start:** root documentation, `.github/`, `scripts/setup_local.py`, and configuration examples.
- **Done when:** a fresh contributor can run the demo without provider credentials; install/check commands match CI; maintainers document the project's contribution and licensing choices. Keep lockfiles, migrations, generated API contracts, and fixture-generator code available in Git.
- **Ownership:** licensing and publication decisions belong to maintainers; contributors can prepare documentation and templates.

## P1: performance, review control, and integrations

### HENKA-05 — Add correct incremental dependency indexing

- **Work:** extend existing parse-fact reuse with dependency invalidation for changed blobs, imports, re-exports, source-root changes, renames, and deletions. Measure memory and stage time on larger repositories before selecting persistent storage.
- **Start:** `packages/analysis/src/henka_analysis/parsing/cache.py`, `resolution/resolver.py`, `engine.py`, and `graph/impact.py`.
- **Done when:** warm incremental results match a clean full analysis for the same snapshots, including unresolved edges and scope limits. Benchmarks report cold/warm latency and memory; one large file cannot starve unrelated changes.
- **Depends on:** a regression corpus from HENKA-03. Parse-cache maintenance can start immediately.

### HENKA-06 — Let users inspect and continue deferred review scope

- **Work:** show changed definitions, grouping reasons, estimated packet fit, and deferred reasons before review where information is available. Add explicit group selection or continuation as a new linked investigation.
- **Start:** `frontend/src/features/investigations/`, `backend/src/henka_backend/application/preview.py`, `api/schemas.py`, and AI review planning.
- **Done when:** selected scope is visible, stale source previews are rejected, and continuation binds to immutable source with its own explicit budget. Completed/failed earlier reviews stay intact; no hidden automatic spending or misleading cumulative coverage.
- **Depends on:** HENKA-02 for selection semantics; changes span API contracts and UI.

### HENKA-07 — Connect executed tests and coverage to evidence

- **Work:** ingest explicitly supplied test/coverage artifacts with snapshot and tool identities; connect measured execution to changed code and keep it separate from static test discovery.
- **Start:** `backend/src/henka_backend/application/sandbox.py`, `packages/analysis/src/henka_analysis/test_mapping/`, `packages/contracts/`, and the frontend test-analysis feature.
- **Done when:** missing, stale, failed, and incompatible artifacts are distinguished; branch/line observations are labeled accurately; no tests execute during default analysis. Existing isolation and user opt-in remain enforced.

### HENKA-08 — Publish useful CI and pull-request reports

- **Work:** add an opt-in CI workflow/report artifact and, separately, GitHub check/comment publication with minimal permissions. Update one stable check/comment per comparison and bound large reports.
- **Start:** `backend/src/henka_backend/integrations/`, `packages/analysis/src/henka_analysis/reports/`, `.github/workflows/`, and CLI commands.
- **Done when:** fork PRs do not receive deployment secrets, repeated deliveries are idempotent, publication can be disabled, and summaries distinguish partial analysis, model failure, and supported findings. Validate behavior in a disposable GitHub installation; mocked contracts alone are insufficient.

### HENKA-09 — Add retention, export, and storage maintenance

- **Work:** define retention for source captures, reports, checkpoints, review caches, and immutable payloads; add explicit deletion/dry-run cleanup and backup/restore documentation.
- **Start:** `backend/src/henka_backend/persistence/`, `application/artifacts.py`, `application/sources.py`, migrations, and CLI commands.
- **Done when:** cleanup never removes payloads referenced by active or retained investigations, respects generation fences, and handles concurrent workers. Test restore and dry-run behavior. Private source cannot leak through diagnostic bundles.

## P2: broader intelligence and team use

### HENKA-10 — Add evidence-backed Python framework adapters

- **Work:** choose one concrete adapter, such as FastAPI/Pydantic API contracts or Django/SQLAlchemy model relationships; specify exactly which bindings it supports before implementing it.
- **Start:** analysis parsing/resolution, shared contracts, and dedicated fixture families.
- **Done when:** representative examples include unsupported/dynamic cases, every new edge has source evidence and a resolution category, and downstream regressions are evaluated. Framework conventions alone do not become proven runtime dependencies.
- **Depends on:** HENKA-03; coordinate schema extensions with HENKA-05.

### HENKA-11 — Introduce a language-adapter boundary and JavaScript/TypeScript support

- **Work:** extract a language-neutral symbol/relationship interface while preserving the Python pipeline; add bounded JS/TS parsing, imports/exports, and supported call bindings. Evaluate frontend-to-backend contracts as a later adapter.
- **Start:** `packages/analysis/`, `packages/contracts/`, and benchmark fixtures.
- **Done when:** Python behavior stays compatible, mixed-language reports preserve source identity and uncertainty, unsupported syntax is explicit, and processing does not execute analyzed packages or require installing their dependencies.
- **Depends on:** HENKA-03 and an adapter design review. Do not begin with an all-language rewrite.

### HENKA-12 — Improve repository exploration and editor navigation

- **Work:** add read-only symbol/caller/test lookup from a pinned investigation and editor navigation to evidence. An editor integration can then preview working changes and open the existing dashboard.
- **Start:** `packages/analysis/src/henka_analysis/retrieval/`, backend API, frontend evidence/graph features, and a separately proposed editor package.
- **Done when:** queries stay within the selected snapshot and bounded neighborhoods; file links cannot escape the registered repository; working evidence is identified as captured content. No implicit source upload or analysis-triggered edit.
- **Depends on:** stable retrieval contracts; group review controls in HENKA-06 are complementary.

### HENKA-13 — Evaluate persistent semantic retrieval

- **Work:** compare existing structural/lexical retrieval and optional bounded embeddings before adding persistent vector storage. Prototype only if retrieval-quality and repeated-analysis measurements justify it.
- **Start:** `ai_services/src/henka_ai/retrieval.py`, repository tools, and evaluation cases.
- **Done when:** results measure relevant-evidence retrieval and supported claims, include indexing/storage cost, preserve repository/model/revision isolation, and invalidate stale vectors. Similarity never becomes a proven dependency edge.
- **Depends on:** HENKA-03 and HENKA-09; must not consume the verification budget.

### HENKA-14 — Design a separately hardened team deployment

- **Work:** specify a threat model and deployment boundary, then add per-user authentication, repository authorization, tenant-scoped storage/cache access, audit records, retention controls, and worker/resource isolation.
- **Start:** backend bootstrap/authentication boundary, application services, persistence, worker execution, and deployment configuration.
- **Done when:** tests demonstrate cross-user/tenant denial for reports, evidence, captures, exports, caches, jobs, and cleanup; credentials stay server-side; quotas and cancellation work under concurrent load. A local API token and exposed port do not constitute a team hosting release.
- **Depends on:** HENKA-04, HENKA-09, and an architecture/security review. Local contributors do not need this feature to use HENKA.

## Smaller contributions to start with

| Task | Starting point | Acceptance criterion |
| --- | --- | --- |
| Improve a deferred-reason explanation | `ReviewCoverage.tsx` and its component tests | Distinguish omitted scope, invalid output, output exhaustion, and transport failure without claiming a completed review |
| Improve WSL/Docker path troubleshooting | `README.md` and contributor guide | A host-to-container example and a nonroot permission explanation can be followed on a fresh setup |
| Add an accessibility regression | Frontend forms, evidence tabs, graph navigation | Keyboard/focus behavior is exercised by a component or browser check |
| Add one Python resolution regression | `packages/analysis/tests/` | Use a generated temporary repo; assert the supported edge or explicit uncertainty and evidence |
| Add provider contract coverage | `ai_services/tests/test_providers.py` | Cover one real wire-shape failure with a controlled transport and bounded accounting, without credentials |
| Improve a sanitized troubleshooting example | Documentation and configuration examples | Reproducible commands use placeholders; no personal paths, real tokens, or private source |

## Definition of done

- Describe the concrete behavior change and its supported scope; link the roadmap ID or issue.
- Use relevant regression/integration checks; see [CONTRIBUTING.md](../CONTRIBUTING.md). Record what was actually run and any skipped external verification.
- Preserve immutable evidence, honest uncertainty, bounded spending, repository egress policy, and the AI-free deterministic installation.
- Keep API/report schema changes compatible or provide an explicit migration/version decision; regenerate checked-in contracts when required.
- Demonstrate performance or quality claims with reproducible measurements. Do not trade away reviewed scope and call it an optimization without reporting the difference.
- Include documentation, limits, and example output sufficient for a reviewer to assess the change. Source edits, automatic merges, and unbounded autonomous execution are outside this roadmap.
