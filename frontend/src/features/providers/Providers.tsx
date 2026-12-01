import { useQuery } from "@tanstack/react-query";
import { Cpu, LockKeyhole, Server, Sparkles } from "lucide-react";
import { api } from "../../api/client";
import { Badge, EmptyState, ErrorNotice, Loading } from "../../components/ui";

export function Providers() {
  const providers = useQuery({
    queryKey: ["providers"],
    queryFn: api.providers,
  });
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">AI INVESTIGATION</div>
          <h1>The right model for the work.</h1>
          <p>
            Use OpenAI, Anthropic, or your own local model with the same
            evidence workflow.
          </p>
        </div>
      </div>
      <ErrorNotice error={providers.error} />
      {providers.isPending ? (
        <Loading label="Loading model providers…" />
      ) : providers.data?.items.length ? (
        <div className="repo-grid">
          {providers.data.items.map((provider) => (
            <article key={provider.id} className="panel repository-card">
              <div className="repository-card-top">
                <span className="repository-icon">
                  {provider.local ? (
                    <Server size={24} />
                  ) : (
                    <Sparkles size={24} />
                  )}
                </span>
                <Badge
                  value={provider.configured ? "configured" : "unavailable"}
                />
              </div>
              <div className="eyebrow">{provider.provider}</div>
              <h2>{provider.id}</h2>
              <code>{provider.model}</code>
              <p className="field-help">
                Configured context:{" "}
                {provider.context_window_tokens?.toLocaleString() ??
                  "unavailable"}{" "}
                tokens · maximum output:{" "}
                {provider.max_output_tokens?.toLocaleString() ?? "unavailable"}{" "}
                tokens
              </p>
              <p className="field-help">
                {provider.supports_tools
                  ? "Interactive evidence retrieval supported"
                  : "Review uses packed evidence"}{" "}
                · {provider.structured_output ?? "configured"} output
              </p>
              <div className="repository-policy">
                <LockKeyhole size={15} />
                <span>
                  {provider.local
                    ? "Local inference endpoint"
                    : "Subject to repository data policy"}
                </span>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <section className="panel">
          <EmptyState
            icon={<Cpu size={34} />}
            title="Configure a model when you need one"
          >
            Provider profiles are configured by your HENKA administrator.
            Repository analysis is available without an AI provider.
          </EmptyState>
        </section>
      )}
      <div className="workspace-note">
        <LockKeyhole size={19} />
        <span>
          Credentials stay on the server. Local-only repositories cannot
          silently fall back to a cloud model.
        </span>
      </div>
    </>
  );
}
