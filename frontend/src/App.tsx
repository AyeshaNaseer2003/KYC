import { NavLink, Navigate, Route, Routes } from "react-router-dom";

import { RequireAuth, useAuth } from "./auth/AuthContext";
import DashboardPage from "./pages/admin/DashboardPage";
import LoginPage from "./pages/admin/LoginPage";
import VerificationDetailPage from "./pages/admin/VerificationDetailPage";
import VerificationsPage from "./pages/admin/VerificationsPage";
import VerifyPage from "./pages/VerifyPage";

function Header() {
  const { token, username, logout } = useAuth();
  return (
    <header className="topbar">
      <NavLink to="/" className="brand">
        <span className="brand-mark" aria-hidden="true">
          ✓
        </span>
        KYC Sentinel
      </NavLink>
      <nav>
        <NavLink to="/" end>
          Verify
        </NavLink>
        {token && (
          <>
            <NavLink to="/admin" end>
              Dashboard
            </NavLink>
            <NavLink to="/admin/verifications">Verifications</NavLink>
          </>
        )}
      </nav>
      <div className="topbar-right">
        {token ? (
          <>
            <span className="muted small">{username}</span>
            <button type="button" className="btn btn-ghost btn-small" onClick={logout}>
              Sign out
            </button>
          </>
        ) : (
          <NavLink to="/admin/login" className="btn btn-ghost btn-small">
            Reviewer sign in
          </NavLink>
        )}
      </div>
    </header>
  );
}

export default function App() {
  return (
    <>
      <Header />
      <main className="container">
        <Routes>
          <Route path="/" element={<VerifyPage />} />
          <Route path="/admin/login" element={<LoginPage />} />
          <Route path="/admin" element={<RequireAuth><DashboardPage /></RequireAuth>} />
          <Route path="/admin/verifications" element={<RequireAuth><VerificationsPage /></RequireAuth>} />
          <Route path="/admin/verifications/:id" element={<RequireAuth><VerificationDetailPage /></RequireAuth>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </>
  );
}
