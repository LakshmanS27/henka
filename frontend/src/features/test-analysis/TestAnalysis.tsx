import { useMemo, useState } from "react";
import { FlaskConical } from "lucide-react";
import type { Report } from "../../api/types";
import { Badge, EmptyState } from "../../components/ui";

export function TestAnalysis({ report }: { report: Report }) {
  const [visibleCount, setVisibleCount] = useState(50);
  const snapshots = useMemo(() => {
    const labels = new Map(
      report.snapshots.map((snapshot) => [snapshot.id, snapshot.label]),
    );
    return new Map(
      report.symbols.map((symbol) => [
        symbol.id,
        labels.get(symbol.snapshot_id),
      ]),
    );
  }, [report.snapshots, report.symbols]);
  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <h2>Related validation</h2>
          <p>
            Test relationships and inspected assertions. Execution is shown only
            when recorded.
          </p>
        </div>
        <Badge value={`${report.tests.length} observations`} tone="neutral" />
      </div>
      {report.tests.length ? (
        <div className="test-list">
          {report.tests.slice(0, visibleCount).map((test) => (
            <article className="test-card" key={test.id}>
              <div className="test-card-heading">
                <FlaskConical size={18} />
                <div>
                  <h3>{test.name}</h3>
                  <code>{test.path}</code>
                </div>
                <Badge value={test.status} />
                {snapshots.get(test.symbol_id) && (
                  <Badge
                    value={`${snapshots.get(test.symbol_id)} snapshot`}
                    tone="neutral"
                  />
                )}
              </div>
              <p className="muted">
                Relationship: {test.relation_method.replaceAll("_", " ")}
              </p>
              {test.assertions.length > 0 && (
                <>
                  <h4>Assertions inspected</h4>
                  {test.assertions.map((assertion, index) => (
                    <pre className="assertion" key={index}>
                      <code>{assertion}</code>
                    </pre>
                  ))}
                </>
              )}
              {test.recommended_scenarios.length > 0 && (
                <>
                  <h4>Suggested scenarios</h4>
                  <ul>
                    {test.recommended_scenarios.map((scenario, index) => (
                      <li key={index}>{scenario}</li>
                    ))}
                  </ul>
                </>
              )}
            </article>
          ))}
          {report.tests.length > visibleCount && (
            <div className="panel-footer">
              <button
                className="button secondary"
                onClick={() => setVisibleCount(visibleCount + 50)}
              >
                Load more test observations
              </button>
            </div>
          )}
        </div>
      ) : (
        <EmptyState
          icon={<FlaskConical size={32} />}
          title="No related tests identified"
        >
          No related tests were identified within this investigation's scope.
          This does not establish that the repository has no tests.
        </EmptyState>
      )}
    </section>
  );
}
