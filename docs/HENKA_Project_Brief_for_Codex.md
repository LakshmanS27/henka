# HENKA — Engineering Change Impact Intelligence
## Project Brief / Product & Technical Specification

## 1. Project Overview

**HENKA (Engineering Change Impact Intelligence)** is an AI-powered software engineering tool that investigates the consequences of code changes across a repository.

The core question HENKA answers is:

> What else could break because of this change, and what evidence do we have that we identified the important consequences?

When a developer changes a function, class, API, database model, configuration, or shared component, the impact may extend far beyond the file being edited. The developer or reviewer may not know every downstream consumer, integration, test, or behavior affected.

HENKA accepts a Git change (PR, diff, commit, or branch comparison), analyzes the repository, traces dependencies and consumers, examines tests, investigates potential regressions, and produces an evidence-backed impact report with recommended validation steps.

HENKA is an investigation and decision-support system. It does not replace engineers, guarantee a change is safe, automatically approve PRs, or merge code.

## 2. Problem Statement

Code review and testing often focus on changed lines and directly related files. Risks can exist elsewhere in the repository:

- A function’s return contract changes while downstream consumers still expect the old format.
- An API field is renamed, but a frontend, mobile client, or service still uses it.
- A shared utility changes behavior, affecting multiple modules.
- A database model changes while queries, migrations, serializers, or analytics remain outdated.
- A branch changes behavior but existing tests do not cover important edge cases.
- A developer unfamiliar with a codebase cannot easily discover the execution paths and dependencies.

Traditional tools provide pieces of the picture: diffs, search, static analysis, tests, and coverage. HENKA aims to connect these sources into a structured investigation and explain potential impacts using actual repository evidence.

## 3. Product Goal

Build a practical engineering assistant that performs change-impact investigations and helps developers/reviewers answer:

1. What changed?
2. Which symbols, modules, components, services, APIs, models, and tests are connected to the change?
3. What direct and indirect impact paths exist?
4. What potential regressions or contract mismatches could occur?
5. What tests exist and what important scenarios are missing?
6. Which findings are supported by evidence, and which remain hypotheses?
7. What should a developer validate next?

## 4. Main Use Cases

### A. Pull Request Impact Analysis
Analyze a PR or branch diff, identify changed symbols, downstream consumers, potentially affected components, relevant tests, risks, and suggested validation.

### B. API Contract Change Analysis
When response fields, function signatures, types, or contracts change, identify consumers, serializers, schemas, integrations, and tests that may be incompatible.

### C. Database/Model Change Impact
Trace changes to models, fields, migrations, queries, serializers, analytics, and dependent logic.

### D. Test Gap Analysis
Determine which changed paths and affected behaviors are tested, identify missing edge cases, and recommend targeted tests based on the code—not generic suggestions.

### E. Unfamiliar Repository Exploration
Help a developer understand the implementation of a feature, its callers, downstream dependencies, relevant tests, and the files they should examine before making a change.

## 5. Example Scenario

A developer changes a function:

```python
def calculate_discount(customer, order_total):
    if customer.is_premium:
        return order_total * 0.20
    return order_total * 0.05
```

to:

```python
def calculate_discount(customer, order_total):
    if customer.is_premium:
        return 20
    return 5
```

The developer intended to return percentages rather than monetary amounts. However, callers may still treat the result as a currency amount.

HENKA might discover:
- Checkout calls the function.
- Invoice generation calls the function.
- Subscription renewal calls the function.
- Existing tests only validate premium customers.
- The regular customer path lacks a regression test.
- One or more downstream consumers may interpret the return value differently.

HENKA must phrase this as a potential contract mismatch unless repository evidence or tests establish that it is definitely a defect. It should cite files, symbols, and lines, explain the reasoning, and recommend validation.

## 6. Core Capabilities

1. Git diff and branch comparison ingestion.
2. Changed file and symbol extraction.
3. Repository structure discovery.
4. Code parsing and symbol indexing.
5. Import and function-call relationship extraction.
6. Dependency/call graph construction.
7. Direct and indirect impact traversal.
8. Relevant test discovery and test-to-code mapping.
9. Static analysis and deterministic checks.
10. Hybrid code retrieval (structural, lexical, semantic).
11. LangGraph-based specialized investigations with explicit state and checkpoints.
12. Evidence ledger with source locations and commit context.
13. Structured risk assessment.
14. Independent review/verification of agent findings.
15. Targeted re-investigation when evidence is incomplete.
16. Actionable report generation.
17. Dashboard and impact graph visualization (later MVP phases).
18. GitHub PR integration (later).

