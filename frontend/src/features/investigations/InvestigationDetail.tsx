import { lazy, Suspense, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import {
  CheckCircle2,
  ChevronLeft,
  Code2,
  Download,
  FileSearch,
  FlaskConical,
  GitBranch,
  LoaderCircle,
  Network,
  Square,
} from "lucide-react";
import { api } from "../../api/client";
import {
  Badge,
  ErrorNotice,
  formatDate,
  isActive,
  Loading,
  shortSha,
} from "../../components/ui";
import { Findings } from "../findings/Findings";
import { EvidenceExplorer } from "../evidence/EvidenceExplorer";
import { TestAnalysis } from "../test-analysis/TestAnalysis";
import { ReviewCoverage } from "./ReviewCoverage";

const ImpactGraph = lazy(() =>
  import("../impact-graph/ImpactGraph").then((module) => ({
    default: module.ImpactGraph,
  })),
);
const tabs = [
  { id: "findings", name: "Findings", icon: FileSearch },
  { id: "graph", name: "Impact graph", icon: Network },
  { id: "tests", name: "Test analysis", icon: FlaskConical },
  { id: "evidence", name: "Evidence", icon: Code2 },
] as const;

export function InvestigationDetail() {
  const { id = "" } = useParams();
  const client = useQueryClient();
  const [tab, setTab] = useState<string>("findings");
  const [exportError, setExportError] = useState<unknown>(null);
  const query = useQuery({
    queryKey: ["investigation", id],
    queryFn: () => api.investigation(id),
    refetchInterval: (query) =>
      query.state.data && isActive(query.state.data.status) ? 1500 : false,
  });
  const counts = useMemo(() => {
    const report = query.data?.report;
    if (!report) return { consumers: 0, tests: 0 };
    const symbols = new Map(
      report.symbols.map((symbol) => [symbol.id, symbol]),
    );
    const consumers = new Set<string>();
    for (const path of report.impact_paths) {
      const symbol = symbols.get(path.consumer_symbol_id);
      if (symbol && symbol.kind !== "module")
        consumers.add(`${symbol.path}:${symbol.qualified_name}`);
    }
    return {
      consumers: consumers.size,
      tests: new Set(report.tests.map((test) => `${test.path}:${test.name}`))
        .size,
    };
  }, [query.data?.report]);
  const cancel = useMutation({
    mutationFn: () => api.cancel(id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["investigation", id] });
      void client.invalidateQueries({ queryKey: ["investigations"] });
    },
  });
  if (query.isPending) return <Loading />;
  if (query.error || !query.data)
    return (
      <ErrorNotice
        error={query.error ?? new Error("Investigation not found.")}
      />
    );
  const investigation = query.data;
  const report = investigation.report;
  async function exportFile(format: "json" | "markdown") {
    try {
      await api.exportReport(id, format);
      setExportError(null);
    } catch (error) {
      setExportError(error);
    }
  }
  return (
    <>
      <Link className="back-link" to="/">
        <ChevronLeft size={16} />
        All investigations
      </Link>
      <div className="page-heading detail-heading">
        <div>
          <div className="eyebrow">CHANGE INVESTIGATION</div>
          <h1>{investigation.repository_name}</h1>
          <div className="detail-revisions">
            <GitBranch size={16} />
            <code>{investigation.base}</code>
            <span>/</span>
            <code>
              {report?.source_mode === "working-tree" ||
              investigation.source_mode === "working-tree"
                ? "Working changes"
                : investigation.target}
            </code>
            <Badge value={investigation.status} />
          </div>
        </div>
        <div className="button-group">
          {isActive(investigation.status) && (
            <button
              className="button secondary"
              disabled={
                cancel.isPending || investigation.status === "cancelling"
              }
              onClick={() => cancel.mutate()}
            >
              <Square size={15} />
              Cancel
            </button>
          )}
          {report && (
            <>
              <button
                className="button secondary"
                onClick={() => void exportFile("json")}
              >
                <Download size={16} />
                JSON
              </button>
              <button
                className="button secondary"
                onClick={() => void exportFile("markdown")}
              >
                <Download size={16} />
                Markdown
              </button>
            </>
          )}
        </div>
      </div>
      <ErrorNotice error={cancel.error ?? exportError} />
      {investigation.error && (
        <ErrorNotice error={new Error(investigation.error)} />
      )}
      {isActive(investigation.status) && (
        <section className="panel progress-panel">
          <LoaderCircle size={22} className="spin" />
          <div>
            <strong>
              {investigation.status === "queued"
                ? "Waiting for a worker"
                : investigation.status === "cancelling"
                  ? "Stopping investigation"
                  : `Investigation in progress · ${investigation.stage}`}
            </strong>
            <p>Results will appear here as the investigation completes.</p>
          </div>
        </section>
      )}
      {report && (
        <>
          <section className="panel assessment-panel">
            <div className="assessment-heading">
              <span className="section-icon">
                <FileSearch size={21} />
              </span>
              <div>
                <h2>Change assessment</h2>
                <p>{report.summary}</p>
              </div>
            </div>
            <div className="assessment-metrics">
              <span>
                <strong>{report.changed_symbols.length}</strong> changed symbols
              </span>
              <span>
                <strong>{counts.consumers}</strong> linked consumers
              </span>
              <span>
                <strong>{counts.tests}</strong> related tests
              </span>
              <span>
                <strong>{report.evidence.length}</strong> evidence records
              </span>
            </div>
            <div className="assessment-meta">
              <span>
                {shortSha(report.effective_base_sha)} /{" "}
                {report.source_mode === "working-tree"
                  ? `Working changes ${report.workspace_hash?.slice(0, 8) ?? ""}`
                  : shortSha(report.target_sha)}
              </span>
              <span>{investigation.mode}</span>
              <span>{formatDate(investigation.created_at)}</span>
              <span>{report.scope.analyzed_files} files analyzed</span>
            </div>
          </section>
          <ReviewCoverage report={report} requestedMode={investigation.mode} />
          {(report.limitations.length > 0 || report.scope.truncated) && (
            <details className="scope-notice">
              <summary>
                {report.scope.truncated
                  ? "Analysis reached a configured limit"
                  : "Scope and limitations"}{" "}
                <span>{report.limitations.length} notes</span>
              </summary>
              <ul>
                {report.limitations.map((limitation, index) => (
                  <li key={index}>{limitation}</li>
                ))}
                {report.scope.stop_reasons.map((reason, index) => (
                  <li key={`stop-${index}`}>{reason}</li>
                ))}
              </ul>
            </details>
          )}
          <div className="tabs" role="tablist" aria-label="Investigation views">
            {tabs.map((item, index) => (
              <button
                key={item.id}
                id={`tab-${item.id}`}
                role="tab"
                tabIndex={tab === item.id ? 0 : -1}
                aria-selected={tab === item.id}
                aria-controls="investigation-tabpanel"
                className={tab === item.id ? "active" : ""}
                onClick={() => setTab(item.id)}
                onKeyDown={(event) => {
                  if (
                    !["ArrowRight", "ArrowLeft", "Home", "End"].includes(
                      event.key,
                    )
                  )
                    return;
                  event.preventDefault();
                  const next =
                    event.key === "Home"
                      ? 0
                      : event.key === "End"
                        ? tabs.length - 1
                        : (index +
                            (event.key === "ArrowRight" ? 1 : -1) +
                            tabs.length) %
                          tabs.length;
                  setTab(tabs[next].id);
                  document.getElementById(`tab-${tabs[next].id}`)?.focus();
                }}
              >
                <item.icon size={17} />
                {item.name}
                {item.id === "findings" && (
                  <span className="count">
                    {
                      report.findings.filter(
                        (finding) => finding.status !== "rejected",
                      ).length
                    }
                  </span>
                )}
              </button>
            ))}
          </div>
          <div
            role="tabpanel"
            id="investigation-tabpanel"
            aria-labelledby={`tab-${tab}`}
          >
            {tab === "findings" && <Findings report={report} />}
            {tab === "graph" && (
              <Suspense fallback={<Loading label="Loading impact graph…" />}>
                <ImpactGraph report={report} />
              </Suspense>
            )}
            {tab === "tests" && <TestAnalysis report={report} />}
            {tab === "evidence" && <EvidenceExplorer report={report} />}
          </div>
          {report.recommendations.length > 0 && (
            <section className="panel recommendations">
              <h2>
                <CheckCircle2 size={20} />
                Validation checklist
              </h2>
              <ul>
                {report.recommendations.map((recommendation, index) => (
                  <li key={index}>
                    <input
                      type="checkbox"
                      aria-label={`Validated: ${recommendation}`}
                    />
                    <span>{recommendation}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {report.usage.length > 0 && (
            <details className="scope-notice">
              <summary>
                Model usage <span>{report.usage.length} calls</span>
              </summary>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider / model</th>
                      <th>Role</th>
                      <th>Tokens in / out</th>
                      <th>Cost estimate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.usage.map((usage, index) => (
                      <tr key={index}>
                        <td>
                          {usage.provider} / {usage.model}
                        </td>
                        <td>{usage.role}</td>
                        <td>
                          {usage.input_tokens ?? "unknown"} /{" "}
                          {usage.output_tokens ?? "unknown"}
                        </td>
                        <td>
                          {usage.estimated_cost_usd == null
                            ? "Unavailable"
                            : `$${usage.estimated_cost_usd.toFixed(4)}`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </>
  );
}
