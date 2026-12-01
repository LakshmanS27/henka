# LangGraph workflows, recovery, and upgrades

Status: accepted for the LangGraph migration and recovery boundaries. The original broad fan-out and inline-payload workflow below is superseded by [0004: Budgeted change reviews](0004-budgeted-change-reviews.md). AI orchestration uses LangGraph for single-agent and multi-agent investigations. Deterministic analysis remains independent of the AI package.

## Decision

Use a compiled `StateGraph` with explicit nodes and serializable state. In the multi-agent path, change interpretation precedes parallel dependency and test investigations. Risk analysis waits for both branches. Synthesis produces bounded finding drafts; independent criticism can request one targeted follow-up before final verification. The single-agent baseline retains the same evidence and verification boundaries.

The AI package owns graph construction, role execution, tools, provider normalization, and policy enforcement. Backend composition supplies persistence and cancellation ports without introducing an AI-to-backend import. OpenAI, Anthropic, and custom local OpenAI-compatible endpoints continue to use first-party adapters. Changing orchestration does not authorize cloud egress, change repository policy, or expose new tools.

LangGraph supports explicit state and control flow without requiring high-level LangChain agents. `ai_services/src/henka_ai/flows/investigation.py` defines `InvestigationState`, `GraphRuntime`, and `build_graph`. State includes the full report JSON with evidence snippets, role outputs, findings, critic decisions, bounded follow-up state, and optional semantic vectors. Checkpoint storage therefore contains sensitive repository data and requires the same trusted access as reports. Provider clients, credentials, locks, database sessions, and callable tools stay in runtime context. Repository files and artifact bundles remain in their existing stores. [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview)

```mermaid
flowchart TD
    prepare --> change
    change --> dependencies
    change --> tests
    dependencies --> risk
    tests --> risk
    risk --> synthesize
    synthesize --> verify
    verify -->|no follow-up| finish
    verify -->|one bounded follow-up| followup
    followup --> synthesize_followup
    synthesize_followup --> verify_followup
    verify_followup --> finish
```

The single-agent baseline routes from change interpretation directly to synthesis, skipping the dependency, test, and risk specialist nodes. Both paths retain independent verification and the bounded follow-up branch.

## Persistence and interruption behavior

Procrastinate owns queueing and worker attempts. The backend owns cancellation, investigation generations, deterministic-stage recovery, and final report publication. Alembic migration `0002` adds `ai_runs` for execution identity and cumulative budget state, `ai_checkpoints` for graph snapshots, and `ai_checkpoint_writes` for successful pending node writes. The stable LangGraph `thread_id` is the investigation ID across attempts. Every storage read or write locks the investigation row and verifies the active attempt, generation, and running status within the same transaction. This prevents an expired worker from updating the resumed graph.

Synchronous graph checkpoints allow completed stages and successful parallel branch writes to be reused after interruption. A standalone CLI defaults to `InMemorySaver`; it requires no database and cannot recover across process exits. Checkpoint state is scoped to the investigation, not shared conversational memory. [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

Graph state alone is insufficient to enforce spending. A durable aggregate budget ledger records model and tool reservations before dispatch, settles known provider usage, and restores the original deadline and consumed limits on recovery. An immutable execution identity rejects changed configuration before checkpoints are reused. A crash after a provider accepts a request can leave its final usage unknown. Preserve that reservation conservatively; retrying may send another metered request. Checkpoints do not promise exactly-once external inference or eliminate provider charges. [LangGraph fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)

Provider failures and budget exhaustion retain deterministic results and explicit limitations. They do not publish unverified findings. Cancellation is checked at node, provider, and tool boundaries; durable writes and report publication remain fenced even if a remote provider cannot cancel an already accepted request.

## Upgrade existing local installations

1. Let active investigations finish, or cancel them through the API/dashboard before replacing worker code. Checkpoint formats are internal implementation details; a completed report remains readable independently of its workflow checkpoints.
2. Preserve the existing PostgreSQL and artifact volumes. Update the checkout and synchronize the lockfile with `uv sync --frozen --all-packages --all-extras` for native development. The deterministic-only CLI installation remains `uv sync --package henka-backend`.
3. Remove obsolete orchestration selector and optional framework-build settings from the private `.env`. There is no orchestration selector: every AI investigation uses LangGraph. Keep provider profiles, model keys, local endpoint URLs, repository policies, and any explicit cloud opt-ins.
4. For Docker, run `docker compose up --build -d`. The isolated `provider-config` initializer materializes the private host profile file into a named volume readable by application UID 10001. It caps the source at 100 KB, replaces the copy atomically, and leaves the host file's permissions unchanged. Its volume directory is `0700`; the copied file is `0400`. Application services mount it read-only and wait for initialization. The migration service then applies packaged Alembic migrations before API and worker startup. Native deployments run `henka migrate` against their configured PostgreSQL database before restarting services. Apply the same Compose overrides used by the installation for development ports or GitHub credentials.
5. Start a deterministic investigation, then an AI investigation against a configured local or authorized cloud profile. Inspect findings, evidence, limitations, usage, and exports. Verify recovery with the dedicated integration tests on a disposable test database before relying on worker restart behavior in a deployment.

No new model server, graph server, vector database, tracing account, or hosted control plane is required. Compose keeps OpenTelemetry disabled by default. Source handling, snapshot integrity, and cloud-egress authorization retain their existing boundaries.

Host provider-file edits do not automatically update the materialized copy. Run `docker compose run --rm --no-deps provider-config`, then `docker compose restart api worker` to refresh it. If provider keys or other environment settings changed, recreate the API and worker with `docker compose up -d --force-recreate api worker`. Do not broaden host permissions to make a nonroot container read the original file.

## Validation requirements

Cover actual graph branching and fan-in, strict output validation, critic termination, all three provider adapters, deterministic import isolation, and partial-result behavior. Recovery tests must exercise persisted graph checkpoints and pending branch writes, original aggregate budgets and deadline, generation fencing, cancellation, and terminal-state protection against late writes. Use the real PostgreSQL migration path for durable adapter tests. Mocked provider transports validate wire contracts and policy behavior; they do not measure model quality.

Benchmark deterministic, single-agent, and multi-agent strategies separately. LangGraph's recovery mechanisms are an engineering property, not evidence that multiple agents improve accuracy, cost, or latency. Independently reviewed evaluation remains required.
