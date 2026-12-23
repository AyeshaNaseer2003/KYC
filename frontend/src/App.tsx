import { Link, NavLink, Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";

import { RequireAuth, useAuth } from "./auth/AuthContext";
import { ExternalIcon, GridIcon, InboxIcon, ListIcon, LogOutIcon } from "./components/icons";
import { Logo } from "./components/ui";
import { initials } from "./lib/format";
import DashboardPage from "./pages/admin/DashboardPage";
import LoginPage from "./pages/admin/LoginPage";
import VerificationDetailPage from "./pages/admin/VerificationDetailPage";
import VerificationsPage from "./pages/admin/VerificationsPage";
import VerifyPage from "./pages/VerifyPage";

/** Reviewer console: sidebar navigation + content. */
function AdminShell() {
  const { username, logout } = useAuth();
  const { pathname, search } = useLocation();
  const inList = pathname.startsWith("/admin/verifications");
  const reviewQueue = inList && new URLSearchParams(search).get("status") === "manual_review";
  const link = (active: boolean) => `nav-link${active ? " active" : ""}`;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Logo to="/admin" />
        <nav className="nav-group" aria-label="Console">
          <span className="nav-label">Overview</span>
          <NavLink to="/admin" end className={({ isActive }) => link(isActive)}>
            <GridIcon size={18} /> Dashboard
          </NavLink>
          <Link to="/admin/verifications?status=manual_review" className={link(reviewQueue)}>
            <InboxIcon size={18} /> Review queue
          </Link>
          <Link to="/admin/verifications" className={link(inList && !reviewQueue)}>
            <ListIcon size={18} /> All verifications
          </Link>
        </nav>
        <nav className="nav-group" aria-label="Product">
          <span className="nav-label">Product</span>
          <a href="/" target="_blank" rel="noreferrer" className="nav-link">
            <ExternalIcon size={18} /> Verification flow
          </a>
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
      <Route path="/" element={<VerifyPage />} />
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
        <Route path="verifications" element={<VerificationsPage />} />
        <Route path="verifications/:id" element={<VerificationDetailPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
