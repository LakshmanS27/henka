# Contributing to HENKA

Start with the [project status and roadmap](docs/ROADMAP.md). It identifies proposed work, code locations, dependencies, and acceptance criteria. For a substantial change, propose an issue referencing its roadmap ID and explain the intended behavior before building a large implementation. Roadmap IDs are planning references, not existing issue assignments.

## Repository layout

| Directory | Responsibility |
| --- | --- |
| `frontend/` | React/TypeScript dashboard, generated API types, component/browser tests |
| `backend/` | FastAPI, CLI, worker orchestration, PostgreSQL persistence, integrations |
| `ai_services/` | Provider adapters, LangGraph review workflow, budgets, tools, criticism |
| `packages/analysis/` | Git/working snapshots, Python parsing/resolution, impact graph, test observations, evidence |
| `packages/contracts/` | Shared request, report, evidence, and finding schemas |
| `benchmarks/` | Fixture generators, ground truth, evaluation runner |
| `docs/adr/` | Architecture decisions and boundaries |

## Set up a development checkout

Native analysis and process isolation target Linux/WSL2. Use Python 3.12, uv, Node.js 24 for the frontend checks used by CI, and Git. Docker Compose is needed for the application and PostgreSQL/browser integration checks. A model key is not required for deterministic development or ordinary unit tests.

From the project root:

```bash
uv sync --frozen --all-packages --all-extras
cd frontend
npm ci
cd ..
```

To run the local demo:

```bash
python3 scripts/setup_local.py --demo
docker compose up --build -d
```

Open `http://localhost:8080` and connect using the generated local `.env` token. Register `/repositories/sample-commerce`. See [README](README.md) for revision comparisons, working-change previews, repository mount paths, and provider configuration. The setup helper preserves existing configuration; it only creates the sample repository if it is absent.

Use the [development Compose override](README.md#development-and-checks) for frontend hot reload and native API/database access. Keep PostgreSQL tests separate from your application database.

## Validate a change

Run checks relevant to the touched area. Application/AI contract changes generally need the Python checks below; documentation-only changes need links, commands, examples, and ignore rules checked rather than model calls.

```bash
uv run --no-sync ruff check packages backend ai_services scripts
uv run --no-sync ruff format --check packages backend ai_services scripts
uv run --no-sync mypy packages/contracts/src packages/analysis/src backend/src ai_services/src
uv run --no-sync pytest -q
uv run --no-sync python scripts/export_openapi.py --check
```

Without `HENKA_TEST_DATABASE_URL`, PostgreSQL integration cases skip. To exercise them, set that variable to a **dedicated disposable PostgreSQL instance** using the SQLAlchemy `postgresql+psycopg://` URL format and a role with permission to create/drop test databases. Each integration test creates and removes its own temporary database. Do not use deployed application credentials for this purpose.

Frontend checks:

```bash
cd frontend
npm test
npm run format:check
npm run build
cd ..
```

For browser journeys, use a disposable demo deployment rather than a workspace with important history; the tests create repository registrations and investigations:

```bash
cd frontend
npm exec -- playwright install chromium
npm run test:e2e
cd ..
```

The tests can read the local `.env` token or use explicit `HENKA_E2E_URL` and `HENKA_E2E_TOKEN` overrides. `HENKA_E2E_WORKING_REPOSITORY` enables the working-capture journey and must identify a controlled repository mounted in that deployment, with tracked edits and an untracked `new_contract.py`; inspect [the test](frontend/tests/e2e/investigation.spec.ts) for its fixture expectations. Do not use your personal working repository as that fixture.

The development benchmark makes no model calls in its default mode:

```bash
uv run --no-sync python -m benchmarks.runners.run \
  --split development --output ./benchmarks/results/development.json
```

Keep validation and holdout use aligned with [benchmark policy](benchmarks/README.md). Do not tune on or routinely rerun the locked holdout. Live-provider runs require deliberate provider/data-policy configuration and consume the configured budget; they are not required for ordinary unit-test contributions. Record transport mocks and live checks separately.

## API and schema changes

The OpenAPI document and frontend API schema are intentionally versioned source artifacts. After changing public API/contracts, run these from their respective directories:

```bash
uv run --no-sync python scripts/export_openapi.py
cd frontend
npm run generate:api
cd ..
```

Review and include `docs/openapi.json` and `frontend/src/api/generated/schema.ts` when their contents change. Include an Alembic migration for database changes and explain compatibility with existing reports, captures, caches, and interrupted workflows. Keep `uv.lock` and `frontend/package-lock.json` with intentional dependency changes.

## Engineering boundaries

- Deterministic analysis stays usable without AI, a server, or a database. Do not import or execute the analyzed repository during static analysis.
- Reports and tools read pinned Git bytes or immutable working captures. Do not stash, commit, modify the index, or recapture a changing workspace during recovery.
- Every model request, retry, tool, and follow-up uses the configured aggregate budget and source-egress policy. Preserve independent verification and conservative unknown-usage accounting across restarts.
- A valid source citation does not prove a defect, runtime dependency, or executed coverage. Keep candidate/unresolved relationships and failed/deferred review scope explicit.
- Preserve active-attempt/generation fences for durable state and publication. See the [architecture decisions](docs/adr/) before changing these boundaries.

## What belongs in a contribution

Include a concise problem statement, final behavior, affected scope, relevant validation, and material limitations. Use temporary generated repositories for new cases and controlled provider transports for unit tests. Keep changes focused enough to review.

The root [`.gitignore`](.gitignore) excludes private environments and profiles, credentials, analyzed repository clones, runtime reports/captures/caches, generated benchmark results, dependencies, build output, local databases, and editor/agent state. Keep sanitized `.env.example`/provider examples, fixture generators, ground truth, lockfiles, migrations, and generated API contracts in Git. A `.gitignore` rule does not untrack files already committed; inspect staged content before publishing. Sanitize issue attachments as well as commits.

No project license is present in this snapshot. Maintainers need to choose and document the license and contribution terms before presenting a public release as licensed open source; this guide does not assign those terms.
