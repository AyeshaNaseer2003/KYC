import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { api } from "../../api/client";
import type { HealthResponse, StatsResponse, VerificationPage, VerificationStatus } from "../../api/types";
import { DailyOutcomesChart, TopFlagsChart } from "../../components/charts";
import { Badge, Card, EmptyState, ErrorBanner, PageHeader, Spinner, StatusBadge } from "../../components/ui";
import {
  STATUS_LABEL,
  formatCount,
  formatDateTime,
  formatMs,
  formatPercent,
  humanizeCode,
  initials,
} from "../../lib/format";

const RANGES = [7, 14, 30] as const;

const STATUS_ORDER: VerificationStatus[] = ["verified", "manual_review", "rejected", "error", "processing"];

const STATUS_COLOR: Record<VerificationStatus, string> = {
  verified: "var(--status-good)",
  manual_review: "var(--status-warning)",
  rejected: "var(--status-critical)",
  error: "var(--status-serious)",
  processing: "var(--status-neutral)",
};

const COMPONENT_LABEL: Record<string, string> = {
  card_detector: "Card detector",
  ocr: "OCR",
  face_detector: "Face detector",
  face_recognition: "Face recognition",
  liveness: "Liveness (anti-spoofing)",
  watchlist_screening: "Watchlist screening",
};

function StatTile({ label, value, hint, attention = false }: { label: string; value: string; hint?: string; attention?: boolean }) {
  return (
    <div className={`stat-tile${attention ? " attention" : ""}`}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const [days, setDays] = useState<number>(14);
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [recent, setRecent] = useState<VerificationPage | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setError(null);
    api.getStats(days).then(setStats).catch(setError);
  }, [days]);

  useEffect(() => {
    api.listVerifications({ page: 1, page_size: 6 }).then(setRecent).catch(() => setRecent(null));
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  const total = stats ? Object.values(stats.by_status).reduce((a, b) => a + b, 0) : 0;

  return (
    <>
      <PageHeader
        title="Overview"
        description="Verification volume, automated decisions and fraud signals."
        actions={
          <div className="segmented" role="tablist" aria-label="Date range">
            {RANGES.map((r) => (
              <button key={r} type="button" role="tab" aria-selected={days === r} onClick={() => setDays(r)}>
                Last {r} days
              </button>
            ))}
          </div>
        }
      />
      <ErrorBanner error={error} />
      {!stats ? (
        !error && <Spinner />
      ) : (
        <>
          <section className="stat-strip" aria-label="Key metrics">
            <StatTile label="Total verifications" value={formatCount(stats.total)} hint="All time" />
            <StatTile
              label="Awaiting review"
              value={formatCount(stats.pending_review)}
              hint="In the manual-review queue"
              attention={stats.pending_review > 0}
            />
            <StatTile label="Automated decisions" value={formatPercent(stats.auto_decision_rate)} hint="Decided without a reviewer" />
            <StatTile label="Average confidence" value={formatPercent(stats.average_confidence)} hint="Across decided verifications" />
            <StatTile label="Average processing time" value={formatMs(stats.average_processing_ms)} hint="Upload to decision" />
          </section>

          <div className="grid-main-side">
            <Card title="Outcomes per day" actions={<span className="subtle">Last {days} days</span>}>
              <DailyOutcomesChart data={stats.daily} />
            </Card>
            <Card
              title="Status breakdown"
              actions={
                <Link to="/admin/verifications?status=manual_review" className="small">
                  Review queue
                </Link>
              }
            >
              <ul className="status-rows">
                {STATUS_ORDER.map((status) => {
                  const count = stats.by_status[status] ?? 0;
                  return (
                    <li key={status}>
                      <span>{STATUS_LABEL[status] ?? humanizeCode(status)}</span>
                      <strong className="tabular">
                        {formatCount(count)}
                        <span className="subtle small"> · {formatPercent(total ? count / total : 0)}</span>
                      </strong>
                      <span className="status-share" aria-hidden="true">
                        <span style={{ width: `${total ? (count / total) * 100 : 0}%`, background: STATUS_COLOR[status] }} />
                      </span>
                    </li>
                  );
                })}
              </ul>
            </Card>
          </div>

          <div className="grid-main-side">
            <Card
              title="Recent verifications"
              flush
              actions={
                <Link to="/admin/verifications" className="small">
                  View all
                </Link>
              }
            >
              {!recent ? (
                <Spinner />
              ) : recent.items.length === 0 ? (
                <EmptyState title="No verifications yet">Start one with New verification. Results appear here.</EmptyState>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Applicant</th>
                        <th>Status</th>
                        <th className="num">Confidence</th>
                        <th>Submitted</th>
                      </tr>
                    </thead>
                    <tbody>
                      {recent.items.map((item) => (
                        <tr key={item.id} className="row-link" onClick={() => navigate(`/admin/verifications/${item.id}`)}>
                          <td>
                            <div className="person">
                              <span className="avatar" aria-hidden="true">
                                {initials(item.full_name)}
                              </span>
                              <Link
                                to={`/admin/verifications/${item.id}`}
                                onClick={(e) => e.stopPropagation()}
                                style={{ color: "inherit" }}
                              >
                                {item.full_name ?? "Unknown applicant"}
                              </Link>
                            </div>
                          </td>
                          <td>
                            <StatusBadge status={item.status} />
                          </td>
                          <td className="num">{formatPercent(item.confidence)}</td>
                          <td className="muted">{formatDateTime(item.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
            <Card title="Top fraud signals" actions={<span className="subtle">All time</span>}>
              <TopFlagsChart flags={stats.top_flags} />
            </Card>
          </div>
        </>
      )}

      {health && (
        <Card title="Pipeline components" actions={<span className="subtle">Database: {health.database}</span>}>
          <table className="component-table">
            <tbody>
              {Object.entries(health.components).map(([key, component]) => (
                <tr key={key}>
                  <td>{COMPONENT_LABEL[key] ?? humanizeCode(key)}</td>
                  <td>
                    <code>{component.name}</code>
                  </td>
                  <td>
                    <Badge tone={component.available ? "good" : "warning"}>
                      {component.available ? "Available" : "Fallback"}
                    </Badge>
                  </td>
                  <td className="subtle small">{component.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}