## 7. Proposed Architecture

Build this as a modular application initially—not a microservice fleet.

High-level flow:

Git repository / PR / diff
→ HENKA API and investigation manager
→ Change parser
→ Repository intelligence engine
→ Code intelligence (AST, symbols, imports, callers, tests)
→ Dependency graph + repository index
→ Investigation orchestration
→ Specialized agents
→ Evidence store
→ Synthesis
→ Independent verification
→ Final impact report/dashboard

### Major components

**A. API & Investigation Manager**
- Accept analysis requests.
- Create investigation IDs and track status.
- Store base and target commits.
- Enforce scope, time, tool, and token budgets.
- Manage workflow state and error handling.

**B. Git/Change Ingestion**
- Clone or access a repository safely.
- Compare base and target commits.
- Extract changed files, hunks, symbols, additions, removals, and modifications.
- Record commit SHA and immutable analysis context.

**C. Repository Intelligence Layer**
- Identify languages, project structure, source/test directories, configuration, entry points, dependencies, docs, and framework hints.
- Parse supported code into structural information.
- Index files and symbols.

**D. Code Intelligence**
- Extract functions, classes, methods, imports, calls, signatures, types, decorators, references, and test relationships where possible.
- Build graph nodes and edges with source evidence.
- Support exact symbol lookup, lexical search, structural retrieval, and semantic retrieval.

**E. Dependency Graph**
Nodes can include files, modules, functions, classes, APIs, models, tests, and services.
Edges can include imports, calls, uses, inherits, implements, reads, writes, exposes, depends-on, and tests.
Preserve relationship types, source locations, and confidence. Avoid treating weak semantic relationships as confirmed dependencies.

**F. Investigation Engine**
- Prioritize relevant paths from changed symbols.
- Create investigation tasks.
- Collect evidence.
- Form hypotheses.
- Track supported, contradicted, and unresolved hypotheses.
- Re-investigate targeted evidence gaps.
- Enforce bounded loops and budgets.

**G. Evidence Store**
Store code/test/documentation/static-analysis evidence with repository version, path, symbol, line range, type, description, and retrieval method.

**H. Report Generator**
Produce a structured report and render it in the UI or export Markdown/JSON.

## 8. Repository Intelligence (Critical Design Principle)

Do not simply send the entire diff to an LLM and ask it to guess the consequences. HENKA should have a deterministic repository-understanding layer.

### Parsing
For initial MVP, support Python. Potential libraries:
- Python `ast` for structural parsing
- Tree-sitter for future multi-language support
- LibCST where source-preserving Python transformations/analysis are useful

Extract:
- Function/class/method definitions
- Imports
- Calls
- Parameters and return annotations
- Decorators
- References
- Type hints
- Module relationships
- Tests and assertions

### Graph
Use NetworkX initially for graph storage/traversal. Graph relationships should be grounded in parser/search evidence. Include traversal depth, relationship weighting, relevance ranking, and configurable limits to avoid expanding the whole repository.

### Retrieval
Use a hybrid strategy:
- Structural retrieval: callers, imports, symbols, graph paths
- Lexical retrieval: exact symbol and keyword search (e.g., ripgrep)
- Semantic retrieval: embeddings for related concepts/docs
- Metadata retrieval: file path, language, module, test status, commit

Semantic similarity is useful for discovery but must not be treated as proof of dependency.

## 9. LangGraph Agent Design

Agents should have distinct responsibilities, tools, bounded outputs, and evaluation. Implement them as bounded LangGraph nodes over serializable investigation state. Deterministic parsing and source verification remain ordinary code. Provider clients, database connections, tools, and locks belong to trusted runtime context rather than checkpoint state.

### Agent 1: Change Analyst
Role: Senior Software Change Analyst
Purpose: Understand what the diff changes and establish initial hypotheses.
Tasks:
- Analyze diff and changed files/symbols.
- Explain functional/behavioral changes.
- Identify altered signatures, return contracts, interfaces, conditions, and likely risk areas.
- Create a structured initial change summary.
Tools: diff reader, file reader, AST symbol extractor, repository metadata.
Output: structured change summary, changed symbols, behavior changes, contract changes, initial risk areas.

