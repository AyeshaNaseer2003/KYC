// Small presentational components shared across pages.

import { useEffect, useState, type ReactNode } from "react";

import { api } from "../api/client";
import type { CheckResult, VerificationStatus } from "../api/types";
import { STATUS_LABEL, STATUS_TONE, TONE_ICON, formatPercent, type Tone } from "../lib/format";

/** Colour + icon + text: status is never conveyed by colour alone. */
export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className={`badge tone-${tone}`}>
      <span className="badge-icon" aria-hidden="true">
        {TONE_ICON[tone]}
      </span>
      {children}
    </span>
  );
}

export function StatusBadge({ status }: { status: VerificationStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>;
}

export function Card({ title, actions, children, className = "" }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-header">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

/** Labelled 0..1 meter; the number is always printed next to the bar. */
export function ScoreBar({ label, value, invert = false }: { label: string; value: number; invert?: boolean }) {
  const good = invert ? 1 - value : value;
  const tone: Tone = good >= 0.8 ? "good" : good >= 0.5 ? "warning" : "critical";
  return (
    <div className="score-bar">
      <div className="score-bar-head">
        <span>{label}</span>
        <strong>{formatPercent(value)}</strong>
      </div>
      <div
        className="score-track"
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(value * 100)}
      >
        <div className={`score-fill fill-${tone}`} style={{ width: `${Math.max(2, value * 100)}%` }} />
      </div>
    </div>
  );
}

export function CheckList({ checks }: { checks: CheckResult[] }) {
  if (!checks.length) return <p className="muted">No checks were run.</p>;
  return (
    <ul className="check-list">
      {checks.map((check) => {
        const tone: Tone = check.passed === null ? "neutral" : check.passed ? "good" : "critical";
        const word = check.passed === null ? "Not evaluated" : check.passed ? "Passed" : "Failed";
        return (
          <li key={check.code}>
            <Badge tone={tone}>{word}</Badge>
            <div>
              <div className="check-label">{check.label}</div>
              <div className="check-detail">{check.detail}</div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="spinner-wrap" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}…</span>
    </div>
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="banner banner-error" role="alert">
      <span aria-hidden="true">⚠</span> {message}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

/** Evidence image fetched with the admin token and shown through an object URL. */
export function AuthImage({ url, alt }: { url?: string; alt: string }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!url) return;
    let objectUrl: string | null = null;
    let cancelled = false;
    api
      .getImage(url)
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setSrc(objectUrl);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url]);

  if (!url || failed) return <div className="image-placeholder">Not available</div>;
  if (!src) return <div className="image-placeholder">Loading…</div>;
  return <img className="evidence-image" src={src} alt={alt} />;
}
