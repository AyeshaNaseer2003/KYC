// Small presentational components shared across pages.

import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { VerificationStatus } from "../api/types";
import { STATUS_LABEL, STATUS_TONE, formatPercent, type Tone } from "../lib/format";
import { AlertIcon, CheckIcon, CrossIcon, LogoGlyph } from "./icons";

/** Soft fill + coloured dot + text: status is never conveyed by colour alone. */
export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className={`badge tone-${tone}`}>
      <span className="badge-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export function StatusBadge({ status }: { status: VerificationStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>;
}

export function Logo({ to = "/", tag }: { to?: string; tag?: string }) {
  return (
    <Link to={to} className="logo" aria-label="KYC Sentinel home">
      <span className="logo-mark">
        <LogoGlyph size={18} />
      </span>
      <span>KYC Sentinel</span>
      {tag && <span className="logo-tag">{tag}</span>}
    </Link>
  );
}

export function Card({
  title,
  actions,
  children,
  className = "",
  flush = false,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  /** No body padding: for tables that run edge to edge. */
  flush?: boolean;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-header">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {flush ? children : <div className="card-body">{children}</div>}
    </section>
  );
}

export function PageHeader({
  title,
  description,
  breadcrumbs,
  meta,
  actions,
}: {
  title: ReactNode;
  description?: ReactNode;
  breadcrumbs?: { label: string; to?: string }[];
  meta?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div className="page-header-text">
        {breadcrumbs && (
          <nav className="breadcrumbs" aria-label="Breadcrumb">
            {breadcrumbs.map((crumb, i) => (
              <span key={crumb.label} style={{ display: "contents" }}>
                {i > 0 && <span aria-hidden="true">/</span>}
                {crumb.to ? <Link to={crumb.to}>{crumb.label}</Link> : <span>{crumb.label}</span>}
              </span>
            ))}
          </nav>
        )}
        <div className="title-row">
          {typeof title === "string" ? <h1>{title}</h1> : title}
        </div>
        {description && <p className="muted">{description}</p>}
        {meta && <div className="meta-row">{meta}</div>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </header>
  );
}

/** Labelled 0..1 meter; the number is always printed next to the bar. */
export function ScoreBar({ label, value, invert = false }: { label: string; value: number; invert?: boolean }) {
  const good = invert ? 1 - value : value;
  const tone: Tone = good >= 0.8 ? "good" : good >= 0.5 ? "warning" : "critical";
  return (
    <div>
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

/** Round status mark for a check: tick, cross or dash, plus hidden text for screen readers. */
export function CheckMark({ passed }: { passed: boolean | null }) {
  const tone: Tone = passed === null ? "neutral" : passed ? "good" : "critical";
  return (
    <span className={`check-icon tone-${tone}`}>
      {passed === null ? "–" : passed ? <CheckIcon size={13} /> : <CrossIcon size={13} />}
      <span className="visually-hidden">{passed === null ? "not evaluated" : passed ? "passed" : "failed"}</span>
    </span>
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
      <AlertIcon size={18} />
      <span>{message}</span>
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
