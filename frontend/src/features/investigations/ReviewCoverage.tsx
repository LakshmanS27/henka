import type { Report } from "../../api/types";

function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}
function numberLabel(value: unknown): string {
  const number = count(value);
  return number === null ? "unavailable" : number.toLocaleString();
}
export function ReviewCoverage({
  report,
  requestedMode,
}: {
  report: Report;
  requestedMode: string;
}) {
  const ai = record(report.metadata.ai);
  const coverage = record(ai.coverage);
  const budget = record(ai.budget);
  const cache = record(ai.review_cache);
  const staticCount = report.findings.filter(
    (finding) => finding.source === "deterministic",
  ).length;
  const aiCount = report.findings.filter(
    (finding) => finding.source === "ai",
  ).length;
  const calls = count(budget.model_calls);
  const groups = Array.isArray(coverage.items)
    ? coverage.items.map(record)
    : [];
  const accounting = Array.isArray(ai.request_accounting)
    ? ai.request_accounting.map(record)
    : [];
  const estimated = accounting.some((entry) => entry.conservative === true);
  const requested = requestedMode !== "deterministic";
  const symbols = new Map(report.symbols.map((symbol) => [symbol.id, symbol]));
  const changes = new Map(
    report.changed_symbols.map((change) => [change.id, change]),
  );
  function groupNames(value: unknown): string {
    if (!Array.isArray(value)) return "";
    return [
      ...new Set(
        value
          .filter((id): id is string => typeof id === "string")
          .flatMap((id) => {
            const change = changes.get(id);
            const symbol = symbols.get(
              change?.target_symbol_id ?? change?.base_symbol_id ?? "",
            );
            return symbol ? [symbol.qualified_name] : [];
          }),
      ),
    ].join(", ");
  }
  return (
    <section className="panel review-coverage" aria-label="Review coverage">
      <h2>Review coverage</h2>
      <div className="review-coverage-metrics">
        <span>
          <strong>{staticCount}</strong> static findings
        </span>
        <span>
          <strong>{aiCount}</strong> AI findings
        </span>
        {requested && (
          <span>
            <strong>{calls ?? 0}</strong> model calls
          </span>
        )}
      </div>
      {requested ? (
        <>
          {calls === 0 || Object.keys(ai).length === 0 ? (
            <p className="notice">
              AI review did not run. The findings above come from static
              analysis; review the scope notes for the blocking reason.
            </p>
          ) : (
            <p>
              {ai.complete === true
                ? "AI review completed within its recorded scope."
                : "AI review is partial. Some change groups were deferred or could not finish."}{" "}
              A completed review may correctly produce no additional findings.
            </p>
          )}
          {count(coverage.groups_total) !== null && (
            <div className="review-coverage-metrics">
              <span>
                {numberLabel(coverage.groups_reviewed)} of{" "}
                {numberLabel(coverage.groups_total)} groups reviewed
              </span>
              <span>
                {numberLabel(coverage.groups_deferred)} deferred groups
              </span>
              <span>
                {typeof coverage.review_policy === "string"
                  ? coverage.review_policy
                  : typeof ai.review_policy === "string"
                    ? ai.review_policy
                    : "Configured"}{" "}
                budget
              </span>
            </div>
          )}
          {Object.keys(budget).length > 0 && (
            <p className="muted">
              Accounted input: {numberLabel(budget.input_tokens_accounted)} ·
              output: {numberLabel(budget.output_tokens_accounted)} · estimated
              cost:{" "}
              {typeof budget.estimated_cost_usd === "number"
                ? `$${budget.estimated_cost_usd.toFixed(4)}`
                : "unpriced"}
              {budget.unknown_usage === true
                ? " · includes uncertain usage reservations"
                : ""}
              {estimated ? " · conservative token estimates used" : ""}
            </p>
          )}
          {count(coverage.changed_symbols_reviewed) !== null && (
            <p className="muted">
              {numberLabel(coverage.changed_symbols_reviewed)} of{" "}
              {numberLabel(coverage.changed_symbols_total)} changed definitions
              fully reviewed
              {count(coverage.changed_symbols_partially_reviewed)
                ? ` · ${numberLabel(coverage.changed_symbols_partially_reviewed)} partially reviewed`
                : ""}
              {count(coverage.unindexed_changes)
                ? ` · ${numberLabel(coverage.unindexed_changes)} incomplete source changes`
                : ""}
              .
            </p>
          )}
          {count(cache.hits) !== null && (
            <p className="muted">
              Reusable reviews: {numberLabel(cache.hits)} cache hits ·{" "}
              {numberLabel(cache.misses)} cache misses. Cached evidence is
              revalidated for this investigation.
            </p>
          )}
          {groups.length > 0 && (
            <details>
              <summary>Change-group review details</summary>
              <div>
                {groups.map((group, index) => (
                  <article
                    key={typeof group.id === "string" ? group.id : index}
                  >
                    <strong>
                      {typeof group.title === "string"
                        ? group.title
                        : `Change group ${index + 1}`}
                    </strong>
                    {groupNames(group.change_ids) && (
                      <p>
                        <code>{groupNames(group.change_ids)}</code>
                      </p>
                    )}
                    <p className="muted">
                      {typeof group.status === "string"
                        ? group.status
                        : "unknown"}
                      {typeof group.reason === "string" && group.reason
                        ? ` · ${group.reason}`
                        : ""}
                    </p>
                    {Array.isArray(group.paths) && (
                      <p className="field-help">
                        {group.paths
                          .filter(
                            (path): path is string => typeof path === "string",
                          )
                          .join(", ")}
                      </p>
                    )}
                  </article>
                ))}
              </div>
            </details>
          )}
        </>
      ) : (
        <p className="muted">
          Static repository analysis. No model was requested and no tests were
          executed by this investigation.
        </p>
      )}
    </section>
  );
}
