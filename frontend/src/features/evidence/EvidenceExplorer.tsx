import { useMemo, useState } from "react";
import { Code2, FileCode2, Search } from "lucide-react";
import type { Evidence, Report } from "../../api/types";
import { Badge, EmptyState, shortSha } from "../../components/ui";

export function EvidenceExcerpt({ evidence }: { evidence: Evidence }) {
  const lines = evidence.snippet.split("\n");
  return (
    <article className="evidence-excerpt">
      <div className="evidence-heading">
        <FileCode2 size={16} />
        <code>
          {evidence.path}:{evidence.start_line}–{evidence.end_line}
        </code>
        <span className="commit-chip">
          {evidence.source_kind === "workspace"
            ? `Working changes · HEAD ${shortSha(evidence.commit_sha)}`
            : shortSha(evidence.commit_sha)}
        </span>
      </div>
      <pre aria-label={`Source evidence from ${evidence.path}`}>
        {lines.map((line, index) => (
          <span className="source-line" key={index}>
            <span className="line-number" aria-hidden="true">
              {evidence.start_line + index}
            </span>
            <code>{line || " "}</code>
          </span>
        ))}
      </pre>
      <div className="evidence-caption">
        <Badge value={evidence.reliability} />
        <span>{evidence.description || evidence.kind}</span>
        {evidence.redacted && <Badge value="redacted" />}
      </div>
    </article>
  );
}

export function EvidenceExplorer({ report }: { report: Report }) {
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const evidence = useMemo(
    () =>
      report.evidence.filter((item) =>
        `${item.path} ${item.description} ${item.kind}`
          .toLowerCase()
          .includes(search.toLowerCase()),
      ),
    [report.evidence, search],
  );
  const item = evidence.find((entry) => entry.id === selected) ?? evidence[0];
  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <h2>Evidence explorer</h2>
          <p>
            Source excerpts pinned to the analyzed commit or captured working
            changes.
          </p>
        </div>
        <label className="search-field">
          <Search size={16} />
          <input
            aria-label="Search evidence"
            placeholder="Search path or evidence…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
      </div>
      {item ? (
        <div className="evidence-layout">
          <div className="evidence-list">
            {evidence.slice(0, 300).map((entry) => (
              <button
                className={`evidence-list-item ${entry.id === item.id ? "selected" : ""}`}
                onClick={() => setSelected(entry.id)}
                key={entry.id}
              >
                <Code2 size={16} />
                <span>
                  <strong>{entry.path}</strong>
                  <small>
                    Lines {entry.start_line}–{entry.end_line} · {entry.kind}
                  </small>
                </span>
              </button>
            ))}
            {evidence.length > 300 && (
              <p className="field-help">
                Showing 300 excerpts. Narrow your search to see more.
              </p>
            )}
          </div>
          <div className="evidence-detail">
            <EvidenceExcerpt evidence={item} />
            <p className="muted">
              Snapshot <code>{item.snapshot_id}</code>
            </p>
            <p className="muted">
              Extracted by <code>{item.source_tool}</code>
            </p>
          </div>
        </div>
      ) : (
        <EmptyState icon={<FileCode2 size={30} />} title="No matching evidence">
          Try another search, or inspect the report scope for skipped content.
        </EmptyState>
      )}
    </section>
  );
}
