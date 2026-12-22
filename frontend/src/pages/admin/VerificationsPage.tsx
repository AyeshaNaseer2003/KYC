import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type { VerificationPage, VerificationStatus } from "../../api/types";
import { Badge, EmptyState, ErrorBanner, Spinner, StatusBadge } from "../../components/ui";
import { RISK_TONE, STATUS_LABEL, formatDateTime, formatPercent, shortId } from "../../lib/format";

const PAGE_SIZE = 20;
const FILTERS: (VerificationStatus | "")[] = ["", "manual_review", "verified", "rejected", "error"];

export default function VerificationsPage() {
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") ?? "") as VerificationStatus | "";
  const q = params.get("q") ?? "";
  const page = Number(params.get("page") ?? "1");
  const [search, setSearch] = useState(q);
  const [data, setData] = useState<VerificationPage | null>(null);
  const [error, setError] = useState<unknown>(null);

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

  return (
    <div className="page">
      <div className="page-head">
        <h1>Verifications</h1>
      </div>

      <div className="filters">
        <div className="segmented" role="tablist" aria-label="Status filter">
          {FILTERS.map((f) => (
            <button key={f || "all"} type="button" role="tab" aria-selected={status === f} onClick={() => update({ status: f })}>
              {f ? STATUS_LABEL[f] : "All"}
            </button>
          ))}
        </div>
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault();
            update({ q: search.trim() });
          }}
        >
          <input
            type="search"
            placeholder="Search name, ID number or reference"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search"
          />
          <button type="submit" className="btn btn-ghost">
            Search
          </button>
        </form>
      </div>

      <ErrorBanner error={error} />
      {!data ? (
        !error && <Spinner />
      ) : data.items.length === 0 ? (
        <EmptyState title="No verifications found">Try another filter, or submit one from the Verify page.</EmptyState>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Submitted</th>
                  <th>Name</th>
                  <th>ID number</th>
                  <th>Status</th>
                  <th className="num">Confidence</th>
                  <th>Risk</th>
                  <th className="num">Flags</th>
                  <th>Channel</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <Link to={`/admin/verifications/${item.id}`}>
                        <code>{shortId(item.id)}</code>
                      </Link>
                    </td>
                    <td>{formatDateTime(item.created_at)}</td>
                    <td>{item.full_name ?? <span className="muted">—</span>}</td>
                    <td>{item.id_number ? <code>{item.id_number}</code> : <span className="muted">—</span>}</td>
                    <td>
                      <StatusBadge status={item.status} />
                    </td>
                    <td className="num">{formatPercent(item.confidence)}</td>
                    <td>{item.risk_level ? <Badge tone={RISK_TONE[item.risk_level]}>{item.risk_level}</Badge> : "—"}</td>
                    <td className="num">{item.flag_count}</td>
                    <td className="muted small">{item.channel}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pagination">
            <span className="muted small">
              {data.total} result{data.total === 1 ? "" : "s"} · page {page} of {pages}
            </span>
            <div>
              <button type="button" className="btn btn-ghost btn-small" disabled={page <= 1} onClick={() => update({ page: String(page - 1) })}>
                Previous
              </button>
              <button type="button" className="btn btn-ghost btn-small" disabled={page >= pages} onClick={() => update({ page: String(page + 1) })}>
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
