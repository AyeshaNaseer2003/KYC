import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../../api/client";
import type { DocumentFields, VerificationDetail } from "../../api/types";
import { AuthImage, Badge, Card, CheckList, ErrorBanner, ScoreBar, Spinner, StatusBadge } from "../../components/ui";
import {
  RISK_TONE,
  SEVERITY_TONE,
  STATUS_LABEL,
  formatDate,
  formatDateTime,
  formatMs,
  formatPercent,
  humanizeCode,
} from "../../lib/format";

const FIELD_LABELS: [keyof DocumentFields, string][] = [
  ["full_name", "Full name"],
  ["id_number", "ID number"],
  ["date_of_birth", "Date of birth"],
  ["issue_date", "Issue date"],
  ["expiry_date", "Expiry date"],
  ["sex", "Sex"],
  ["nationality", "Nationality"],
  ["document_type", "Document type"],
];

export default function VerificationDetailPage() {
  const { id = "" } = useParams();
  const [record, setRecord] = useState<VerificationDetail | null>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(() => {
    api.getVerification(id).then(setRecord).catch(setError);
  }, [id]);
  useEffect(load, [load]);

  if (error && !record) return <ErrorBanner error={error} />;
  if (!record) return <Spinner />;

  const { decision, document, face_match: face, fraud } = record;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Link to="/admin/verifications" className="small">
            ← All verifications
          </Link>
          <h1>
            {document?.fields.full_name ?? "Unknown applicant"} <StatusBadge status={record.status} />
          </h1>
          <p className="muted small">
            <code>{record.id}</code> · {formatDateTime(record.created_at)} · {record.client.channel} · processed in{" "}
            {formatMs(record.processing_ms)}
          </p>
        </div>
      </div>
      <ErrorBanner error={error} />
      {record.error && <ErrorBanner error={record.error} />}

      {decision && (
        <Card
          title="AI decision"
          actions={
            <span className="muted small">
              Summary by {decision.summary_source === "llm" ? "Claude" : "rule template"}
            </span>
          }
        >
          <div className="decision-grid">
            <div>
              <div className="decision-head">
                <StatusBadge status={decision.status} />
                <span className="stat-value">{formatPercent(decision.confidence)}</span>
                <span className="muted">confidence</span>
                <Badge tone={RISK_TONE[decision.risk_level]}>{decision.risk_level} risk</Badge>
              </div>
              <p className="summary">{decision.summary}</p>
              <ul className="bullets">
                {decision.reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
            <div className="score-stack">
              <ScoreBar label="Document" value={decision.component_scores.document} />
              <ScoreBar label="Face match" value={decision.component_scores.face_match} />
              <ScoreBar label="Fraud risk" value={decision.component_scores.fraud_risk} invert />
            </div>
          </div>
        </Card>
      )}

      <ReviewPanel record={record} onDone={setRecord} />

      <Card title="Evidence">
        <div className="evidence-grid">
          <figure>
            <AuthImage url={record.images.document} alt="Rectified ID document" />
            <figcaption>Document ({document?.card_detector ?? "—"})</figcaption>
          </figure>
          <figure>
            <AuthImage url={record.images.document_face} alt="Portrait on the ID" />
            <figcaption>ID portrait</figcaption>
          </figure>
          <figure>
            <AuthImage url={record.images.selfie} alt="Selfie" />
            <figcaption>Selfie</figcaption>
          </figure>
        </div>
        {face && (
          <p className="face-summary">
            <Badge tone={face.matched ? "good" : face.matched === false ? "critical" : "neutral"}>
              {face.matched ? "Match" : face.matched === false ? "No match" : "Not compared"}
            </Badge>
            <span>
              {face.similarity !== null
                ? `Cosine similarity ${face.similarity.toFixed(3)} (threshold ${face.threshold}) · model ${face.model}`
                : face.detail}
            </span>
          </p>
        )}
      </Card>

      <div className="grid-2">
        {document && (
          <Card title="Extracted data" actions={<span className="muted small">OCR: {document.ocr_engine}</span>}>
            <table className="table compact">
              <tbody>
                {FIELD_LABELS.map(([key, label]) => {
                  const value = document.fields[key];
                  const conf = document.field_confidence[key];
                  return (
                    <tr key={key}>
                      <th scope="row">{label}</th>
                      <td>{value ? (key.endsWith("date") || key === "date_of_birth" ? formatDate(value) : value) : "—"}</td>
                      <td className="num muted small">{conf !== undefined ? formatPercent(conf) : ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {document.mrz && (
              <p className="small">
                MRZ ({document.mrz.format}):{" "}
                <Badge tone={document.mrz.valid ? "good" : "critical"}>
                  {document.mrz.valid ? "check digits valid" : "check digits invalid"}
                </Badge>
              </p>
            )}
            <details>
              <summary className="small">Raw OCR text ({document.ocr_lines.length} lines)</summary>
              <pre className="ocr-text">{document.ocr_lines.join("\n") || "(none)"}</pre>
            </details>
          </Card>
        )}

        <Card title="Fraud signals" actions={fraud && <Badge tone={RISK_TONE[fraud.risk_level]}>{`risk ${formatPercent(fraud.risk_score)}`}</Badge>}>
          {!fraud || fraud.flags.length === 0 ? (
            <p className="muted">No fraud signals raised.</p>
          ) : (
            <ul className="flag-list">
              {fraud.flags.map((flag) => (
                <li key={flag.code}>
                  <Badge tone={SEVERITY_TONE[flag.severity]}>{flag.severity}</Badge>
                  <div>
                    <div className="check-label">{humanizeCode(flag.code)}</div>
                    <div className="check-detail">{flag.message}</div>
                    {flag.related_verification_ids.map((rid) => (
                      <Link key={rid} to={`/admin/verifications/${rid}`} className="small">
                        related: <code>{rid.slice(0, 8)}</code>{" "}
                      </Link>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {document && (
          <Card title="Document checks">
            <CheckList checks={document.checks} />
          </Card>
        )}
      </div>

      <Card title="Agent trace" actions={<span className="muted small">LangGraph execution order</span>}>
        <ol className="trace">
          {record.trace.map((t) => (
            <li key={t.agent} className={t.status === "error" ? "trace-error" : ""}>
              <div className="trace-head">
                <strong>{humanizeCode(t.agent)}</strong>
                <span className="muted small">{formatMs(t.duration_ms)}</span>
                {t.status === "error" && <Badge tone="critical">error</Badge>}
              </div>
              <div className="small">{t.summary}</div>
            </li>
          ))}
        </ol>
      </Card>

      <DangerZone id={record.id} />
    </div>
  );
}

function ReviewPanel({ record, onDone }: { record: VerificationDetail; onDone: (r: VerificationDetail) => void }) {
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (record.review) {
    return (
      <Card title="Manual review">
        <p>
          <StatusBadge status={record.review.decision} /> by <strong>{record.review.reviewer}</strong> on{" "}
          {formatDateTime(record.review.reviewed_at)} (was {STATUS_LABEL[record.review.previous_status]})
        </p>
        {record.review.notes && <blockquote>{record.review.notes}</blockquote>}
      </Card>
    );
  }
  if (record.status === "processing") return null;

  const decide = async (decision: "verified" | "rejected") => {
    setBusy(true);
    setError(null);
    try {
      onDone(await api.reviewVerification(record.id, decision, notes));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title={record.status === "manual_review" ? "Your review is needed" : "Override decision"}>
      <ErrorBanner error={error} />
      <label className="form">
        Reviewer notes
        <textarea
          rows={3}
          value={notes}
          maxLength={2000}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="What did you check? (stored in the audit trail)"
        />
      </label>
      <div className="actions">
        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => decide("rejected")}>
          Reject
        </button>
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => decide("verified")}>
          Approve
        </button>
      </div>
    </Card>
  );
}

function DangerZone({ id }: { id: string }) {
  const navigate = useNavigate();
  const [error, setError] = useState<unknown>(null);
  const erase = async () => {
    if (!window.confirm("Permanently delete this verification and its images?")) return;
    try {
      await api.deleteVerification(id);
      navigate("/admin/verifications");
    } catch (err) {
      setError(err);
    }
  };
  return (
    <Card title="Data erasure">
      <ErrorBanner error={error} />
      <p className="muted small">Deletes the record, extracted data, face embedding and stored images (right to erasure).</p>
      <button type="button" className="btn btn-danger btn-small" onClick={erase}>
        Delete verification
      </button>
    </Card>
  );
}
