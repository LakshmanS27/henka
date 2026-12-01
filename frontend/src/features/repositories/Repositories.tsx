import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderGit2, LockKeyhole, Plus } from "lucide-react";
import { api } from "../../api/client";
import {
  Badge,
  EmptyState,
  ErrorNotice,
  Loading,
  Modal,
} from "../../components/ui";

export function Repositories() {
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();
  const repositories = useQuery({
    queryKey: ["repositories"],
    queryFn: api.repositories,
  });
  const register = useMutation({
    mutationFn: api.registerRepository,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["repositories"] });
      setOpen(false);
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    register.mutate({
      path: String(data.get("path")),
      name: String(data.get("name")) || null,
      data_policy: data.get("cloud") ? "cloud_allowed" : "local_only",
    });
  }
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">REPOSITORY INTELLIGENCE</div>
          <h1>Your code, in context.</h1>
          <p>
            Register repositories and control where their source can be
            analyzed.
          </p>
        </div>
        <button className="button primary" onClick={() => setOpen(true)}>
          <Plus size={18} />
          Register repository
        </button>
      </div>
      <ErrorNotice error={repositories.error} />
      {repositories.isPending ? (
        <Loading label="Loading repositories…" />
      ) : repositories.data?.items.length ? (
        <div className="repo-grid">
          {repositories.data.items.map((repo) => (
            <article key={repo.id} className="panel repository-card">
              <div className="repository-card-top">
                <span className="repository-icon">
                  <FolderGit2 size={25} />
                </span>
                <Badge
                  value={
                    repo.data_policy === "local_only"
                      ? "local only"
                      : "cloud allowed"
                  }
                />
              </div>
              <h2>{repo.name}</h2>
              <code>{repo.path}</code>
              <div className="repository-policy">
                <LockKeyhole size={15} />
                <span>
                  {repo.data_policy === "local_only"
                    ? "Source stays with local providers"
                    : "Configured cloud providers permitted"}
                </span>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <section className="panel">
          <EmptyState
            icon={<FolderGit2 size={34} />}
            title="Bring a repository into view"
            action={
              <button
                className="button secondary"
                onClick={() => setOpen(true)}
              >
                <Plus size={16} />
                Register repository
              </button>
            }
          >
            Choose an existing Git repository inside an allowed server
            directory. HENKA reads commits or captures working changes without
            changing your files, staging state, or branch.
          </EmptyState>
        </section>
      )}
      <Modal
        title="Register repository"
        open={open}
        onClose={() => setOpen(false)}
      >
        <form className="form-stack" onSubmit={submit}>
          <p className="modal-intro">
            The repository must be available to the HENKA server and inside an
            allowed directory.
          </p>
          <label>
            Display name
            <input
              name="name"
              placeholder="e.g. Checkout service"
              maxLength={120}
            />
          </label>
          <label>
            Repository path
            <input
              name="path"
              required
              placeholder="/repositories/checkout-service"
              maxLength={4096}
            />
          </label>
          <label className="checkbox-label">
            <input type="checkbox" name="cloud" />
            <span>
              Allow source excerpts to be sent to configured cloud AI providers
            </span>
          </label>
          <p className="field-help">
            Unchecked repositories can use deterministic analysis and local
            models.
          </p>
          <ErrorNotice error={register.error} />
          <div className="modal-actions">
            <button
              type="button"
              className="button secondary"
              onClick={() => setOpen(false)}
            >
              Cancel
            </button>
            <button className="button primary" disabled={register.isPending}>
              Register repository
            </button>
          </div>
        </form>
      </Modal>
    </>
  );
}
