# Budgeted AI change reviews

`henka-ai` reviews immutable Python change reports using OpenAI, Anthropic, or a deployment-controlled OpenAI-compatible local endpoint. Deterministic analysis remains independent of this package. Models receive selected evidence packets, never a request to ingest the complete repository. Stored packets retain full provenance; a model view removes duplicate identifiers and internal bookkeeping while preserving source, test observations, counterevidence, and material scope limitations. No role executes source code, modifies files, or approves changes.

## Provider configuration

Copy `profiles.example.json` to a private profile file and set `HENKA_AI_PROFILES_FILE`, or use `HENKA_AI_PROFILES` inline JSON. The two settings are mutually exclusive. Keys stay in server environment variables referenced by `api_key_env`. Local-only repository policy applies to reviewers, critics, embeddings, and counting requests; cloud fallback is never implicit.

Declare the actual deployment context window in `context_window_tokens`. Its default of 8,192 is a configured assumption, not model discovery. `max_input_tokens_per_request`, `max_output_tokens`, and `context_safety_margin_tokens` apply to the complete prepared provider request, including messages, schemas, and advertised tools.

- `token_counting: "utf8"` uses a conservative serialized UTF-8 bound and reports that method explicitly.
- `token_counting: "tiktoken"` is available for matching OpenAI models. The deployment must preload the tokenizer vocabulary outside investigations; a cold or unavailable tokenizer falls back conservatively without downloading during a review. Serialized-tokenizer accounting remains an estimate of rendered input.
- `token_counting: "provider"` uses the served model's count endpoint. Anthropic has a messages count adapter. Other profiles must configure `token_count_endpoint`; count requests preserve the configured origin, credentials, policy, deadline, and bounded traffic. An unavailable counter falls back explicitly.

`structured_output: "tool"` uses a final `submit_result` function. Models without tool calling can use `supports_tools: false` with `json_object` or `json_schema`; these receive packed evidence and cannot retrieve interactively. All outputs still pass strict schemas and provenance checks.

Cloud profiles require `allow_cloud_egress: true`, input/output prices per million tokens, and a `pricing_version`, plus repository permission. An unpriced local profile reports token/latency accounting without inventing a dollar cost. Set `model_revision` when known; a model alias alone is not proof that deployed weights stayed unchanged. `review_cache_ttl_seconds` bounds cache reuse (zero disables it).

## Review workflow

```python
from henka_ai import enhance_report

report = await enhance_report(
    deterministic_report,
    profile="local",
    mode="single",
    review_policy="standard",
    local_only=True,
)
```

The versioned LangGraph workflow groups related changes, prioritizes production impact, packs complete changed-source hunks and selected callers/tests, runs a focused analyst, and requests independent criticism. Oversized or unparsed source is deferred honestly; headers alone do not establish a completed source review. Tool responses and conversation growth remain bounded. Initial packing reserves room for a tool exchange or compact schema correction. Repairs contain bounded field/type hints, never an echo of malformed output; compacted retrieval history preserves source and counterevidence. Follow-up is conditional and must leave room for another independent verification. Multi-agent mode can select a targeted test/dependency specialist for that follow-up instead of running every role across the same broad context.

A supported finding is a conditional risk, not a confirmed defect. Valid citations do not establish runtime behavior or executed coverage. Empty AI findings are a valid result. Publication rechecks source identity, evidence IDs, dependency paths, scoring, and verification outcomes.

| Policy | Maximum groups | Maximum inference calls | Input cap | Output cap | Maximum output per call |
| --- | --- | --- | --- | --- | --- |
| Quick | 2 | 4 | 16,000 | 4,096 | 1,024 |
| Standard | 4 | 12 | 60,000 | 12,000 | 1,536 |
| Deep | 8 | 24 | 120,000 | 24,000 | 2,048 |

Analyst input per call is capped at 4,096 / 8,192 / 12,000 respectively; Quick criticism can use 6,144 to include the complete finding and evidence. Explicit deployment limits can lower these caps. These are ceilings, not promised coverage. Output reservations also adapt to model capacity. Retries, repairs, criticism, embeddings, tools, and follow-up share the same cumulative limits and absolute deadline. Verification capacity is protected before an analyst dispatches. Ambiguous interrupted requests retain conservative charges on recovery. Checkpoints do not guarantee exactly-once remote execution.

`metadata.ai.coverage` lists reviewed, failed, and deferred groups. `request_accounting` identifies the count method and configured window for each request. `budget` records cumulative accounted usage and uncertain reservations. `review_cache` reports reuse. The dashboard distinguishes static findings from AI findings and explicitly identifies zero-call AI runs. Preview forecasts are labeled pre-index ceilings or cached-analysis estimates rather than actual usage.

## Persistence and working source

Standalone calls use a fresh thread and in-memory checkpointer. The backend injects a stable investigation thread, generation-fenced PostgreSQL checkpoint/budget adapters, `cache_store`, `payload_store`, and `check_active`. Immutable report and packet payloads are stored once and referenced from progress checkpoints. Recovered workers retain completed outputs, original spending, and deadline; changed workflow/model/policy identities cannot resume an incompatible thread. Existing version-one reports remain readable.

Structured review caches bind the source comparison, relevant evidence, repository scope, model/revision, prompts, schemas, parameters, and policy. Restored outputs and references are validated, and criticism runs again. Stale or corrupt data becomes a miss. Credentials and live clients never enter graph state. Checkpoint/payload/cache storage remains sensitive source-bearing data, even when progress records contain only references. Ambient hosted tracing is explicitly disabled.

For working-tree reports, pass the immutable `working_capture` bundle when repository tools need it. The backend captures selected source before enqueueing and verifies publication against that bundle. The model cannot recapture a changing workspace. `source_mode`, snapshot `kind`/`content_hash`, and evidence `source_kind` distinguish captured bytes from their real Git HEAD anchor.

Optional `HENKA_AI_EMBEDDING_PROFILE` enables bounded candidate discovery within selected change evidence, under the same policy and budgets. Optional indexing is skipped when it would starve the analyst/critic pair. Similarity remains a discovery candidate and never creates a proven dependency edge.

## Verification

Run `uv sync --frozen --all-packages --all-extras`, then `uv run --no-sync pytest ai_services/tests`. Tests exercise actual LangGraph execution, small-context packing, all provider wire formats, schema/tool overhead, late-body changes, policy limits, conservative usage, protected verification, cache validation, and interruption recovery. Backend PostgreSQL tests additionally exercise real durable references and generation fences. Controlled transports establish integration behavior; model finding quality requires reviewed live cases.

See the [approved optimization scope](../docs/REVIEW_OPTIMIZATION_PLAN.md), [application README](../README.md), and [implementation status](../docs/IMPLEMENTATION_STATUS.md).
