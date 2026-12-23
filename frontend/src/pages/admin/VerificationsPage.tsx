import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type { VerificationPage, VerificationStatus } from "../../api/types";
import { SearchIcon } from "../../components/icons";
import { Badge, Card, EmptyState, ErrorBanner, PageHeader, Spinner, StatusBadge } from "../../components/ui";
import { RISK_TONE, STATUS_LABEL, formatDateTime, formatPercent, humanizeCode, initials, shortId } from "../../lib/format";

const PAGE_SIZE = 20;
const FILTERS: (VerificationStatus | "")[] = ["", "manual_review", "verified", "rejected", "error"];

export default function VerificationsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") ?? "") as VerificationStatus | "";
  const q = params.get("q") ?? "";
  const page = Number(params.get("page") ?? "1");
  const [search, setSearch] = useState(q);
  const [data, setData] = useState<VerificationPage | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => setSearch(q), [q]);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    api
      .listVerifications({ status, q, page, page_size: PAGE_SIZE }, controller.signal)
      .then(setData)
      .catch((err) => err.name !== "AbortError" && setError(err));
    return () => controller.abort();
  }, [status, q, page]);

  const update = (next: Record<string, string>) => {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    if (!("page" in next)) merged.delete("page");
    setParams(merged);
  };

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const isQueue = status === "manual_review";

  return (
    <>
      <PageHeader
        title={isQueue ? "Review queue" : "Verifications"}
        description={
          isQueue
            ? "Submissions the agents could not decide with confidence. Oldest cases first is a good habit."
            : "Every verification, newest first. Open a row to see the evidence and the agent trace."
        }
      />

      <Card flush>
        <div className="toolbar">
          <div className="segmented" role="tablist" aria-label="Status filter">
            {FILTERS.map((f) => (
              <button key={f || "all"} type="button" role="tab" aria-selected={status === f} onClick={() => update({ status: f })}>
                {f ? STATUS_LABEL[f] : "All"}
              </button>
            ))}
          </div>
          <form
            className="search"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              update({ q: search.trim() });
            }}
          >
            <div className="input-icon" style={{ flex: 1 }}>
              <SearchIcon size={16} />
              <input
                type="search"
                placeholder="Name, ID number or reference"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                aria-label="Search"
              />
            </div>
            <button type="submit" className="btn btn-secondary">
              Search
            </button>
          </form>
        </div>

        {error ? (
          <div className="card-body">
            <ErrorBanner error={error} />
          </div>
        ) : !data ? (
          <Spinner />
        ) : data.items.length === 0 ? (
          <EmptyState title="No verifications found">Try another filter, or submit one from the verification flow.</EmptyState>
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Applicant</th>
                    <th>Status</th>
                    <th className="num">Confidence</th>
                    <th>Risk</th>
                    <th className="num">Flags</th>
                    <th>Submitted</th>
                    <th>Reference</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((item) => (
                    <tr key={item.id} className="row-link" onClick={() => navigate(`/admin/verifications/${item.id}`)}>
                      <td>
                        <div className="person">
                          <span className="avatar" aria-hidden="true">
                            {initials(item.full_name)}
                          </span>
                          <div>
                            <Link to={`/admin/verifications/${item.id}`} onClick={(e) => e.stopPropagation()} style={{ color: "inherit" }}>
                              {item.full_name ?? "Unknown applicant"}
                            </Link>
                            <div className="mono" style={{ fontSize: "0.76rem" }}>
                              {item.id_number ?? "No ID number"}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td>
                        <StatusBadge status={item.status} />
                      </td>
                      <td className="num">{formatPercent(item.confidence)}</td>
                      <td>{item.risk_level ? <Badge tone={RISK_TONE[item.risk_level]}>{humanizeCode(item.risk_level)}</Badge> : <span className="subtle">—</span>}</td>
                      <td className="num">{item.flag_count}</td>
                      <td className="muted">{formatDateTime(item.created_at)}</td>
                      <td>
                        <span className="mono">{shortId(item.id)}</span>
                        <span className="subtle small"> · {item.channel}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="pagination">
              <span className="subtle small">
                {data.total} result{data.total === 1 ? "" : "s"} · page {page} of {pages}
              </span>
              <div>
                <button type="button" className="btn btn-secondary btn-small" disabled={page <= 1} onClick={() => update({ page: String(page - 1) })}>
                  Previous
                </button>
                <button type="button" className="btn btn-secondary btn-small" disabled={page >= pages} onClick={() => update({ page: String(page + 1) })}>
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </Card>
    </>
  );
}