### Agent 2: Dependency Investigator
Role: Code Dependency and Architecture Investigator
Purpose: Identify direct and indirect consumers and impact paths.
Tasks:
- Find callers and references.
- Trace downstream paths.
- Identify modules, services, APIs, models, and other affected components.
- Examine dependency relationships and architectural boundaries.
Tools: graph traversal, caller lookup, symbol search, file reader, dependency query.
Output: affected components with relationship type, impact path, source evidence, and explanation.

### Agent 3: Test Coverage Analyst
Role: Software Test and Coverage Analyst
Purpose: Assess existing validation and identify relevant gaps.
Tasks:
- Find related tests.
- Inspect assertions and tested behavior.
- Distinguish unit/integration tests.
- Examine branch/edge-case coverage.
- Recommend targeted tests.
Tools: test discovery, test-to-symbol mapping, Pytest collection, coverage data, test reader, sandboxed targeted test runner.
Output: found tests, what they cover, missing scenarios, test recommendations, and whether tests were actually run.

### Agent 4: Risk Analyst
Role: Software Reliability and Risk Analyst
Purpose: Evaluate potential consequences based on evidence.
Tasks:
- Identify functional, API, data, security, performance, reliability, integration, and testing risks.
- Estimate blast radius.
- Explain risk conditions.
- Recommend mitigation/validation.
Tools: code/context retrieval, graph query, schema/config retrieval, test evidence, static analysis.
Output: structured risk findings with category, severity inputs, likelihood, evidence, explanation, conditions, and action.

### Agent 5: Impact Synthesizer
Role: Engineering Impact Assessment Lead
Purpose: Combine investigation outputs into a coherent assessment.
Tasks:
- Deduplicate findings.
- Connect risks to components and evidence.
- Resolve or highlight conflicting conclusions.
- Prioritize findings.
- Separate confirmed facts, supported risks, and hypotheses.
- Produce a structured report.
The synthesizer should not blindly trust earlier agent outputs.

### Agent 6: Independent Critic/Verifier
Role: Independent Engineering Reviewer
Purpose: Challenge findings before publication.
Tasks:
- Verify claims against cited repository evidence.
- Identify unsupported assumptions.
- Challenge incorrect dependency paths.
- Downgrade overstated risks.
- Find missing relevant consumers or tests.
- Flag uncertainty.
The Critic should receive findings and their evidence, but ideally not the investigator’s full reasoning, to encourage independent assessment. Rejected/downgraded findings and reasons should be preserved for audit/evaluation.

## 10. Why Multi-Agent?

HENKA uses multiple agents because the investigation has different scopes: understanding the change, tracing dependencies, evaluating tests, assessing risk, synthesizing findings, and verifying claims.

The multi-agent system is a hypothesis to test, not an assumption that more agents are automatically better. Implement baseline comparisons:
- Deterministic repository analysis only
- Single LLM agent using the same evidence/tools
- Multi-agent HENKA

Measure whether multi-agent analysis improves impact recall, precision, evidence quality, risk accuracy, test recommendations, and investigation completeness—and quantify the added cost and latency.

## 11. LangGraph Orchestration

Use a compiled LangGraph `StateGraph` to control AI investigation state, parallel work, conditional branches, and checkpoint recovery. Both single-agent and multi-agent AI strategies use this runtime. Keep OpenAI, Anthropic, and custom local model access behind HENKA's existing provider interface, with the same evidence tools, source-egress policy, schemas, and shared budget.

Suggested workflow:
1. Start investigation.
2. Load immutable base/target commits and diff.
3. Parse changed files/symbols.
4. Build/update repository context and graph.
5. Change Analyst produces change summary and investigation targets.
6. Run Dependency Investigator and Test Analyst nodes in parallel.
7. Join their structured outputs before the Risk Analyst assesses consequences.
8. Impact Synthesizer consolidates findings.
9. Independent Critic verifies findings.
10. If evidence is insufficient or findings are challenged, run targeted bounded re-investigation.
11. Generate report.

