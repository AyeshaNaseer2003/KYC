// Pure formatting helpers (unit-tested in format.test.ts).

import type { RiskLevel, Severity, StepResult, VerificationStatus } from "../api/types";

export const STATUS_LABEL: Record<VerificationStatus, string> = {
  verified: "Verified",
  rejected: "Rejected",
  manual_review: "Manual review",
  processing: "Processing",
  error: "Error",
};

/** Status tone drives both colour and icon - colour never carries meaning alone. */
export type Tone = "good" | "warning" | "critical" | "serious" | "neutral";

export const STATUS_TONE: Record<VerificationStatus, Tone> = {
  verified: "good",
  manual_review: "warning",
  rejected: "critical",
  error: "serious",
  processing: "neutral",
};

export const TONE_ICON: Record<Tone, string> = {
  good: "✓",
  warning: "!",
  critical: "✕",
  serious: "⚠",
  neutral: "…",
};

export const RISK_TONE: Record<RiskLevel, Tone> = { low: "good", medium: "warning", high: "critical" };

export const SEVERITY_TONE: Record<Severity, Tone> = {
  low: "neutral",
  medium: "warning",
  high: "serious",
  critical: "critical",
};

export const STEP_TONE: Record<StepResult, Tone> = { passed: "good", review: "warning", failed: "critical" };

export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

/** Compact counts: 1,284 / 12.9K / 4.2M */
export function formatCount(value: number): string {
  if (Math.abs(value) < 10_000) return value.toLocaleString("en-US");
  if (Math.abs(value) < 1_000_000) return `${(value / 1000).toFixed(1).replace(/\.0$/, "")}K`;
  return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}

/** "DUPLICATE_ID_DIFFERENT_FACE" -> "Duplicate id different face" */
export function humanizeCode(code: string): string {
  const text = code.replace(/[_-]+/g, " ").toLowerCase().trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}

/** Round an axis maximum up to a clean number (1, 2, 5 x 10^n). */
export function niceMax(value: number): number {
  if (value <= 0) return 1;
  const exponent = Math.floor(Math.log10(value));
  const base = 10 ** exponent;
  for (const step of [1, 2, 5, 10]) {
    if (value <= step * base) return step * base;
  }
  return 10 * base;
}
