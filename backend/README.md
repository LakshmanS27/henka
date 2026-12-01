# HENKA backend

The backend provides the database-free CLI, authenticated local API, PostgreSQL persistence, and Procrastinate investigation worker. The deterministic engine lives in `packages/analysis`; AI dependencies are loaded only when an AI mode is selected.

Run commands from the repository root. The main README describes dependency installation and Docker Compose setup.

## Local analysis

```bash
uv run --package henka-backend henka analyze \
  --repo ./repositories/sample-commerce \
  --base main --target feature/discount-update \
  --mode deterministic --output ./artifacts/discount
```

This writes `manifest.json`, `report.json`, and `report.md`. Add `--json` to print the structured report. Analysis reads committed objects and never checks out or executes the repository. `--comparison merge-base` compares the branch's common ancestor with the target instead of comparing exact tips.

AI modes are `single-agent` and `multi-agent`; select a configured profile with `--provider-profile`. CLI inference permits local profiles by default. `--allow-cloud` explicitly permits the selected configured cloud profile, whose own egress and pricing policy must also permit the request.

Working changes use the current tracked file contents plus explicitly selected untracked Python files. Staged and unstaged changes are captured together without writing Git objects, refs, the index, or repository source:

```bash
uv run --package henka-backend henka analyze \
  --repo ./repositories/sample-commerce --base HEAD --target HEAD \
  --source-mode working-tree --untracked new_consumer.py \
  --review-policy quick --output /tmp/henka-working-review
```

The output includes a private `source-capture.json` alongside the reports. Working review output and cache storage must be outside the selected repository. A report's `target_sha` remains the actual HEAD anchor; `source_mode=working-tree`, `workspace_hash`, and workspace evidence identify its captured content rather than claim an uncommitted Git commit exists.

AI review policies are `quick`, `standard`, and `deep`. They select bounded related change groups and reserve independent verification capacity instead of running every specialist on every change. Reports list reviewed, partly reviewed, deferred, and failed scope explicitly. Parsed blobs and validated structured analyst results may be reused; cached analyst drafts are rebound to current evidence IDs and checked by a fresh critic before publication.

## API and worker

Configuration is deployment-owned environment data:

| Variable | Purpose |
| --- | --- |
| `HENKA_DATABASE_URL` | SQLAlchemy PostgreSQL URL using `postgresql+psycopg://` |
| `HENKA_API_TOKEN` | Required bearer access token; never expose it in built frontend files |
| `HENKA_REPOSITORY_ROOTS` | JSON array or comma-separated allowlisted server directories |
| `HENKA_ARTIFACT_ROOT` | Managed artifact directory shared with the worker |
| `HENKA_CACHE_ROOT` | Private parse/review cache outside analyzed repositories; default `/tmp/henka-<uid>/cache`, use a persistent volume such as `/data/cache` for Compose |
| `HENKA_ALLOWED_ORIGINS` | Allowed browser origins as JSON array or comma-separated values |
| `HENKA_ALLOWED_HOSTS` | Allowed HTTP Host values |
| `HENKA_AI_PROFILES` | Inline provider profile JSON; mutually exclusive with the profile file |
| `HENKA_AI_PROFILES_FILE` | Provider profile JSON file path |
| `HENKA_AI_DEFAULT_PROFILE` | Default AI profile ID |
| `HENKA_INVESTIGATION_TIMEOUT_SECONDS` | Investigation deadline, default 600 seconds |
| `HENKA_LEASE_SECONDS` | Abandoned-attempt lease, default 90 seconds |
| `HENKA_MAX_PENDING_INVESTIGATIONS` | Local queue admission limit, default 100 |

```bash
uv run --env-file .env --package henka-backend henka migrate
uv run --env-file .env --package henka-backend henka serve
uv run --env-file .env --package henka-backend henka worker
```

