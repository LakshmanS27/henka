import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  Activity,
  FileSearch,
  FolderGit2,
  GitCompareArrows,
  Plus,
  Search,
  ShieldCheck,
} from "lucide-react";
import { api } from "../../api/client";
import {
  Badge,
  EmptyState,
  ErrorNotice,
  formatDate,
  isActive,
  Loading,
} from "../../components/ui";
import { CreateInvestigation } from "./CreateInvestigation";

export function Dashboard() {
  const [createOpen, setCreateOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const investigations = useInfiniteQuery({
    queryKey: ["investigations"],
    queryFn: ({ pageParam }) => api.investigations(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) =>
        page.items.some((item) => isActive(item.status)),
      )
        ? 2500
        : false,
  });
  const repositories = useQuery({
    queryKey: ["repositories"],
    queryFn: api.repositories,
  });
  const items = investigations.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = items.filter(
    (item) =>
      (status === "all" || item.status === status) &&
      `${item.repository_name} ${item.base} ${item.target} ${item.id}`
        .toLowerCase()
        .includes(search.toLowerCase()),
  );
  const findings = items.reduce((sum, item) => sum + item.finding_count, 0);

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">YOUR ENGINEERING WORKSPACE</div>
          <h1>Every change has a reach.</h1>
          <p>
            Understand the impact. Follow the evidence. Review with context.
          </p>
        </div>
        <button className="button primary" onClick={() => setCreateOpen(true)}>
          <Plus size={18} />
          New investigation
        </button>
      </div>
      <div className="stats-grid">
        <Stat
          icon={<GitCompareArrows size={20} />}
          label="Investigations loaded"
          value={items.length}
          note="Changes under review"
        />
        <Stat
          icon={<Activity size={20} />}
          label="In progress"
          value={items.filter((item) => isActive(item.status)).length}
          note="Tracing change consequences"
        />
        <Stat
          icon={<FileSearch size={20} />}
          label="Findings identified"
          value={findings}
          note="Across loaded investigations"
        />
        <Stat
          icon={<FolderGit2 size={20} />}
          label="Repositories"
          value={repositories.data?.items.length ?? 0}
          note="Registered in this workspace"
        />
      </div>
      <section className="panel investigations-panel">
        <div className="panel-heading">
          <div>
            <h2>
              Investigations <span className="count">{items.length}</span>
            </h2>
            <p>A traceable record of what changed and what it could affect.</p>
          </div>
          <div className="filter-controls">
            <label className="search-field">
              <Search size={17} />
              <input
                aria-label="Search investigations"
                placeholder="Search investigations…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <select
              aria-label="Filter by status"
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="all">All statuses</option>
              {[
                "queued",
                "running",
                "completed",
                "partial",
                "failed",
                "cancelled",
              ].map((value) => (
                <option key={value}>{value}</option>
              ))}
            </select>
          </div>
        </div>
        <ErrorNotice error={investigations.error ?? repositories.error} />
        {investigations.isPending ? (
          <Loading label="Loading your workspace…" />
        ) : filtered.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Repository / change</th>
                  <th>Status</th>
                  <th>Assessment</th>
                  <th>Findings</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <Link
                        className="investigation-link"
                        to={`/investigations/${item.id}`}
                      >
                        <span className="repo-table-icon">
                          <GitCompareArrows size={19} />
                        </span>
                        <span>
                          <strong>{item.repository_name}</strong>
                          <span className="revision-label">
                            {item.base}{" "}
                            <span className="comparison-separator">/</span>{" "}
                            {item.source_mode === "working-tree"
                              ? "Working changes"
                              : item.target}
                          </span>
                        </span>
                      </Link>
                    </td>
                    <td>
                      <Badge value={item.status} />
                    </td>
                    <td>
                      <Badge value={item.risk_band ?? "unscored"} />
                    </td>
                    <td>
                      <span className="finding-number">
                        {item.finding_count}
                      </span>
                    </td>
                    <td className="muted nowrap">
                      {formatDate(item.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState
            icon={<GitCompareArrows size={32} />}
            title={
              search || status !== "all"
                ? "No matching investigations"
                : "Your next change starts here"
            }
            action={
              !search && status === "all" ? (
                <button
                  className="button secondary"
                  onClick={() => setCreateOpen(true)}
                >
                  <Plus size={16} />
                  Investigate a change
                </button>
              ) : undefined
            }
          >
            {search || status !== "all"
              ? "Try another search or status filter."
              : "Compare two Git revisions to discover affected consumers, related tests, and evidence you can inspect."}
          </EmptyState>
        )}
        {investigations.hasNextPage && (
          <div className="panel-footer">
            <button
              className="button secondary"
              onClick={() => void investigations.fetchNextPage()}
              disabled={investigations.isFetchingNextPage}
            >
              Load more investigations
            </button>
          </div>
        )}
      </section>
      <div className="workspace-note">
        <ShieldCheck size={19} />
        <span>
          Evidence informs the review. Results describe the analyzed scope and
          uncertainty.
        </span>
        <Link to="/repositories">Manage repositories</Link>
      </div>
      <CreateInvestigation
        open={createOpen}
        onClose={() => setCreateOpen(false)}
      />
    </>
  );
}

function Stat({
  icon,
  label,
  value,
  note,
}: {
  icon: React.ReactNode;
  label: string;
  value: number;
  note: string;
}) {
  return (
    <div className="stat-card">
      <div className="stat-label">
        {label}
        <span>{icon}</span>
      </div>
      <div className="stat-value">{value.toLocaleString()}</div>
      <div className="stat-note">{note}</div>
    </div>
  );
}
