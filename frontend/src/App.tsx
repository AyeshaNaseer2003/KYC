import { type FormEvent, useEffect, useState } from "react";
import { Link, NavLink, Navigate, Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom";

import { api } from "./api/client";
import type { HealthResponse } from "./api/types";
import { RequireAuth, useAuth } from "./auth/AuthContext";
import { GridIcon, InboxIcon, ListIcon, LogOutIcon, PlusIcon, SearchIcon } from "./components/icons";
import { Logo } from "./components/ui";
import { initials } from "./lib/format";
import DashboardPage from "./pages/admin/DashboardPage";
import LoginPage from "./pages/admin/LoginPage";
import NewVerificationPage from "./pages/admin/NewVerificationPage";
import VerificationDetailPage from "./pages/admin/VerificationDetailPage";
import VerificationsPage from "./pages/admin/VerificationsPage";

/** The console: sidebar navigation, top bar (search + system status) and content. */
function AdminShell() {
  const { username, logout } = useAuth();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const inList = pathname.startsWith("/admin/verifications");
  const reviewQueue = inList && new URLSearchParams(search).get("status") === "manual_review";
  const link = (active: boolean) => `nav-link${active ? " active" : ""}`;
  const [query, setQuery] = useState("");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [pending, setPending] = useState<number | null>(null);

  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  // The queue count refreshes on every navigation, so it drops as reviewers work through it.
  useEffect(() => {
    api
      .getStats(7)
      .then((s) => setPending(s.pending_review))
      .catch(() => setPending(null));
  }, [pathname, search]);

  const onSearch = (event: FormEvent) => {
    event.preventDefault();
    const q = query.trim();
    navigate(q ? `/admin/verifications?q=${encodeURIComponent(q)}` : "/admin/verifications");
  };

  const allUp = health?.status === "ok" && Object.values(health.components).every((c) => c.available);
  const statusText = !health ? "Checking status…" : allUp ? "All systems operational" : "Running with fallbacks";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <Logo to="/admin" />
        </div>
        <div className="sidebar-action">
          <Link to="/admin/new" className="btn btn-primary btn-block">
            <PlusIcon size={16} /> New verification
          </Link>
        </div>
        <nav className="nav-group" aria-label="Console">
          <span className="nav-label">Overview</span>
          <NavLink to="/admin" end className={({ isActive }) => link(isActive)}>
            <GridIcon size={18} /> Dashboard
          </NavLink>
          <Link to="/admin/verifications?status=manual_review" className={link(reviewQueue)}>
            <InboxIcon size={18} /> Review queue
            {!!pending && (
              <span className="nav-count" aria-label={`${pending} awaiting review`}>
                {pending}
              </span>
            )}
          </Link>
          <Link to="/admin/verifications" className={link(inList && !reviewQueue)}>
            <ListIcon size={18} /> All verifications
          </Link>
        </nav>
        <div className="sidebar-foot">
          <span className="avatar" aria-hidden="true">
            {initials(username)}
          </span>
          <div className="sidebar-user">
            <strong>{username}</strong>
            <span>Reviewer</span>
          </div>
          <button type="button" className="icon-btn" onClick={logout} aria-label="Sign out" title="Sign out">
            <LogOutIcon size={18} />
          </button>
        </div>
      </aside>
      <div className="app-main">
        <header className="app-topbar">
          <form className="topbar-search input-icon" role="search" onSubmit={onSearch}>
            <SearchIcon size={16} />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name, ID number or reference"
              aria-label="Search verifications"
            />
          </form>
          <div className="topbar-right">
            <span className="system-status" title={health ? `Database: ${health.database}` : undefined}>
              <span className={`status-dot${health ? (allUp ? " ok" : " degraded") : ""}`} aria-hidden="true" />
              {statusText}
            </span>
            {health && (
              <>
                <span className="topbar-divider" aria-hidden="true" />
                <span>
                  v{health.version} · {health.environment}
                </span>
              </>
            )}
          </div>
        </header>
        <main className="app-content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/admin" replace />} />
      <Route path="/admin/login" element={<LoginPage />} />
      <Route
        path="/admin"
        element={
          <RequireAuth>
            <AdminShell />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="new" element={<NewVerificationPage />} />
        <Route path="verifications/:id/face-match" element={<NewVerificationPage />} />
        <Route path="verifications" element={<VerificationsPage />} />
        <Route path="verifications/:id" element={<VerificationDetailPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/admin" replace />} />
    </Routes>
  );
}
