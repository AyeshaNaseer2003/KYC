import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../api/client";
import type { HealthResponse, StatsResponse } from "../../api/types";
import { DailyOutcomesChart, TopFlagsChart } from "../../components/charts";
import { Badge, Card, ErrorBanner, Spinner } from "../../components/ui";
import { formatCount, formatMs, formatPercent, humanizeCode } from "../../lib/format";

const RANGES = [7, 14, 30] as const;

function StatTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="stat-tile">
      <div className="stat-label">{label}</div>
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

  return (
    <div className="page">
      <div className="page-head">
        <h1>Dashboard</h1>
        <div className="segmented" role="tablist" aria-label="Date range">
          {RANGES.map((r) => (
            <button key={r} type="button" role="tab" aria-selected={days === r} onClick={() => setDays(r)}>
              Last {r} days
            </button>
          ))}
        </div>
      </div>
      <ErrorBanner error={error} />
      {!stats ? (
        !error && <Spinner />
      ) : (
        <>
          <div className="stat-grid">
            <StatTile label="Total verifications" value={formatCount(stats.total)} hint="all time" />
            <StatTile label="Awaiting review" value={formatCount(stats.pending_review)} hint="manual review queue" />
            <StatTile label="Automated decisions" value={formatPercent(stats.auto_decision_rate)} hint="verified or rejected without a human" />
            <StatTile label="Average confidence" value={formatPercent(stats.average_confidence)} />
            <StatTile label="Average processing time" value={formatMs(stats.average_processing_ms)} hint="upload to decision" />
          </div>

          <div className="grid-2">
            <Card title={`Outcomes per day · last ${days} days`} className="span-2">
              <DailyOutcomesChart data={stats.daily} />
            </Card>
            <Card title="Most frequent fraud signals">
              <TopFlagsChart flags={stats.top_flags} />
            </Card>
            <Card title="Status breakdown" actions={<Link to="/admin/verifications">Open queue →</Link>}>
              <table className="table compact">
                <tbody>
                  {Object.entries(stats.by_status).map(([status, count]) => (
                    <tr key={status}>
                      <td>{humanizeCode(status)}</td>
                      <td className="num">{formatCount(count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          </div>
        </>
      )}

      {health && (
        <Card title="AI components" actions={<span className="muted small">{health.database}</span>}>
          <ul className="component-list">
            {Object.entries(health.components).map(([key, component]) => (
              <li key={key}>
                <span className="component-key">{humanizeCode(key)}</span>
                <code>{component.name}</code>
                <Badge tone={component.available ? "good" : "warning"}>
                  {component.available ? "Available" : "Fallback"}
                </Badge>
                {component.detail && <span className="muted small">{component.detail}</span>}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
