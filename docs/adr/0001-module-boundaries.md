# Module boundaries and execution

The repository uses separate frontend, backend, AI, analysis, and contract packages. Only the backend composition layer selects infrastructure. The deterministic CLI requires no server, database, model key, or LangGraph installation. The production API uses PostgreSQL and Procrastinate; SQLite is limited to injected test adapters.

Both Git revisions are indexed. Every evidence record and impact path belongs to one immutable snapshot. Runtime Python dependency completeness is not promised. Dynamic dispatch and ambiguous bindings remain explicit.

AI calls use HENKA's provider, data-policy, and aggregate budget boundary. LangGraph coordinates explicit state and node execution. The AI package receives checkpointer, budget persistence, and cancellation ports from the backend; it does not import backend persistence code. Provider clients, tools, credentials, and locks stay outside serializable graph state. AI dependencies are pinned in uv.lock and excluded from the deterministic installation.

The dashboard consumes generated OpenAPI contracts and real investigation results. Source text is rendered as escaped text. The local API is token-protected and loopback-bound; it is not a multi-tenant hosting product.
