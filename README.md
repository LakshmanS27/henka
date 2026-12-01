# HENKA

**Understand what a code change can affect, and inspect the evidence behind it.**

HENKA helps developers review Python changes by tracing supported dependency paths, finding related tests, and explaining potential consequences with cited source. Compare two commits or investigate your uncommitted work, then explore the findings, impact graph, and evidence in a local dashboard or CLI report.

Start with static repository analysis. Add bounded AI review through OpenAI, Anthropic, or your own local model when you need another perspective.

**A working local MVP · Python analysis · Optional AI · No model key needed for the demo**

[Quick start](#quick-start) · [Review your own code](#review-your-own-code) · [Contribute](#contributing) · [Roadmap](docs/ROADMAP.md) · [Documentation](#documentation)

## Why HENKA?

A small diff can leave a large review question: **what else depends on this behavior?**

For example, a discount function changes from returning `order_total * 0.05` to returning `5`. The edit is easy to read. Understanding its consequences means examining checkout, invoice generation, subscription renewals, and the assumptions in their tests.

HENKA brings those connections into one investigation. You can follow a consumer back to its source, inspect the assertions it found, and assess a conditional risk with the relevant code in view. Unresolved relationships and unexamined scope remain visible.

Use it to:

- **Review a branch or pull-request comparison:** inspect changed definitions and supported downstream impact paths.
- **Check work before committing:** preview and capture staged/unstaged edits, plus new files you explicitly select.
- **Understand unfamiliar code:** follow callers, dependencies, and related test observations from a concrete change.
- **Plan validation:** inspect existing assertions and investigate specific behaviors that may need additional tests.
- **Share an investigation:** export Markdown or JSON with evidence and scope limitations.

## Quick start

You need **Git, Docker with Compose, and Python 3.12+** for the setup helper. Native analysis targets Linux/WSL2; use the Docker application on other hosts. The demo needs no model key or GPU.

Fork or clone this repository, enter its root directory, and run:

```bash
python3 scripts/setup_local.py --demo
docker compose up --build -d
docker compose ps
```

The helper creates private local configuration, random credentials, and a small Git repository containing a discount-contract change. Existing configuration is preserved.

The demo registration below assumes the default repository mount. If your existing `.env` sets a custom `HENKA_REPOSITORIES_DIR`, follow [Review your own code](#review-your-own-code) or make the demo available under that configured mount.

1. Open **[localhost:8080](http://localhost:8080)**. Copy `HENKA_API_TOKEN` from your generated `.env` into the dashboard connection form.
2. Open **Repositories** and register **`/repositories/sample-commerce`**.
3. Start a **New investigation**. Under **Changes to review**, select **Compare committed revisions**. The UI defaults to working changes, so change this for the committed demo.
4. Set **Base revision** to `main`, **Target revision** to `feature/discount-update`, and the analysis mode to **Repository analysis**.
5. Start the investigation and explore its findings, graph, test observations, and evidence. Try the Markdown or JSON export.

Your first run uses static analysis. HENKA does not install the demo's dependencies or execute its code during analysis.

| Local service | Address | Purpose |
| --- | --- | --- |
| Dashboard | [localhost:8080](http://localhost:8080) | Register repositories and explore investigations |
| Adminer | [localhost:8081](http://localhost:8081) | Inspect local PostgreSQL data; [login instructions](docs/LOCAL_DEVELOPMENT.md#inspect-postgresql-with-adminer) |

For startup problems, inspect `docker compose logs --tail 60 api worker`. Stop the application with `docker compose down`; its named volumes preserve history and artifacts. See [advanced local setup](docs/LOCAL_DEVELOPMENT.md) for configuration and troubleshooting.

## Reading a report

Every report combines a change assessment with four views:

| View | What you can inspect |
| --- | --- |
| **Findings** | Potential risks and validation recommendations, with static and AI findings identified separately |
| **Impact graph** | Supported dependency relationships and bounded paths from changes to downstream consumers |
| **Test analysis** | Related test functions and assertions discovered statically; this is distinct from executed coverage |
| **Evidence** | Cited source excerpts tied to a Git snapshot or immutable working capture |

The review-coverage panel shows actual model calls, accounted usage, and reviewed/deferred scope. A partial report can still contain useful analysis; it also tells you which work did not finish. Empty AI findings are a valid outcome and do not certify a change as safe.

## Review your own code

### Connect an existing repository

Your repository can stay outside HENKA. In the private `.env`, set the directory Docker should mount:

```dotenv
HENKA_REPOSITORIES_DIR=/home/you/projects
```

Then apply the mount change:

```bash
docker compose up -d --force-recreate api worker
```

Docker exposes that host directory as `/repositories`. Use the corresponding **container path** when registering a repository:

| Host path | Repository path in the dashboard |
| --- | --- |
| `/home/you/projects/my-app` | `/repositories/my-app` |
| `/home/you/projects/team/my-app` | `/repositories/team/my-app` |

The mount is read-only. HENKA's nonroot user must be able to read and traverse the selected directory. For WSL paths, mounting a repository directly, and permission troubleshooting, see [repository mounts](docs/LOCAL_DEVELOPMENT.md#repository-mounts-and-local-services).

### Investigate uncommitted changes

1. Choose your registered repository and **Working changes**.
2. Use `HEAD` as the base to inspect edits since your last commit.
3. Select **Preview changes and budget**. Review tracked edits/deletions and explicitly select any new untracked Python files to include.
4. Refresh the preview after changing the selection, then start the investigation.

HENKA freezes the selected bytes before queueing the job. You can continue editing afterward: the investigation uses its captured source. No stash, commit, index update, or branch change is required. Unsafe, unsupported, ignored, or oversized source is excluded or reported; if selected source changes before creation, refresh the preview.

### Use the CLI without the application server

For native Linux/WSL2 analysis, install uv and use Python 3.12. This example uses the sample repository created by the quick start:

```bash
uv sync --frozen --package henka-backend
uv run --package henka-backend henka analyze \
  --repo ./repositories/sample-commerce \
  --base main --target feature/discount-update \
  --mode deterministic \
  --output ./artifacts/demo
```

The output contains `report.md`, `report.json`, and a checksummed `manifest.json`. The deterministic installation excludes AI/LangGraph dependencies and needs no database. Use `--comparison merge-base` for a common-ancestor comparison, or `--source-mode working-tree --base HEAD --untracked relative/new_file.py` for working changes. Working-capture output must be outside the repository being analyzed. See the [CLI guide](backend/README.md#local-analysis) for details.

## Optional AI review

HENKA supports **OpenAI, Anthropic, and local OpenAI-compatible endpoints** through configured provider profiles. Both AI strategies run through LangGraph over selected evidence groups, with independent criticism and bounded follow-up.

To enable a provider:

1. Use [the example profiles](config/providers.example.json) as a template for your private `config/providers.json`. The setup helper initially creates an empty profile list; edit that file to keep only the profiles you want.
2. Set the actual model, reachable endpoint where applicable, context window, and supported output mode. Reference credentials through environment-variable names in the profile, and supply their values in the server environment.
3. For cloud use, configure explicit egress permission and input/output pricing in the profile, and allow source excerpts for the registered repository. Local-only investigations never silently fall back to cloud providers.
4. Refresh the private configuration copy and restart the consumers:

```bash
docker compose run --rm --no-deps provider-config
docker compose restart api worker
```

If keys or other environment variables changed, recreate the consumers with `docker compose up -d --force-recreate api worker` as well. Use the same Compose overrides as your deployment.

Choose the configured profile and review budget in a new investigation:

| Policy | Maximum change groups | Maximum inference calls | Aggregate input/output token caps |
| --- | --- | --- | --- |
| Quick | 2 | 4 | 16,000 / 4,096 |
| Standard | 4 | 12 | 60,000 / 12,000 |
| Deep | 8 | 24 | 120,000 / 24,000 |

These are ceilings, not promised coverage. Context, source size, verification reservations, and the shared deadline can reduce the reviewed scope. Full requests include schemas, tools, and history; unavailable exact counting is labeled as a conservative estimate. Local models vary in structured-output reliability and may hit output limits. Failed or truncated responses remain explicit partial work.

For local-server networking, private-file handling, native CLI configuration, token counting, and optional embeddings, read [AI configuration](ai_services/README.md) and [provider setup](docs/LOCAL_DEVELOPMENT.md#configure-ai-providers).

## Contributing

**There is useful work here for Python developers, frontend developers, AI engineers, testers, and documentation contributors.** You can make a meaningful first contribution without a model account or prior LangGraph experience.

Try the demo, follow a piece of evidence, and tell us what was unclear. A clearer error message, an accessible interaction, or a focused regression case can make the next person's first run much easier.

| If you enjoy… | A place to start |
| --- | --- |
| Python and static analysis | Add a supported-resolution or explicit-uncertainty case in [`packages/analysis/tests/`](packages/analysis/tests/) |
| React and accessibility | Improve keyboard/focus behavior or coverage explanations in [`frontend/src/features/`](frontend/src/features/) |
| Provider integrations | Add a bounded wire-contract regression in [`ai_services/tests/test_providers.py`](ai_services/tests/test_providers.py) |
| Evaluation and testing | Add a controlled development case or improve evaluation reporting in [`benchmarks/`](benchmarks/) |
| Documentation and developer experience | Improve a setup explanation, sanitized example, or troubleshooting step |

A practical first-contribution path:

1. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks, and engineering boundaries.
2. Pick a [smaller contribution](docs/ROADMAP.md#smaller-contributions-to-start-with), or a roadmap item with a scope you can explain. Roadmap IDs are planning references, not existing issue assignments.
3. Describe the problem and intended outcome in an issue before a substantial change. Include a minimal, sanitized reproduction for a bug.
4. Make a focused change, run the relevant checks, and open a PR explaining the resulting behavior and how you verified it.

The [roadmap](docs/ROADMAP.md) includes priorities, code locations, dependencies, and acceptance criteria for larger work. Its first priorities are reliable AI output, useful review coverage, and stronger evaluation on real changes. Framework adapters, language support, editor navigation, and team deployment are further directions.

## How HENKA works

```mermaid
flowchart LR
    Input[Git comparison or working capture] --> Analysis[Python repository analysis]
    Analysis --> Evidence[Evidence and impact paths]
    Evidence --> Report[Dashboard and exports]
    Evidence --> AI[Optional bounded LangGraph review]
    AI --> Report
```

The CLI and worker share one deterministic engine. It indexes pinned source, resolves supported relationships conservatively, and traces bounded impact paths. Optional AI receives compact evidence packets; publication checks source and evidence identity. PostgreSQL-backed workers retain durable progress, cancellation state, and spending reservations across recovery.

| Directory | Responsibility |
| --- | --- |
| [`frontend/`](frontend/) | React/TypeScript dashboard and API client types |
| [`backend/`](backend/) | FastAPI, CLI, persistence, durable workers, integrations |
| [`ai_services/`](ai_services/) | Provider adapters, LangGraph reviews, budgets, criticism |
| [`packages/analysis/`](packages/analysis/) | Snapshots, Python analysis, graph, tests, evidence |
| [`packages/contracts/`](packages/contracts/) | Shared requests, reports, and evidence schemas |
| [`benchmarks/`](benchmarks/) | Controlled fixture generators, ground truth, evaluation |
| [`docs/`](docs/) | Roadmap, implementation status, architecture decisions, guides |

Parsing facts and validated analyst results can be reused under versioned identities; cached drafts still receive fresh criticism. Immutable payload references keep large reports out of repeated progress checkpoints. The [architecture decisions](docs/adr/) explain the boundaries.

## Development and checks

For a native development environment, use Python 3.12, uv, and Node.js 24, matching the frontend CI runtime:

```bash
uv sync --frozen --all-packages --all-extras
uv run --no-sync pytest -q
```

Frontend:

```bash
cd frontend
npm ci
npm test
npm run format:check
npm run build
```

These are starting checks; [CONTRIBUTING.md](CONTRIBUTING.md#validate-a-change) documents formatting, lint, types, generated contracts, isolated PostgreSQL integration tests, and browser journeys. PostgreSQL cases skip without a dedicated test database; ordinary unit tests need no paid provider. Use the [local development guide](docs/LOCAL_DEVELOPMENT.md#frontend-development) for hot reload against Docker.

## Current scope

HENKA is a **local MVP with experimental AI review**. The strongest starting point is Python structural analysis with inspectable evidence.

- Dynamic dispatch, reflection, framework behavior, and unsupported languages retain explicit limits.
- Static test discovery describes inspected relationships and assertions; executing tests is a separate opt-in operation.
- AI reviews selected groups. Deferred or incomplete source has no AI review guarantee, and valid citations alone do not prove a defect.
- Controlled benchmark results do not establish general repository accuracy or an advantage for multiple agents.
- GitHub read-only ingestion and explicit isolated test execution are available through separate configuration. Automatic PR comments/checks, approvals, and merges are not enabled.
- The deployment targets one trusted local workspace. Shared-user authorization and isolation are future work.

Read the [verification record](docs/IMPLEMENTATION_STATUS.md) for what was measured and the remaining model/runtime limitations.

## Documentation

| You want to… | Read |
| --- | --- |
| Make a contribution | [Contribution guide](CONTRIBUTING.md) |
| Choose future work | [Contributor roadmap](docs/ROADMAP.md) |
| Understand verified behavior and limitations | [Implementation status](docs/IMPLEMENTATION_STATUS.md) |
| Configure mounts, Adminer, providers, or optional integrations | [Advanced local setup](docs/LOCAL_DEVELOPMENT.md) |
| Work on the API, CLI, or GitHub integration | [Backend guide](backend/README.md) and [OpenAPI schema](docs/openapi.json) |
| Work on AI reviews and accounting | [AI services guide](ai_services/README.md) |
| Work on deterministic code analysis | [Analysis guide](packages/analysis/README.md) |
| Run or extend evaluations | [Benchmark guide](benchmarks/README.md) |
| Understand the original design | [Implementation plan](docs/IMPLEMENTATION_PLAN.md) and [project brief](docs/HENKA_Project_Brief_for_Codex.md) |

## License

A project license has not been added yet. Choosing and documenting it is a maintainer task tracked as HENKA-04 in the [roadmap](docs/ROADMAP.md#henka-04--prepare-a-reproducible-public-contribution-workflow).
