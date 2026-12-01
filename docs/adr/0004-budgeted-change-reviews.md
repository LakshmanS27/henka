# Budgeted change reviews and immutable working source

Status: accepted and implemented, 25 November 2026. Supersedes the broad specialist fan-out and inline source checkpoint design in ADR 0003; its LangGraph choice, durable budgets, and generation fences remain in force.

## Decision

Use deterministic analysis as the source of evidence and candidate review groups. Prioritize production changes and observed consumers, preserve complete changed hunks, and split independent changes where possible. Send compact before/after source and relevant callers/assertions. Defer irreducible or incomplete scope explicitly. Do not send the complete report or repository to every role.

Both AI modes use a versioned LangGraph group loop: select and pack, analyst, synthesis, independent critic, optional targeted follow-up with fresh criticism, then the next group. Multi-agent mode can select a test or dependency specialist for follow-up. A group is reviewed only after the required independent verification finishes. Partial definitions and deferred groups remain visible separately from fully reviewed definitions. Empty findings are a valid outcome.

Quick, Standard, and Deep bound groups, per-request input/output, cumulative tokens, inference calls, tools, time, and configured monetary cost. Protect the critic before dispatching an analyst. Count the full prepared adapter payload, including schemas, tools, and history. Exact configured counting and conservative UTF-8/tokenizer estimates are labeled separately from provider-reported usage. No tokenizer downloads occur in the review path. Truncation and context failures cannot become completed coverage or identical blind retries.

Cache snapshot-neutral parser facts by content, path, source roots, Python/parser version. Recompute dependency resolution against selected snapshots. Prioritize changed files before base and target parsing budgets; bound individual extraction so one file cannot starve the repository. Unsupported or incomplete parsing cannot become false symbol additions/deletions.

Cache structured analyst results under repository, source/evidence, model/revision, prompt/schema, policy, and configuration identities. Validate and rebind evidence on reuse, enforce TTL, and always run fresh independent criticism. Persist immutable report/packet JSON once and checkpoint its references. Cache, payload, budget, checkpoint, and publication writes retain active-attempt/generation fences. Unknown external usage remains conservatively charged after interruption.

Working-source investigations capture selected tracked and untracked bytes before enqueueing. Preserve the developer's files, Git index, HEAD, objects, branches, and stash. Reject path escapes, symlinks, unsafe paths, sparse checkout, and inconsistent reads. The captured base and target remain available even if the live worktree moves or disappears. Workspace snapshots use content hashes with a real Git HEAD anchor; source evidence never presents captured bytes as a committed revision. A preview hash prevents silently admitting changes made after preview.

## Consequences

Small-context models can review bounded useful scope without requiring the complete repository in context. This does not guarantee full review coverage, defect detection, or a dollar saving. Policy forecasts are ceilings; reports show actual requests, count methods, reviewed/deferred scope, cache reuse, and unknown usage.

The application remains a trusted local workspace. Source-bearing captures, caches, payloads, and reports require private storage outside analyzed repositories. Model aliases can change without notice; set a revision when available and use TTL or disable caching. Existing reports stay readable; incompatible workflow identities cannot resume under new semantics.

Verification covers actual PostgreSQL recovery/fencing, conservative unknown usage, realistic small-context packets, critic capacity, source capture integrity, browser journeys, and a bounded run against the configured local provider. See [implementation status](../IMPLEMENTATION_STATUS.md) for results and remaining limits.
