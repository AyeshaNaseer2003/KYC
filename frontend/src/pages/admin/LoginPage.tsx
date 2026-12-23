import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../auth/AuthContext";
import { FlowShell } from "../../components/FlowShell";
import { ActivityIcon, InboxIcon, ScanIcon, ShieldIcon } from "../../components/icons";
import { ErrorBanner } from "../../components/ui";

export default function LoginPage() {
  const { token, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const from = (location.state as { from?: string } | null)?.from ?? "/admin";

  if (token) return <Navigate to={from} replace />;

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <FlowShell
      aside={
        <>
          <div className="flow-aside-intro">
            <h2>Identity verification console</h2>
            <p>Run verifications, add liveness and sanctions checks, work the review queue and audit every decision.</p>
          </div>
          <ul className="trust-list">
            <li>
              <ScanIcon size={16} /> OCR and face matching, with optional liveness and sanctions checks
            </li>
            <li>
              <InboxIcon size={16} /> Manual-review queue with full evidence
            </li>
            <li>
              <ActivityIcon size={16} /> Outcomes, fraud signals and agent traces
            </li>
            <li>
              <ShieldIcon size={16} /> Every decision recorded in the audit trail
            </li>
          </ul>
        </>
      }
    >
      <div style={{ maxWidth: 400, width: "100%", display: "grid", gap: "1.5rem" }}>
        <div className="step-head">
          <span className="eyebrow">Console access</span>
          <h1>Sign in</h1>
          <p className="muted">Use your operator account to open the console.</p>
        </div>
        <form onSubmit={onSubmit} className="form">
          <ErrorBanner error={error} />
          <label className="field">
            <span className="field-label">Username</span>
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
          </label>
          <label className="field">
            <span className="field-label">Password</span>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </label>
          <button type="submit" className="btn btn-primary btn-large btn-block" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
          <p className="field-hint">Accounts are configured with ADMIN_USERNAME and ADMIN_PASSWORD on the server.</p>
        </form>
      </div>
    </FlowShell>
  );
}
