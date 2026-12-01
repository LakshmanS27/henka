import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { FlaskConical, GitBranch, LoaderCircle } from "lucide-react";
import { api } from "../../api/client";
import type { InvestigationInput } from "../../api/types";
import { ErrorNotice, Modal } from "../../components/ui";

export function CreateInvestigation({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const client = useQueryClient();
  const repositories = useQuery({
    queryKey: ["repositories"],
    queryFn: api.repositories,
    enabled: open,
  });
  const providers = useQuery({
    queryKey: ["providers"],
    queryFn: api.providers,
    enabled: open,
  });
  const [mode, setMode] = useState<InvestigationInput["mode"]>("deterministic");
  const [sourceMode, setSourceMode] = useState<"committed" | "working-tree">(
    "working-tree",
  );
  const [reviewPolicy, setReviewPolicy] = useState<
    "quick" | "standard" | "deep"
  >("standard");
  const [repositoryId, setRepositoryId] = useState("");
  const [providerId, setProviderId] = useState("");
  const [base, setBase] = useState("HEAD");
  const [target, setTarget] = useState("HEAD");
  const [comparison, setComparison] = useState<"direct" | "merge-base">(
    "direct",
  );
  const [maxDepth, setMaxDepth] = useState(3);
  const [untracked, setUntracked] = useState<string[]>([]);
  const [previewKey, setPreviewKey] = useState("");
  const selectedRepo = repositories.data?.items.find(
    (repo) => repo.id === repositoryId,
  );
  const availableProviders =
    providers.data?.items.filter(
      (provider) =>
        provider.configured &&
        (selectedRepo?.data_policy !== "local_only" || provider.local),
    ) ?? [];
  const input: InvestigationInput = {
    repository_id: repositoryId,
    base,
    target: sourceMode === "working-tree" ? "HEAD" : target,
    comparison: sourceMode === "working-tree" ? "direct" : comparison,
    mode,
    source_mode: sourceMode,
    untracked_paths: sourceMode === "working-tree" ? untracked : [],
    review_policy: reviewPolicy,
    provider_profile_id: mode === "deterministic" ? null : providerId,
    max_depth: maxDepth,
    max_nodes: 1000,
  };
  const inputKey = JSON.stringify(input);
  const preview = useMutation({
    mutationFn: api.previewInvestigation,
    onSuccess: (_result, variables) => setPreviewKey(JSON.stringify(variables)),
  });
  const freshPreview =
    preview.data && previewKey === inputKey ? preview.data : undefined;
  const create = useMutation({
    mutationFn: api.createInvestigation,
    onSuccess: (investigation) => {
      void client.invalidateQueries({ queryKey: ["investigations"] });
      onClose();
      navigate(`/investigations/${investigation.id}`);
    },
  });
  const ready =
    !!repositoryId &&
    (mode === "deterministic" ||
      availableProviders.some((p) => p.id === providerId));
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || (sourceMode === "working-tree" && !freshPreview)) return;
    create.mutate({
      ...input,
      expected_capture_hash: freshPreview?.capture_hash ?? null,
    });
  }
  function toggleUntracked(path: string) {
    setUntracked((paths) =>
      paths.includes(path)
        ? paths.filter((p) => p !== path)
        : [...paths, path].sort(),
    );
  }
  return (
    <Modal title="New investigation" open={open} onClose={onClose}>
      <p className="modal-intro">
        Review local edits or compare saved commits. Working changes are
        captured when you start; your files, staging state, and branch stay
        unchanged.
      </p>
      <form onSubmit={submit} className="form-stack">
        <label>
          Repository
          <select
            aria-label="Repository"
            required
            name="repository_id"
            value={repositoryId}
            onChange={(event) => {
              setRepositoryId(event.target.value);
              setUntracked([]);
              setProviderId("");
              preview.reset();
            }}
          >
            <option value="">Select a registered repository</option>
            {repositories.data?.items.map((repo) => (
              <option key={repo.id} value={repo.id}>
                {repo.name}
              </option>
            ))}
          </select>
        </label>
        {repositories.data?.items.length === 0 && (
          <p className="field-help">
            Register a repository from the Repositories page first.
          </p>
        )}
        <label>
          Changes to review
          <select
            aria-label="Changes to review"
            value={sourceMode}
            onChange={(event) => {
              const value = event.target.value as typeof sourceMode;
              setSourceMode(value);
              setBase(value === "working-tree" ? "HEAD" : "main");
            }}
          >
            <option value="working-tree">
              Working changes · staged and unstaged edits
            </option>
            <option value="committed">Compare committed revisions</option>
          </select>
        </label>
        <div className="form-row">
          <label>
            <span>
              <GitBranch size={14} /> Base revision
            </span>
            <input
              required
              name="base"
              value={base}
              onChange={(event) => setBase(event.target.value)}
              maxLength={256}
            />
          </label>
          {sourceMode === "committed" && (
            <label>
              <span>
                <GitBranch size={14} /> Target revision
              </span>
              <input
                required
                name="target"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                maxLength={256}
              />
            </label>
          )}
        </div>
        {sourceMode === "working-tree" ? (
          <p className="field-help">
            HEAD compares your last commit with current edits. New untracked
            files are excluded until selected in the preview. Ignored and unsafe
            files remain excluded.
          </p>
        ) : (
          <label>
            Comparison
            <select
              aria-label="Comparison"
              name="comparison"
              value={comparison}
              onChange={(event) =>
                setComparison(event.target.value as typeof comparison)
              }
            >
              <option value="direct">Compare the exact revisions</option>
              <option value="merge-base">
                Compare target with common ancestor
              </option>
            </select>
          </label>
        )}
        <label>
          Investigation mode
          <select
            aria-label="Investigation mode"
            value={mode}
            onChange={(event) =>
              setMode(event.target.value as InvestigationInput["mode"])
            }
          >
            <option value="deterministic">Repository analysis</option>
            <option value="single-agent">
              AI investigation · focused review
            </option>
            <option value="multi-agent">
              AI investigation · specialist review
            </option>
          </select>
        </label>
        {mode !== "deterministic" && (
          <>
            <label>
              Model provider
              <select
                aria-label="Model provider"
                name="provider_profile_id"
                value={providerId}
                onChange={(event) => setProviderId(event.target.value)}
                required
              >
                <option value="">Select a configured model</option>
                {availableProviders.map((provider) => (
                  <option key={provider.id} value={provider.id}>
                    {provider.id} · {provider.model}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Review budget
              <select
                aria-label="Review budget"
                value={reviewPolicy}
                onChange={(event) =>
                  setReviewPolicy(event.target.value as typeof reviewPolicy)
                }
              >
                <option value="quick">Quick · highest priority groups</option>
                <option value="standard">Standard · broader review</option>
                <option value="deep">Deep · more groups and follow-up</option>
              </select>
            </label>
            <p className="field-help">
              {selectedRepo?.data_policy === "local_only"
                ? "This repository permits local models only. "
                : "Selected excerpts may be sent to the configured provider. "}
              All requests, verification, and retries share one budget. Deferred
              changes remain visible in the report.
            </p>
          </>
        )}
        <label>
          Consumer tracing depth
          <input
            type="number"
            name="max_depth"
            min={1}
            max={10}
            value={maxDepth}
            onChange={(event) => setMaxDepth(Number(event.target.value))}
          />
        </label>
        <button
          type="button"
          className="button secondary"
          disabled={!ready || preview.isPending || create.isPending}
          onClick={() => preview.mutate(input)}
        >
          {preview.isPending && <LoaderCircle size={16} className="spin" />}
          Preview changes and budget
        </button>
        {preview.data && (
          <section
            className="review-preview"
            aria-label="Investigation preview"
          >
            <h3>
              {freshPreview ? "Review preview" : "Preview needs refreshing"}
            </h3>
            {!freshPreview && (
              <p className="field-help">
                Your selection changed. Refresh the preview before starting a
                working-changes investigation.
              </p>
            )}
            <p>
              {
                preview.data.changed_files.filter((file) => file.selected)
                  .length
              }{" "}
              selected changed files · {preview.data.excluded_paths.length}{" "}
              exclusions
            </p>
            <div className="preview-file-list">
              {preview.data.changed_files
                .filter((file) => file.selected)
                .slice(0, 80)
                .map((file) => (
                  <p key={file.path}>
                    <code>{file.path}</code>
                    <span className="muted"> {file.status}</span>
                  </p>
                ))}
            </div>
            {sourceMode === "working-tree" &&
              preview.data.untracked_candidates.length > 0 && (
                <fieldset className="untracked-selection">
                  <legend>Include new untracked files</legend>
                  {preview.data.untracked_candidates.map((path) => (
                    <label className="checkbox-label" key={path}>
                      <input
                        type="checkbox"
                        checked={untracked.includes(path)}
                        onChange={() => toggleUntracked(path)}
                      />
                      <span>
                        <code>{path}</code>
                      </span>
                    </label>
                  ))}
                </fieldset>
              )}
            {preview.data.excluded_paths.length > 0 && (
              <details>
                <summary>Excluded paths</summary>
                {preview.data.excluded_paths.map((entry) => (
                  <p key={entry.path}>
                    <code>{entry.path}</code> · {entry.reason}
                  </p>
                ))}
              </details>
            )}
            {mode !== "deterministic" && (
              <div className="preview-budget">
                <p>
                  Estimated input:{" "}
                  <strong>
                    {preview.data.forecast.estimated_input_tokens?.toLocaleString() ??
                      "unavailable"}
                  </strong>{" "}
                  tokens · output:{" "}
                  <strong>
                    {preview.data.forecast.estimated_output_tokens?.toLocaleString() ??
                      "unavailable"}
                  </strong>{" "}
                  tokens
                </p>
                <p>
                  Estimated model calls:{" "}
                  {preview.data.forecast.estimated_model_calls ?? "unavailable"}{" "}
                  · estimated cost:{" "}
                  {preview.data.forecast.estimated_cost_usd == null
                    ? "unpriced"
                    : `$${preview.data.forecast.estimated_cost_usd.toFixed(4)}`}
                </p>
                <p className="field-help">
                  {preview.data.forecast.basis === "cached-analysis"
                    ? "Estimate uses the saved analysis index."
                    : "Estimate uses change metadata; exact evidence selection happens during analysis."}{" "}
                  Actual usage may differ.
                </p>
                {preview.data.forecast.limitations.map((note, index) => (
                  <p className="field-help" key={index}>
                    {note}
                  </p>
                ))}
              </div>
            )}
            {preview.data.scope_warnings.map((note, index) => (
              <p className="field-help" key={index}>
                {note}
              </p>
            ))}
            {freshPreview?.forecast.coverage === "no-changes" && (
              <p>No changes were found for this selection.</p>
            )}
          </section>
        )}
        <ErrorNotice
          error={
            create.error ??
            preview.error ??
            repositories.error ??
            providers.error
          }
        />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            className="button primary"
            disabled={
              create.isPending ||
              preview.isPending ||
              !ready ||
              (sourceMode === "working-tree" && !freshPreview)
            }
          >
            {create.isPending ? (
              <LoaderCircle size={17} className="spin" />
            ) : (
              <FlaskConical size={17} />
            )}
            Start investigation
          </button>
        </div>
      </form>
    </Modal>
  );
}
