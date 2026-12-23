import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../api/client";
import type { HealthResponse, StatsResponse, VerificationStatus } from "../../api/types";
import { DailyOutcomesChart, TopFlagsChart } from "../../components/charts";
import { ActivityIcon, BoltIcon, ClockIcon, GaugeIcon, InboxIcon } from "../../components/icons";
import { Badge, Card, ErrorBanner, PageHeader, Spinner } from "../../components/ui";
import { STATUS_LABEL, formatCount, formatMs, formatPercent, humanizeCode } from "../../lib/format";

const RANGES = [7, 14, 30] as const;

const STATUS_ORDER: VerificationStatus[] = ["verified", "manual_review", "rejected", "error", "processing"];

const COMPONENT_LABEL: Record<string, string> = {
  card_detector: "Card detector",
  ocr: "OCR",
  face_detector: "Face detector",
  face_recognition: "Face recognition",
};

const STATUS_COLOR: Record<VerificationStatus, string> = {
  verified: "var(--status-good)",
  manual_review: "var(--status-warning)",
  rejected: "var(--status-critical)",
  error: "var(--status-serious)",
  processing: "var(--status-neutral)",
};

function StatTile({ label, value, hint, icon }: { label: string; value: string; hint?: string; icon: ReactNode }) {
  return (
    <div className="stat-tile">
      <div className="stat-top">
        <span className="stat-label">{label}</span>
        <span className="stat-icon" aria-hidden="true">
          {icon}
        </span>
      </div>
      <div className="stat-value">{value}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}

export default function DashboardPage() {
  const [days, setDays] = useState<number>(14);
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setError(null);
    api.getStats(days).then(setStats).catch(setError);
  }, [days]);

  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  const total = stats ? Object.values(stats.by_status).reduce((a, b) => a + b, 0) : 0;

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Verification volume, automated decisions and fraud signals."
        actions={
          <div className="segmented" role="tablist" aria-label="Date range">
            {RANGES.map((r) => (
              <button key={r} type="button" role="tab" aria-selected={days === r} onClick={() => setDays(r)}>
                {r} days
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
          <div className="stat-grid">
            <StatTile label="Total verifications" value={formatCount(stats.total)} hint="All time" icon={<ActivityIcon size={17} />} />
            <StatTile
              label="Awaiting review"
              value={formatCount(stats.pending_review)}
              hint="In the manual-review queue"
              icon={<InboxIcon size={17} />}
            />
            <StatTile
              label="Automated decisions"
              value={formatPercent(stats.auto_decision_rate)}
              hint="Decided without a reviewer"
              icon={<BoltIcon size={17} />}
            />
            <StatTile
              label="Average confidence"
              value={formatPercent(stats.average_confidence)}
              hint="Across decided verifications"
              icon={<GaugeIcon size={17} />}
            />
            <StatTile
              label="Processing time"
              value={formatMs(stats.average_processing_ms)}
              hint="Average, upload to decision"
              icon={<ClockIcon size={17} />}
            />
          </div>

          <Card title="Outcomes per day" actions={<span className="subtle">Last {days} days</span>}>
            <DailyOutcomesChart data={stats.daily} />
          </Card>

          <div className="grid-2">
            <Card title="Most frequent fraud signals">
              <TopFlagsChart flags={stats.top_flags} />
            </Card>
            <Card
              title="Status breakdown"
              actions={
                <Link to="/admin/verifications?status=manual_review" className="small">
                  Open review queue
                </Link>
              }
            >
              <ul className="status-rows">
                {STATUS_ORDER.map((status) => [status, stats.by_status[status] ?? 0] as const).map(([status, count]) => (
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
                ))}
              </ul>
            </Card>
          </div>
        </>
      )}

      {health && (
        <Card title="AI components" actions={<span className="subtle">Database: {health.database}</span>}>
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