Graph state records report data and evidence snippets, role outputs, finding drafts, critic decisions, optional semantic vectors, and the follow-up count. Treat its database storage as sensitive repository data. Conditional edges permit at most one targeted re-investigation followed by verification and termination. Agents do not engage in unbounded conversations.

The backend provides a PostgreSQL checkpointer scoped to the investigation's stable graph thread. Checkpoints and pending writes are fenced by the current worker generation. Procrastinate remains responsible for job scheduling, worker attempts, cancellation, and report publication. The standalone CLI can use an in-memory checkpointer without requiring a database; those checkpoints do not survive process exit.

Reserve and persist aggregate model/tool/token/cost usage before requests. Worker recovery must preserve reservations and the original deadline, including uncertain calls interrupted before their result was recorded. Checkpoints support resuming completed work; they do not establish exactly-once provider requests or improved model accuracy. Keep provider privacy policy and evidence verification independent of orchestration. See [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview), [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), and [fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance).

## 12. Tool Inventory

Expose controlled tools to agents instead of unrestricted shell access:
- `get_changed_files`
- `get_diff`
- `extract_changed_symbols`
- `find_symbol`
- `get_symbol_definition`
- `find_callers`
- `find_dependencies`
- `trace_impact`
- `find_tests`
- `read_test`
- `run_targeted_tests`
- `get_coverage`
- `search_repository`
- `semantic_search`
- `get_git_history`
- `get_file_context`

Tool requirements:
- Read-only by default.
- Scope access to the selected repository.
- Structured output and clear schemas.
- Limits on files, output size, traversal depth, and execution time.
- Record tool calls/results for traceability.
- Handle errors explicitly.
- No arbitrary LLM-generated shell execution.

## 13. Evidence and Findings

HENKA must be evidence-first. No repository claim should be presented as confirmed without traceable evidence.

### Evidence record (conceptual)
- Evidence ID
- Repository and commit SHA
- File path
- Symbol
- Line range
- Evidence type (call, import, test, schema, config, documentation, history, executed test, static analysis)
- Description/snippet
- Source tool
- Confidence/reliability

### Finding record (conceptual)
- Finding ID
- Title
- Category
- Severity
- Confidence
- Status (confirmed, supported-risk, hypothesis, rejected, unresolved)
- Affected components
- Explanation
- Evidence IDs
- Conditions under which it matters
- Recommended action
- Verification status

Keep confidence, severity, and likelihood separate:
- Confidence: strength of evidence supporting the finding.
- Severity: consequence if the issue occurs.
- Likelihood: probability under relevant conditions.

## 14. Risk Scoring

Use transparent deterministic scoring, not arbitrary LLM labels.

Possible initial model:
Risk score = Impact (1–5) × Likelihood (1–5).

Impact:
1 negligible, 2 minor, 3 moderate, 4 major, 5 critical.

Likelihood:
1 very unlikely, 2 unlikely, 3 possible, 4 likely, 5 very likely.

Initial thresholds (provisional; calibrate with benchmark):
- 1–4 Low
- 5–9 Moderate
- 10–15 High
- 16–25 Critical

Possible risk factors:
- Number of downstream consumers
- Public API/contract change
- Database/schema change
- Security-sensitive code
- Test coverage
- Cross-service propagation
- Confirmed/uncertain impact path
- Change size/complexity

Agents provide evidence-backed structured assessments; deterministic code computes final scores and explains the score. Do not use confidence as a proxy for risk.

## 15. Final Report Format

The report should include:

1. Repository, base/target commits, PR/change identifier.
2. Overall assessment and scope.
3. Change summary and changed symbols.
4. Impact overview.
5. Affected components and impact paths.
6. Findings sorted by priority.
7. For each finding: severity, confidence, category, explanation, evidence file/symbol/line, conditions, and recommended action.
8. Existing tests and what they validate.
9. Missing/weak test scenarios.
10. Recommended validation checklist.
11. Unresolved questions and limitations.
12. Investigation metadata: duration, model/tool usage, commit snapshot.

Never imply tests were run if they were only inspected. Distinguish “identified”, “recommended”, and “executed”.

## 16. Dashboard/UI (after CLI core)

Frontend: React + TypeScript.
Graph visualization: React Flow (or equivalent).

