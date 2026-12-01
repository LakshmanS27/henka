import { useMemo, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Network } from "lucide-react";
import type { Report, Symbol } from "../../api/types";
import { Badge, EmptyState } from "../../components/ui";
import { EvidenceExcerpt } from "../evidence/EvidenceExplorer";

export function ImpactGraph({ report }: { report: Report }) {
  const [snapshot, setSnapshot] = useState(
    report.snapshots.find((item) => item.label === "target")?.id ??
      report.snapshots[0]?.id ??
      "",
  );
  const [maxNodes, setMaxNodes] = useState(40);
  const [selected, setSelected] = useState<Symbol | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<
    Report["relationships"][number] | null
  >(null);
  const symbolIndex = useMemo(
    () => new Map(report.symbols.map((symbol) => [symbol.id, symbol])),
    [report.symbols],
  );
  const evidenceIndex = useMemo(
    () => new Map(report.evidence.map((evidence) => [evidence.id, evidence])),
    [report.evidence],
  );
  const relationshipIndex = useMemo(
    () => new Map(report.relationships.map((edge) => [edge.id, edge])),
    [report.relationships],
  );
  const changed = useMemo(
    () =>
      new Set(
        report.changed_symbols
          .flatMap((item) => [item.base_symbol_id, item.target_symbol_id])
          .filter(Boolean),
      ),
    [report.changed_symbols],
  );
  const graph = useMemo(() => {
    const paths = report.impact_paths.filter(
      (path) => path.snapshot_id === snapshot,
    );
    const depths = new Map<string, number>();
    paths.forEach((path) =>
      path.symbol_ids.forEach((id, depth) =>
        depths.set(id, Math.min(depths.get(id) ?? Infinity, depth)),
      ),
    );
    report.symbols
      .filter(
        (symbol) => symbol.snapshot_id === snapshot && changed.has(symbol.id),
      )
      .forEach((symbol) => depths.set(symbol.id, 0));
    const symbols = report.symbols
      .filter(
        (symbol) => symbol.snapshot_id === snapshot && depths.has(symbol.id),
      )
      .sort(
        (a, b) =>
          depths.get(a.id)! - depths.get(b.id)! ||
          a.qualified_name.localeCompare(b.qualified_name),
      )
      .slice(0, maxNodes);
    const ids = new Set(symbols.map((symbol) => symbol.id));
    const pathEdges = new Set(paths.flatMap((path) => path.relationship_ids));
    const rows = new Map<number, number>();
    const nodes: Node[] = symbols.map((symbol) => {
      const depth = depths.get(symbol.id) ?? 0;
      const row = rows.get(depth) ?? 0;
      rows.set(depth, row + 1);
      return {
        id: symbol.id,
        type: "default",
        position: { x: depth * 300, y: row * 115 },
        data: {
          label: (
            <div className="graph-node-label">
              <span className="graph-node-kind">
                {changed.has(symbol.id)
                  ? "CHANGED SYMBOL"
                  : symbol.is_test
                    ? "RELATED TEST"
                    : "CONSUMER"}
              </span>
              <strong>{symbol.qualified_name}</strong>
              <small>
                {symbol.path}:{symbol.start_line}
              </small>
            </div>
          ),
        },
        style: {
          width: 250,
          borderRadius: 9,
          border: `1px solid ${changed.has(symbol.id) ? "#e76040" : symbol.is_test ? "#739b88" : "#d8dde3"}`,
          background: changed.has(symbol.id) ? "#fff3ee" : "#fff",
          boxShadow: "0 3px 14px #1d263008",
        },
      };
    });
    const edges: Edge[] = report.relationships
      .filter(
        (edge) =>
          pathEdges.has(edge.id) &&
          edge.snapshot_id === snapshot &&
          edge.target_id &&
          ids.has(edge.source_id) &&
          ids.has(edge.target_id),
      )
      .map((edge) => ({
        id: edge.id,
        source: edge.target_id!,
        target: edge.source_id,
        label:
          edge.resolution !== "resolved_static"
            ? edge.resolution
            : edge.relation === "calls"
              ? "consumer"
              : edge.relation,
        animated: false,
        style: {
          stroke: edge.resolution === "resolved_static" ? "#8994a3" : "#c6973f",
          strokeDasharray:
            edge.resolution === "resolved_static" ? undefined : "5 4",
        },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#8994a3" },
      }));
    return { nodes, edges, total: depths.size };
  }, [report, snapshot, changed, maxNodes]);

  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <h2>Impact paths</h2>
          <p>
            Expansion follows callers from changed symbols. Static relationships
            retain their assumptions.
          </p>
        </div>
        <select
          aria-label="Graph snapshot"
          value={snapshot}
          onChange={(event) => {
            setSnapshot(event.target.value);
            setSelected(null);
            setSelectedEdge(null);
          }}
        >
          {report.snapshots.map((item) => (
            <option key={item.id} value={item.id}>
              {item.kind === "workspace" ? "Working changes" : item.label} ·{" "}
              {(item.content_hash ?? item.commit_sha).slice(0, 8)}
            </option>
          ))}
        </select>
      </div>
      {graph.nodes.length ? (
        <>
          <div className="graph-canvas">
            <ReactFlow
              key={`${snapshot}-${maxNodes}`}
              nodes={graph.nodes}
              edges={graph.edges}
              fitView
              minZoom={0.15}
              maxZoom={1.8}
              nodesDraggable={false}
              nodesConnectable={false}
              onNodeClick={(_, node) => {
                setSelected(symbolIndex.get(node.id) ?? null);
                setSelectedEdge(null);
              }}
              onEdgeClick={(_, edge) => {
                setSelectedEdge(relationshipIndex.get(edge.id) ?? null);
                setSelected(null);
              }}
            >
              <Background color="#d9dfe5" gap={24} />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
          <div className="graph-footer">
            <span>
              <Badge value="changed" tone="moderate" />{" "}
              <Badge value="consumer" tone="neutral" />{" "}
              <Badge value="test" tone="configured" />
            </span>
            <span className="muted">
              {graph.nodes.length} of {graph.total} scoped nodes
            </span>
            {graph.total > maxNodes && (
              <button
                className="button secondary small"
                onClick={() => setMaxNodes(Math.min(maxNodes + 40, 200))}
                disabled={maxNodes >= 200}
              >
                Expand graph
              </button>
            )}
          </div>
          {selected && (
            <div className="graph-selection">
              <strong>{selected.qualified_name}</strong>
              <code>
                {selected.path}:{selected.start_line}–{selected.end_line}
              </code>
              <pre>{selected.signature}</pre>
              <p className="muted">
                {selected.is_test ? "Related test" : selected.kind} · snapshot{" "}
                {selected.snapshot_id}
              </p>
            </div>
          )}
          {selectedEdge && (
            <div className="graph-selection">
              <h3>Relationship evidence</h3>
              <p className="muted">
                {selectedEdge.relation} · {selectedEdge.resolution} ·{" "}
                {selectedEdge.resolution_method}
              </p>
              {selectedEdge.assumptions.map((assumption, index) => (
                <p className="muted" key={index}>
                  {assumption}
                </p>
              ))}
              {selectedEdge.evidence_ids.map((id) => {
                const evidence = evidenceIndex.get(id);
                return evidence ? (
                  <EvidenceExcerpt evidence={evidence} key={id} />
                ) : null;
              })}
            </div>
          )}
        </>
      ) : (
        <EmptyState
          icon={<Network size={32} />}
          title="No impact paths in this snapshot"
        >
          Select the other snapshot to inspect removed symbols, or review the
          investigation scope.
        </EmptyState>
      )}
    </section>
  );
}
