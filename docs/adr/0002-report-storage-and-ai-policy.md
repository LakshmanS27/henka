# Report storage and AI execution policy

The first local release stores one canonical, versioned report document in PostgreSQL JSONB and a checksummed artifact bundle. Symbol, relationship, path, evidence, and finding identities remain explicit inside that document. Publication verifies their integrity before the investigation becomes complete. This avoids maintaining a second graph store or competing normalized copies during initial evaluation. Separate SQL indexes/tables can be introduced when measured queries or cross-investigation analytics require them.

The deterministic engine remains independent of database and agent frameworks. Its in-run blob/path syntax reuse is followed by snapshot-specific binding resolution. The reference implementation rebuilds the graph; persistent incremental invalidation is deliberately deferred until its output can be compared against that reference.

AI role runners own a common provider interface, global budgets, evidence tools, structured output validation, and publication rules. All AI execution uses a LangGraph StateGraph while retaining those same runners. This prevents a framework-owned model call, retry, or tool from bypassing the investigation's policy. The deterministic package remains independent of AI dependencies.

Graph checkpoints are operational state, distinct from the canonical report. A backend checkpointer persists serializable graph state and pending node writes in PostgreSQL under generation fences. A separate durable budget ledger records reservations before model requests, then settles known usage. It survives retries without resetting spent usage, uncertain reservations, or the original deadline. Source evidence remains bound to immutable snapshots and is verified again before publication. See [the workflow and upgrade decision](0003-langgraph-workflows.md) for replay and interruption limits.

Semantic retrieval is optional, uses the same egress/budget boundary, and returns candidate evidence rather than dependency edges. Its first index is bounded and in memory. Persistent pgvector storage is unnecessary for the current report sizes and awaits benchmark evidence.