`migrate` applies Alembic migrations and initializes a fresh Procrastinate schema. Future queue-version upgrades must follow Procrastinate's migration instructions; this command does not destructively reinitialize existing queue tables. `serve` binds to `127.0.0.1:8000` by default. Compose explicitly binds within the container and publishes through loopback.

All `/api/v1` endpoints require `Authorization: Bearer <token>`, except the separately signed GitHub webhook. `/health` is public liveness; `/health/ready` checks database connectivity. Interactive API documentation is at `/docs`.

Register a permitted local repository:

```json
POST /api/v1/repositories
{
  "path": "/repositories/sample-commerce",
  "name": "Commerce",
  "data_policy": "local_only"
}
```

`cloud_allowed` permits selecting configured cloud profiles. Existing registrations cannot silently change their data policy through another registration request. A server filesystem path identifies content on the server; it is not a browser upload or a path on another computer.

Create an investigation:

```json
POST /api/v1/investigations
Idempotency-Key: a-client-generated-request-key
{
  "repository_id": "registered-repository-id",
  "base": "main",
  "target": "feature/discount-update",
  "comparison": "direct",
  "mode": "deterministic",
  "max_depth": 3,
  "max_nodes": 1000
}
```

The API resolves refs immediately and saves their SHAs. Its 202 response contains the investigation ID. `GET /api/v1/investigations/{id}` includes a completed structured report; list responses omit that report. Creation and Procrastinate enqueueing share the same PostgreSQL transaction. Reusing the idempotency key with a different request returns 409.

For working changes, pass `source_mode: "working-tree"`, `base: "HEAD"`, `target: "HEAD"`, and an explicit `untracked_paths` array. Creation captures an immutable, owner-only source bundle before enqueueing. The worker and every recovered attempt read that bundle, including its base source, rather than the later working tree or moved HEAD. Concurrent retries with the same idempotency key retain the first admitted capture. Rollback and queued cancellation remove their owned captures. Successful source bundles remain available for report verification.

`POST /api/v1/investigations/preview` accepts the same request and performs no model calls or queue mutation. It lists changed paths, exclusions, candidate untracked files, configured context capabilities, and review-budget forecasts. Before indexing, forecasts are explicitly budget ceilings; cached deterministic analysis can provide a more specific packet plan. Send its `capture_hash` as `expected_capture_hash` when creating a working investigation. A change after preview returns 409 and requires a refreshed preview. `capture_hash` identifies the complete bundle; `workspace_hash` identifies target content.

Migration `0003` adds repository/policy/source-scoped review cache and payload references. Deterministic stage reports and graph report/packet payloads share immutable private documents, so graph checkpoints do not repeatedly contain full source/report data. PostgreSQL cache/payload operations are fenced by the active attempt and investigation ownership. The CLI uses private file adapters without requiring PostgreSQL. Cache keys include model configuration/revision, policy, prompt/schema versions, and normalized evidence; configure `model_revision` for mutable local aliases and use `review_cache_ttl_seconds: 0` to disable review caching. Existing completed reports and legacy inline deterministic checkpoints remain readable.

Repository and investigation lists use `limit` and `cursor`, returning `items` and `next_cursor`. Findings accept their returned `cursor` or an explicit `offset`, plus `limit`, with optional `status` and `risk_band` filters. Graph queries accept `symbol_id`, `snapshot_id`, `path_id`, `depth`, and `limit` and return a bounded subgraph. Reports export as `?format=json` or `?format=markdown`. Evidence IDs are resolved within the selected investigation.

Workers preserve deterministic checkpoints before AI work, recover abandoned queue jobs, and fence writes by attempt ID and generation. Cancellation is persisted and checked throughout execution. Model failures preserve deterministic results in a partial report. A cancelled or superseded worker cannot publish a late report. Reports undergo source/evidence/path verification against the pinned Git blobs before publication.

## Optional GitHub webhooks

The integration accepts signed pull-request events for **pre-registered local mirrors**. Configure `HENKA_GITHUB_WEBHOOK_SECRET` and `HENKA_GITHUB_REPOSITORIES` as a JSON mapping from `owner/name` to registered repository ID. Submit GitHub events to `/api/v1/integrations/github/webhook`.

