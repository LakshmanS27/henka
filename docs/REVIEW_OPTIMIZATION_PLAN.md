# Budgeted change reviews

Approved implementation scope following the zycato-ai comparison on 25 November 2026.

The replay of commits 05c5ee55 to c73a70c1 reproduced 20 changed files, 148 changed definitions, 75 static findings and 34,432 evidence records. The original request serialized to 60,175 UTF-8 bytes. A conservative byte-based reservation of 61,199 exceeded the 60,000 input budget before any inference. This is not a measured model context-window rejection.

## Required behavior

1. Count the prepared provider input using a matching tokenizer/count endpoint when configured. Label conservative fallback estimates honestly. Enforce prompt + output + safety margin against per-model context and all requests/retries against cumulative investigation budgets.
2. Pack the entire request, including tools, schemas and conversation history. Split oversized changes at meaningful boundaries and report omitted scope. Do not retry an unchanged oversized request.
3. Select related change groups by production impact and evidence relevance rather than arbitrary hash order. Supply compact before/after source, dependencies, relevant test assertions and uncertainty. Preserve citations and counterevidence.
4. Review selected groups through a bounded LangGraph analyst/critic workflow. Reserve verification capacity, bound retries/follow-up, and publish only evidence-checked claims. Record reviewed/deferred groups and reasons. No findings is a valid review outcome.
5. Repair deterministic indexing completeness: prioritize changed files on both sides, bound per-file/batch resources, prevent one file starving the repository, and distinguish unparsed scope from absent definitions. Allocate dependency expansion fairly and consolidate noisy test-helper warnings.
6. Reuse parsing facts safely by content/path/parser/source-root version. Cache structured reviews only under complete repository/policy/model/prompt/schema/evidence identities, revalidating references. Store immutable payloads once rather than repeating the full source report in graph checkpoints.
7. Expose quick/standard/deep budgets, preview estimates, source-kind selection, cumulative usage and explicit AI review coverage. Estimates must be distinguishable from actual provider usage.
8. Capture local working changes immutably without altering files, index, HEAD, branches or stash. Include tracked edits/deletions and explicitly selected safe untracked files; reject path escapes, symlinks and inconsistent reads. Worker recovery must use the same captured bytes. Both committed and working-tree inputs feed the same analysis/review pipeline.

## Boundaries

- Keep existing OpenAI, Anthropic and local provider adapters; do not bypass repository egress policy or silently fall back to a cloud model.
- Provider calls, retries, tools and unknown billing retain durable reservations and original deadlines across worker attempts. Preserve cancellation/generation fences.
- Static analysis remains usable without AI, server, database or provider dependencies.
- Use strict JSON/cache serialization. Source, credentials and repository instructions remain untrusted; never execute analyzed code.
- Existing reports remain readable. Version graph identities and refuse incompatible resume rather than replaying old workflows under changed semantics.
- Do not tune or rerun the existing locked holdout during implementation. Add meaningful regression/review cases separately.

## Verification

Cover small context windows, large realistic reports, provider wire formats, complete-payload accounting, tool growth, critic capacity, budget exhaustion, cache invalidation, partial parsing, fair traversal, workspace capture integrity, idempotency, cancellation and restart recovery. Exercise PostgreSQL and the real browser flow when available. Measure supported useful claims and review coverage alongside tokens and latency; cost savings must not be claimed merely from skipping more changes.
