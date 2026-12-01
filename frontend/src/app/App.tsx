import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Route, Routes } from "react-router-dom";
import {
  Activity,
  BookOpen,
  Cpu,
  FolderGit2,
  GitCompareArrows,
  KeyRound,
  LogOut,
  Network,
  ShieldCheck,
} from "lucide-react";
import { api, getToken, setToken } from "../api/client";
import { ErrorNotice } from "../components/ui";
import { Dashboard } from "../features/investigations/Dashboard";
import { InvestigationDetail } from "../features/investigations/InvestigationDetail";
import { Repositories } from "../features/repositories/Repositories";
import { Providers } from "../features/providers/Providers";

export function App() {
  const [connected, setConnected] = useState(Boolean(getToken()));
  const client = useQueryClient();
  function disconnect() {
    setToken("");
    client.clear();
    setConnected(false);
  }
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link to="/" className="brand" aria-label="HENKA home">
          <span className="brand-mark">H</span>
          <span>
            HENKA<span className="brand-caption">CHANGE INTELLIGENCE</span>
          </span>
        </Link>
        <div className="sidebar-section-label">WORKSPACE</div>
        <nav aria-label="Main navigation">
          <NavLink to="/" end>
            <GitCompareArrows size={19} />
            Investigations
          </NavLink>
          <NavLink to="/repositories">
            <FolderGit2 size={19} />
            Repositories
          </NavLink>
          <NavLink to="/providers">
            <Cpu size={19} />
            Model providers
          </NavLink>
        </nav>
        <div className="sidebar-insight">
          <Network size={22} />
          <strong>Look beyond the diff.</strong>
          <p>Connect a change to its consumers, tests, and consequences.</p>
          <span>GROUND EVERY FINDING</span>
        </div>
        <div className="sidebar-bottom">
          <div className="local-workspace">
            <span className="workspace-avatar">L</span>
            <div>
              <strong>Local workspace</strong>
              <small>Repository investigation</small>
            </div>
          </div>
          {connected && (
            <button className="disconnect" onClick={disconnect}>
              <LogOut size={16} />
              Disconnect
            </button>
          )}
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <span>
            <span className="breadcrumb-brand">Workspace</span>
            <span className="breadcrumb-slash">/</span>Change intelligence
          </span>
          <span className="connection-state">
            <span
              className={
                connected ? "connection-dot connected" : "connection-dot"
              }
            />
            {connected ? "Session connected" : "Local session"}
          </span>
        </header>
        <main>
          {connected ? (
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route
                path="/investigations/:id"
                element={<InvestigationDetail />}
              />
              <Route path="/repositories" element={<Repositories />} />
              <Route path="/providers" element={<Providers />} />
              <Route
                path="*"
                element={
                  <div className="panel empty-state">
                    <h1>Page not found</h1>
                    <Link to="/">Return to investigations</Link>
                  </div>
                }
              />
            </Routes>
          ) : (
            <Connect onConnected={() => setConnected(true)} />
          )}
        </main>
        <footer className="app-footer">
          <span>
            HENKA <span className="footer-divider">/</span> Engineering change
            impact intelligence
          </span>
          <span>Evidence. Context. Consequences.</span>
        </footer>
      </div>
    </div>
  );
}

function Connect({ onConnected }: { onConnected: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setPending(true);
    setError(null);
    setToken(String(data.get("token")).trim());
    try {
      await api.repositories();
      onConnected();
    } catch (cause) {
      setToken("");
      setError(cause);
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="connect-page">
      <div className="eyebrow">ENGINEERING CHANGE IMPACT INTELLIGENCE</div>
      <h1>
        Understand what
        <br />
        your change sets in motion<span>.</span>
      </h1>
      <p className="connect-lede">
        Trace downstream consumers. Inspect relevant tests.
        <br />
        Make your next review with evidence you can follow.
      </p>
      <div className="connect-layout">
        <section className="panel connect-card">
          <span className="connect-card-icon">
            <KeyRound size={23} />
          </span>
          <h2>Connect to your workspace</h2>
          <p>Enter your HENKA access token to investigate a repository.</p>
          <form onSubmit={submit} className="form-stack">
            <label>
              Access token
              <input
                name="token"
                type="password"
                required
                autoComplete="off"
                placeholder="Your local access token"
              />
            </label>
            <ErrorNotice error={error} />
            <button className="button primary" disabled={pending}>
              {pending ? "Connecting…" : "Connect workspace"}
            </button>
          </form>
          <p className="token-note">
            <ShieldCheck size={15} />
            Stored for this browser session only.
          </p>
        </section>
        <div className="connect-principles">
          <Principle
            icon={<GitCompareArrows size={21} />}
            title="Start with the change"
          >
            Compare immutable Git revisions and identify the symbols that
            changed.
          </Principle>
          <Principle
            icon={<Network size={21} />}
            title="Follow the consequences"
          >
            Trace direct and indirect consumers through supported repository
            relationships.
          </Principle>
          <Principle
            icon={<BookOpen size={21} />}
            title="Keep the evidence close"
          >
            Inspect cited source, see uncertainty, and choose what to validate
            next.
          </Principle>
          <div className="connect-footnote">
            <Activity size={16} />
            Deterministic analysis · Optional AI investigation
          </div>
        </div>
      </div>
    </div>
  );
}

function Principle({
  icon,
  title,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className="principle">
      <span>{icon}</span>
      <div>
        <h3>{title}</h3>
        <p>{children}</p>
      </div>
    </div>
  );
}