The handler validates the SHA-256 signature, event/action, delivery ID, configured repository, and immutable base/head SHAs. Repeated deliveries create one investigation. Payload clone URLs, filesystem paths, and fork remotes are never used. By default, required objects must already exist in the registered local mirror.

For GitHub App ingestion, install the optional `github` extra and configure `HENKA_GITHUB_APP_ID`, `HENKA_GITHUB_APP_PRIVATE_KEY_FILE`, `HENKA_GITHUB_INSTALLATIONS` as a mapping from `owner/name` to installation ID, and `HENKA_GITHUB_MIRROR_ROOT` as a managed mirror directory. The app needs read access to repository contents and pull requests. Its short-lived installation tokens are limited to the selected repository and read-only permissions.

```bash
uv run --env-file .env --package henka-backend --extra github henka analyze-pr \
  --repository example/commerce --number 42 --output ./artifacts/pr-42
```

This reads PR metadata and its immutable merge base from GitHub, fetches exact commit objects into the configured managed mirror without a source checkout, and analyzes the effective base against the pinned head. Original PR base/head and comparison strategy remain in report metadata. Repository URLs are constructed from the configured GitHub identity, never copied from a payload. Credentials are passed through private environment/askpass handling and are not persisted in Git configuration or report artifacts.

Webhook fetching additionally requires `HENKA_GITHUB_FETCH_ENABLED=true`. Map a registered repository ID in `HENKA_GITHUB_REPOSITORIES` and include the managed mirror root under `HENKA_REPOSITORY_ROOTS`. The webhook quickly queues the signed immutable revisions; App authentication and isolated fetching occur in the durable worker's resolving stage. The worker validates the managed snapshot path, configured repository identity, and unchanged PR revisions before analysis, then checkpoints its effective merge base and snapshot location. The registration retains the repository's name and data policy while each investigation records its own managed snapshot. App fetching is disabled by default. Publishing GitHub checks/comments is not enabled; reports remain local/read-only.

## Optional test execution

Static discovery never imports tests. Explicit execution is available through a trusted local Docker host:

```bash
uv run --package henka-backend henka run-tests \
  --repo ./repositories/sample-commerce --target HEAD \
  --image sha256:YOUR_PREBUILT_IMAGE_ID \
  --test tests/test_pricing.py --timeout 60 \
  --output ./artifacts/test-execution.json
```

Use an actual 64-character image digest or a registry image pinned with `@sha256:`. The prebuilt image must include Python, pytest, and the repository's required dependencies. The runner never pulls or installs dependencies. `--collect-only` performs pytest collection within the same isolation boundary.

The runner exports raw tracked files from the commit, rejects unsafe paths, and skips symlinks/submodules with a manifest. Docker receives read-only source, no host credentials or socket, no network, an unprivileged user, dropped capabilities, and CPU/memory/process/time limits. A fixed isolated bootstrap loads the installed pytest before project imports, clears repository `addopts`, and records collection/execution counts. Missing pytest, collection/import errors, no tests, setup failures, and resource failures are reported as setup failures rather than application regressions. Exit zero without observed test-function execution cannot produce a passed execution result. Temporary directories and containers are removed on completion, failure, timeout, or cancellation. The Compose worker has no Docker socket and cannot use this optional host-only runner unless an operator explicitly supplies a separate execution facility. Ordinary Docker isolation is not a guarantee suitable for hostile shared hosting.

## Verification

```bash
uv run pytest backend/tests -q
HENKA_TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/development \
  uv run pytest backend/tests/test_postgres_integration.py -q
```

The integration role needs `CREATEDB`. Each integration test creates and drops its own `henka_test_<UUID>` database, applies real migrations, and verifies queue atomicity, worker execution, cancellation, and report artifacts. Production persistence requires PostgreSQL; the injected SQLite engine is used only for isolated unit tests.