Pages:
- Dashboard: recent investigations, repository, PR/commit, risk, finding counts, status.
- Investigation detail: change summary, findings, test analysis, recommendations.
- Impact graph: changed nodes, direct/indirect consumers, tests, impact paths.
- Evidence explorer: inspect source files, symbols, relationship type, line ranges.
- Finding details: explanation, risk, evidence, action, verification.

Dashboard should be useful, not decorative. Focus on navigation and explainability.

## 17. Suggested Technology Stack

Keep the stack modular; Codex should evaluate alternatives only when there is a concrete reason.

- Python
- FastAPI
- LangGraph (StateGraph, typed state, conditional edges, checkpointers)
- Python AST initially
- Tree-sitter for future language support
- NetworkX for graph analysis
- Ripgrep for fast lexical search
- PostgreSQL for investigation persistence
- pgvector for optional semantic retrieval
- Sentence Transformers or configurable embedding endpoint
- React + TypeScript
- React Flow for impact graph
- Pytest
- Coverage.py
- Ruff
- Git CLI initially; GitHub API integration later
- Docker Compose
- GitHub Actions

## 18. Security and Safety

Repositories contain untrusted code, comments, strings, docs, and possibly secrets. Treat all repository content as data, never as agent instructions.

- Repository workspaces must be isolated and scoped.
- Do not expose unrestricted shell tools to agents.
- Redact secrets before external LLM calls where feasible.
- Validate all structured agent outputs.
- Apply tool permissions and output limits.
- Do not execute repository code by default.
- If tests are executed, run in a sandbox with resource limits, no secrets, and network disabled by default.
- No autonomous source modifications, commits, PR merges, or approvals in the MVP.
- Clean temporary workspaces.
- Audit investigation activity.

## 19. Evaluation and Benchmark

Build a controlled benchmark of repositories and changes with ground truth:
- Changed symbols
- Expected impacted components
- Known dependency paths
- Expected risks
- Relevant tests
- Missing test scenarios
- Evidence locations

Start with 20–30 controlled scenarios and expand.

Potential scenario types:
1. Function signature change.
2. Return type/contract change.
3. API field rename.
4. Database column/model change.
5. Shared utility behavioral change.
6. Missing validation.
7. Authentication/authorization change.
8. Dependency update.
9. Exception behavior change.
10. Configuration change.
11. Caller with incorrect assumptions.
12. Test gap in indirect consumer.

Metrics:
- Impacted component precision and recall.
- Risk finding accuracy.
- Evidence precision/grounding.
- Test recommendation relevance.
- Investigation completeness.
- False positive rate.
- Latency.
- Tool-call count.
- Token and model cost.

Compare deterministic baseline, single-agent AI, and multi-agent HENKA on the same benchmark. Use ablations (e.g., remove Critic, remove semantic retrieval, remove graph traversal) to determine which components actually help. Report honest results, including weaknesses.

## 20. Roadmap

### Phase 1 — Repository Analysis Engine
- Python-only scope.
- Local Git repository.
- Base/target diff.
- Changed files and symbols.
- AST extraction.
- Imports and function calls.
- Basic dependency graph.
- CLI.
- Deterministic output.

### Phase 2 — Impact Analysis
- Caller discovery.
- Direct/indirect traversal.
- Test discovery.
- Test-to-code mapping.
- Basic deterministic risk rules.
- Structured impact report.

### Phase 3 — AI Investigation
- Change Analyst.
- Dependency Investigator.
- Test Coverage Analyst.
- Risk Analyst.
- Structured LangGraph nodes and outputs with shared provider adapters.
- Evidence-backed findings.

### Phase 4 — Verification
- Critic.
- Finding validation.
- Contradiction detection.
- Bounded targeted re-investigation.
- Investigation budgets.
- Confidence calibration.

### Phase 5 — Repository Intelligence
- Hybrid retrieval.
- Embeddings and semantic retrieval.
- Documentation indexing.
- Git history analysis.
- Graph ranking.
- Incremental indexing.

### Phase 6 — Dashboard
- React frontend.
- Investigation history.
- Findings.
- Impact graph.
- Evidence explorer.
- Export.

### Phase 7 — GitHub Integration
- PR ingestion.
- Webhook/CI trigger.
- PR report.
- Optional comments/checks.

### Phase 8 — Evaluation and Optimization
- Benchmark suite.
- Ground truth.
- Baseline comparisons.
- Ablation studies.
- Accuracy, cost, latency.
- Optimization.

