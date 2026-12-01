import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { EvidenceExcerpt } from "../src/features/evidence/EvidenceExplorer";
import { Findings } from "../src/features/findings/Findings";
import { TestAnalysis } from "../src/features/test-analysis/TestAnalysis";
import { reportFixture } from "./fixtures";

test("repository source is escaped, never rendered as markup", () => {
  const source = '<img src=x onerror="alert(1)">';
  const { container } = render(
    <EvidenceExcerpt
      evidence={{
        id: "e1",
        snapshot_id: "s1",
        commit_sha: "a".repeat(40),
        source_kind: "git",
        blob_sha: "b".repeat(40),
        path: "example.py",
        symbol_id: null,
        start_line: 4,
        end_line: 4,
        kind: "definition",
        snippet: source,
        snippet_hash: "hash",
        description: "Observed source",
        source_tool: "ast",
        reliability: "observed",
        redacted: false,
      }}
    />,
  );
  expect(screen.getByText(source)).toBeInTheDocument();
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("example.py:4–4")).toBeInTheDocument();
});

test("empty findings preserve scope uncertainty", () => {
  render(<Findings report={reportFixture} />);
  expect(screen.getByText("No findings in this view")).toBeInTheDocument();
  expect(
    screen.getByText(/Review limitations and validation recommendations/),
  ).toBeInTheDocument();
  expect(screen.queryByText(/change is safe/i)).not.toBeInTheDocument();
});

test("test discovery is not reported as executed coverage", () => {
  render(
    <TestAnalysis
      report={{
        ...reportFixture,
        tests: [
          {
            id: "t1",
            symbol_id: "s1",
            path: "tests/test_price.py",
            name: "test_premium",
            relation_method: "static_call_path",
            status: "inspected",
            assertions: ["assert total == 80"],
            evidence_ids: [],
            related_symbol_ids: [],
            recommended_scenarios: ["Validate regular customers."],
            execution_artifact_id: null,
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("inspected")).toBeInTheDocument();
  expect(screen.getByText("Validate regular customers.")).toBeInTheDocument();
  expect(
    screen.queryByText("executed", { exact: true }),
  ).not.toBeInTheDocument();
});
