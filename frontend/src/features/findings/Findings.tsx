import { useMemo, useState } from "react";
import { ChevronDown, ChevronUp, FileSearch, ShieldCheck } from "lucide-react";
import type { Finding, Report } from "../../api/types";
import { Badge, EmptyState } from "../../components/ui";
import { EvidenceExcerpt } from "../evidence/EvidenceExplorer";

export function Findings({ report }: { report: Report }) {
  const [filter, setFilter] = useState("all");
  const [visibleCount, setVisibleCount] = useState(50);
  const findings = report.findings.filter((finding) =>
    filter === "all"
      ? finding.status !== "rejected"
      : finding.status === filter,
  );
  const evidence = useMemo(
    () => new Map(report.evidence.map((item) => [item.id, item])),
    [report.evidence],
  );
  return (
    <section>
      <div className="section-toolbar">
        <div>
          <h2>
            Findings <span className="count">{findings.length}</span>
          </h2>
          <p className="muted">
            Consequences, conditions, and the code behind each assessment.
          </p>
        </div>
        <select
          aria-label="Filter findings"
          value={filter}
          onChange={(event) => {
            setFilter(event.target.value);
            setVisibleCount(50);
          }}
        >
          <option value="all">Active findings</option>
          <option value="confirmed">Confirmed</option>
          <option value="supported-risk">Supported risks</option>
          <option value="hypothesis">Hypotheses</option>
          <option value="unresolved">Unresolved</option>
          <option value="rejected">Rejected</option>
        </select>
      </div>
      {findings.length ? (
        <div className="finding-list">
          {findings.slice(0, visibleCount).map((finding) => (
            <FindingCard
              finding={finding}
              report={report}
              evidence={evidence}
              key={finding.id}
            />
          ))}
          {findings.length > visibleCount && (
            <button
              className="button secondary"
              onClick={() => setVisibleCount(visibleCount + 50)}
            >
              Load more findings
            </button>
          )}
        </div>
      ) : (
        <div className="panel">
          <EmptyState
            icon={<FileSearch size={32} />}
            title="No findings in this view"
          >
            No matching findings were identified within the analyzed scope.
            Review limitations and validation recommendations for remaining
            uncertainty.
          </EmptyState>
        </div>
      )}
    </section>
  );
}

function FindingCard({
  finding,
  report,
  evidence,
}: {
  finding: Finding;
  report: Report;
  evidence: Map<string, Report["evidence"][number]>;
}) {
  const [expanded, setExpanded] = useState(false);
  const symbolNames = finding.affected_symbol_ids
    .map(
      (id) => report.symbols.find((symbol) => symbol.id === id)?.qualified_name,
    )
    .filter(Boolean);
  return (
    <article className={`panel finding-card risk-${finding.risk_band}`}>
      <div className="finding-top">
        <div className="finding-badges">
          <Badge
            value={
              finding.risk_band === "unknown" ? "unscored" : finding.risk_band
            }
          />
          <Badge value={finding.status} />
          <span className="finding-category">
            {finding.category.replaceAll("_", " ")}
          </span>
        </div>
        <span className="evidence-strength">
          {finding.confidence} evidence strength
        </span>
      </div>
      <h3>{finding.title}</h3>
      <p className="finding-description">{finding.description}</p>
      {symbolNames.length > 0 && (
        <div className="symbol-tags">
          {symbolNames.slice(0, 8).map((name, index) => (
            <code key={index}>{name}</code>
          ))}
        </div>
      )}
      <div className="finding-action">
        <ShieldCheck size={18} />
        <div>
          <strong>Recommended validation</strong>
          <p>{finding.recommended_action}</p>
        </div>
      </div>
      <button
        className="finding-expand"
        onClick={() => setExpanded(!expanded)}
        aria-expanded={expanded}
      >
        <span>
          {finding.evidence_ids.length} evidence{" "}
          {finding.evidence_ids.length === 1 ? "reference" : "references"} ·{" "}
          {finding.verification_status}
        </span>
        {expanded ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
      </button>
      {expanded && (
        <div className="finding-expanded">
          {finding.conditions.length > 0 && (
            <>
              <h4>Conditions</h4>
              <ul>
                {finding.conditions.map((condition, index) => (
                  <li key={index}>{condition}</li>
                ))}
              </ul>
            </>
          )}
          {finding.risk_score != null && (
            <p className="muted">
              Impact {finding.impact}/5 × likelihood {finding.likelihood}/5 ={" "}
              {finding.risk_score}/25. {finding.scoring_reasons.join(" ")}
            </p>
          )}
          {finding.verification_notes.length > 0 && (
            <>
              <h4>Verification</h4>
              <ul>
                {finding.verification_notes.map((note, index) => (
                  <li key={index}>{note}</li>
                ))}
              </ul>
            </>
          )}
          {finding.evidence_ids.map((id) => {
            const item = evidence.get(id);
            return item ? (
              <EvidenceExcerpt evidence={item} key={id} />
            ) : (
              <p className="notice error" key={id}>
                Evidence reference unavailable: {id}
              </p>
            );
          })}
        </div>
      )}
    </article>
  );
}
