# Advanced local setup and operations

Start with the [README quick start](../README.md#quick-start) for your first investigation. This guide covers repository mounts, provider settings, local services, and optional integrations. Commands run from the repository root unless a block changes directories. Contributor checks and pull-request expectations are in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Repository mounts and local services

To analyze your repositories, set `HENKA_REPOSITORIES_DIR` in `.env` to a host directory containing Git repositories. Docker mounts it read-only at `/repositories`. Register the corresponding container path. Objects required by the selected revisions must exist locally; static analysis never fetches them implicitly.

For example, with `HENKA_REPOSITORIES_DIR=/home/you/projects`, the WSL repository `/home/you/projects/my-app` becomes `/repositories/my-app` in the registration form. Replace the configured host prefix with `/repositories`; keep the remaining subfolders. If you mount the repository itself, register `/repositories`. Windows Explorer's `\\wsl.localhost\Ubuntu\...` address refers to the WSL location; use the Linux `/home/...` path in `.env` and the container `/repositories/...` path in the UI.

After changing this setting, run `docker compose up -d --force-recreate api worker` so both services receive the new mount. HENKA runs as a nonroot user (UID 10001); the mounted directory and repository subdirectories must allow that user to read and traverse them. A private home directory with mode `0750` can prevent access even when the repository below it is `0755`. Mount a readable project directory directly rather than changing your home-directory permissions. Existing repository registrations retain their container paths when the mount root changes.

The dashboard port binds to loopback. API credentials and model keys remain on the server. Repository registration defaults to local-only data policy. GitHub ingestion and test execution require separate explicit configuration or commands.

```bash
docker compose logs --tail 60 api worker
docker compose down
```

`down` preserves investigation history and artifacts. Removing Docker volumes deletes that data and should be a deliberate maintenance action.

## Inspect PostgreSQL with Adminer

Adminer starts with Docker Compose and is available at **http://localhost:8081** on the local machine. To add it to an already running installation, run `docker compose up -d adminer`.

Log in with these values:

| Field | Value |
| --- | --- |
| System | PostgreSQL |
| Server | `postgres` |
| Username | `henka` |
| Password | The `POSTGRES_PASSWORD` value in your private `.env` |
| Database | `henka` |

The server name is the Compose service name, not `localhost`. The port binds to loopback; PostgreSQL needs no additional host port. To use another Adminer port, set `HENKA_ADMINER_PORT` in `.env` and recreate the service with `docker compose up -d adminer`. Adminer uses the [official Docker image](https://hub.docker.com/_/adminer).

## Configure AI providers

Copy `config/providers.example.json` into the private `config/providers.json`, remove profiles you do not use, and set actual model IDs. Provider keys are environment-variable references, never literal JSON values. Docker passes `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` from `.env` to the backend and worker.

Keep the host profile file private, for example mode `0600`. On startup, the one-shot `provider-config` service copies at most 100 KB into a private Docker volume with directory mode `0700` and file mode `0400`, owned by the application's nonroot user. The API, worker, and migration service mount that volume read-only. The initializer has no network and does not change host permissions or print profile contents.

After changing the host profile file, refresh the private copy and restart the model consumers:

```bash
docker compose run --rm --no-deps provider-config
docker compose restart api worker
```

Use the same Compose overrides as the running installation. If model keys in `.env` change, run `docker compose up -d --force-recreate api worker` after refreshing the profile copy so the containers receive the new environment.

For a custom local model, configure an OpenAI-compatible endpoint and the model ID it serves. In Docker, `127.0.0.1` refers to the container; `host.docker.internal` is mapped to the host gateway. Configure the server to accept the container's connection, or use a reachable private service address. Native CLI profiles can use a loopback endpoint directly.

Cloud profiles require `allow_cloud_egress: true`, input/output prices per million tokens, and a `pricing_version`. Supply values matching your provider/account rather than copying an assumed price. The repository must also permit cloud analysis. Local-only investigations never fall back to cloud providers.

```json
{
  "id": "local",
  "provider": "local",
  "model": "your-served-model",
  "base_url": "http://127.0.0.1:11434/v1",
  "local_only": true,
  "supports_tools": true,
  "structured_output": "tool"
}
```

Store profiles as a JSON array or a map keyed by profile ID. For native usage:

```bash
uv sync --all-packages --all-extras
export HENKA_AI_PROFILES_FILE=/absolute/path/to/providers.json
export HENKA_AI_DEFAULT_PROFILE=local
uv run --no-sync henka analyze \
  --repo ./repositories/sample-commerce \
  --base main --target feature/discount-update \
  --mode multi-agent --provider-profile local \
  --output ./artifacts/ai-demo
```

Cloud CLI use additionally requires `--allow-cloud`. Both single-agent and multi-agent modes use bounded context, strict schemas, provenance checks, and an independent critic. Unsupported capabilities and provider failures remain explicit; useful deterministic results are retained when an AI stage cannot finish.

All AI modes run through a LangGraph `StateGraph`. Change groups are prioritized using production dependencies and packed with before/after source hunks, callers, test assertions, and uncertainty. An analyst and independent critic review each selected group; follow-up stays inside the same budget. The report separates static and AI findings and lists reviewed, failed, and deferred groups. A group outside the budget has no AI review guarantee. See [AI configuration and budgets](../ai_services/README.md) and the [optimization design](REVIEW_OPTIMIZATION_PLAN.md).

Configure `context_window_tokens` to the served model's actual deployment limit; the default 8,192 is a conservative deployment assumption, not automatic model detection. `max_input_tokens_per_request`, `max_output_tokens`, and `context_safety_margin_tokens` bound each complete request, including schemas and tools. The default `token_counting: "utf8"` uses a labeled conservative byte estimate. OpenAI profiles can use an explicitly preloaded matching `tiktoken` tokenizer; provider counting uses a configured count endpoint (Anthropic has a native messages count adapter). Tokenizer vocabularies are never downloaded during a review. If counting is unavailable, the conservative fallback is reported. Context overflow causes repacking or explicit deferral, rather than retrying an unchanged oversized prompt.

| Review budget | Maximum groups | Maximum model calls, including retries | Aggregate input cap | Aggregate output cap |
| --- | --- | --- | --- | --- |
| Quick | 2 | 4 | 16,000 | 4,096 |
| Standard | 4 | 12 | 60,000 | 12,000 |
| Deep | 8 | 24 | 120,000 | 24,000 |

These are ceilings, not expected usage or promised coverage. Smaller context windows, verification reservations, configured limits, deadlines, and evidence size can reduce reviewed scope. Preview distinguishes pre-index ceilings from cached-analysis estimates; actual requests and usage are recorded in the final report. Unpriced local profiles show token accounting without inventing a monetary cost.

Compose persists private parsing facts in the `analysis-cache` volume at `/data/cache` (`HENKA_CACHE_ROOT` for native deployments). Cache keys bind source content, paths, parser version, and source roots; dependency resolution is recomputed from the selected snapshots. Structured review caching binds model/profile revision, prompts, policy, and evidence and still requires fresh independent criticism. Immutable payload references keep large reports out of repeated AI checkpoints. Migration `0003` adds the durable cache/payload references while preserving earlier reports.

Optional semantic discovery uses `HENKA_AI_EMBEDDING_PROFILE` to select a separate configured OpenAI-compatible embedding model. It shares the investigation's budgets and data policy, indexes a bounded evidence set, and exposes candidate matches to the investigators. It does not turn similarity into a dependency edge. Leave the variable empty to use structural and lexical retrieval alone.

## Frontend development

For live frontend development against Docker:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up --build -d
cd frontend
npm run dev
```

The override exposes the API on loopback port 8000 and PostgreSQL on 55433. Frontend development uses port 5173 and proxies `/api` to the API.

## Optional test execution

Execution is an explicit CLI operation, unavailable to default analysis and model tools. Build a trusted test image with required dependencies first:

```bash
docker build -f infra/docker/test-runner.Dockerfile -t henka-test-runner:local .
docker image inspect henka-test-runner:local --format '{{.Id}}'
```

Pass the returned immutable image ID:

```bash
uv run --no-sync henka run-tests \
  --repo ./repositories/sample-commerce --target feature/discount-update \
  --image sha256:YOUR_IMAGE_ID \
  --test tests/test_checkout.py \
  --output ./artifacts/test-execution.json
```

`--collect-only` also executes inside the sandbox. The runner exports pinned tracked files, refuses unsafe selectors, disables network, uses a nonroot user and read-only source, drops capabilities, limits resources, and writes an execution artifact. Setup/collection failures are distinguished from failed tests. The application containers do not receive a Docker socket. This optional local runner does not establish isolation suitable for hostile multi-tenant hosting.

`scripts/check_sandbox.py --image <immutable-image-ID>` verifies the actual nonroot identity, absent host credentials/socket, read-only source, disabled network, and resource limits using a disposable repository.

## GitHub and API

The API is versioned under `/api/v1` and requires a bearer token. It supports repository registration, investigation creation/history/cancellation, evidence, bounded graph queries, findings, and exports. Schemas are in [docs/openapi.json](openapi.json).

GitHub integration supports signed PR webhooks with delivery deduplication and deployment-controlled repository mappings. Optional GitHub App ingestion resolves PR metadata and immutable merge-base/head objects before analysis. Credentials, repository permissions, and mirror roots are configured by the deployment. See [backend configuration](../backend/README.md) for exact settings and `henka analyze-pr --help` for the CLI.

For Docker App ingestion, configure the commented GitHub settings in `.env`, including the host private-key path and repository/installation mappings, then use:

```bash
docker compose -f compose.yaml -f compose.github.yaml up --build -d
```

The optional initialization job copies the key into an owner-only credential volume. Only the worker mounts that volume, read-only; the key is not baked into an image or mounted into the API. Managed mirrors persist in a separate writable volume at `/data/github`. The default deployment leaves App fetching disabled. GitHub must be able to reach the signed webhook endpoint through your deployment's configured network entry point; the default dashboard stays on loopback.

HENKA does not approve or merge changes. Findings support engineering review and validation; they do not certify that a change is safe.