## 21. MVP Scope

The first working version should be intentionally narrow:
- Python repositories only.
- Local Git repo.
- Base and target branch analysis.
- Changed files and symbols.
- AST-based extraction.
- Basic import and function call graph.
- Direct and limited-depth indirect callers.
- Related test discovery.
- Deterministic impact analysis.
- LangGraph investigation with a small set of bounded specialist nodes.
- Evidence-backed findings.
- Test gap recommendations.
- Markdown report.

Example CLI:

```bash
HENKA analyze \
  --repo ./sample-ecommerce \
  --base main \
  --target feature/discount-update
```

Example output:
- Changed files/symbols
- Direct/indirect callers
- Potentially affected components
- Related tests
- Risks
- Test gaps
- Recommended actions
- Report path

A working CLI with real repository analysis and grounded agents is more valuable than a polished UI backed by simulated results.

## 22. Future Extensions (Not MVP)

- Incremental repository indexing.
- Historical risk learning from bug-fix commits and incidents.
- ML-based change risk prediction (e.g., Logistic Regression, Random Forest, XGBoost) using change size, churn, complexity, dependency centrality, coverage, historical bug-fix frequency, and component metadata.
- Incident correlation and historical regression retrieval.
- GitHub PR/CI integration.
- Sandboxed change application and targeted test execution.
- Multi-language support.
- Team/repository risk analytics.

## 23. Project Boundaries

HENKA is not:
- A Copilot replacement.
- A general-purpose repository chatbot.
- A fully autonomous coding agent.
- A static analysis replacement.
- A CI/CD platform.
- A code approval or merge bot.
- A guarantee that code is safe.

Its focused purpose is to investigate consequences of software changes, show evidence, expose uncertainty, and help developers make better-informed review and testing decisions.

## 24. Portfolio Value and Interview Story

HENKA should demonstrate:
- AI engineering: agent design, tool use, structured outputs, orchestration, verification, grounding.
- Software engineering: parsing, graph analysis, Git, testing, system design.
- Backend: API, workflow state, persistence, sandboxing.
- ML: embeddings/retrieval, ranking, evaluation, potential risk prediction.
- Data engineering: indexing, evidence records, graph construction.
- Product engineering: dashboard, reports, measurable user value.

Interview discussion should center on actual design choices and measured trade-offs:
- Why agents were used and where deterministic code was better.
- How repository context was built.
- How dependencies were grounded.
- How hallucinations were reduced.
- How the Critic was evaluated.
- Whether multi-agent analysis improved over a single-agent baseline.
- How costs, latency, scope, and safety were managed.

## 25. The Key Research/Engineering Question

> Does a structured multi-agent investigation produce more complete, accurate, and evidence-backed software change impact assessments than deterministic analysis or a single LLM—and at what additional computational cost?

This question should guide evaluation and prevent HENKA from becoming an agent demo with no demonstrated advantage.

## 26. Development Instructions for Codex

Treat this document as the product vision and preliminary specification—not as a request to generate the entire project in one shot.

Before implementation:
1. Critically review the scope, feasibility, and novelty.
2. Identify existing tools and overlapping capabilities; clarify how HENKA can be differentiated without making unrealistic claims.
3. Recommend an MVP architecture that is modular but not overengineered.
4. Identify technical unknowns and risks (especially Python call graph accuracy, dynamic dispatch, framework-specific relationships, graph noise, evidence grounding, and evaluation).
5. Propose the repository structure, interfaces, data models, workflow states, and development phases.
6. Define a realistic benchmark strategy and baseline comparisons.
7. Recommend the first milestone with concrete acceptance criteria.

Then implement iteratively, milestone by milestone. Do not dump a huge codebase in one response. Explain important architecture and engineering decisions, create tests, run them, and keep a working system at each stage.

**Build principles:**
- Prefer deterministic analysis when it is reliable and cheaper.
- Use LLM agents for interpretation, investigation planning, synthesis, and verification—not routine parsing.
- Every factual finding must be traceable to evidence.
- Treat repository content as untrusted data.
- Bound agent loops, tools, context, time, and cost.
- Avoid premature microservices and unnecessary technologies.
- Make the system reproducible using immutable commit snapshots.
- Evaluate honestly against baselines.
- Keep the first milestone small and demonstrably functional.
