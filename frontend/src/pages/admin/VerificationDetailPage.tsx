// Case view for one verification: evidence, extracted data and the optional
// liveness / sanctions checks in the main column; the AI decision, the reviewer
// action and fraud signals in a sticky side column.

import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { api } from "../../api/client";
import type { DocumentFields, HealthResponse, VerificationDetail } from "../../api/types";
import { ChevronRightIcon } from "../../components/icons";
import {
  AuthImage,
  Badge,
  Card,
  CheckMark,
  ErrorBanner,
  PageHeader,
  ScoreBar,
  Spinner,
  StatusBadge,
} from "../../components/ui";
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
import { FaceMatchCheck, LivenessCheck, ScreeningCheck } from "./OptionalChecks";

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

const DATE_FIELDS = new Set<keyof DocumentFields>(["date_of_birth", "issue_date", "expiry_date"]);

export default function VerificationDetailPage() {
  const { id = "" } = useParams();
  const [record, setRecord] = useState<VerificationDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  // Set when the console has just run this verification (see NewVerificationPage).
  const fresh = Boolean((useLocation().state as { fresh?: boolean } | null)?.fresh);

  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  const load = useCallback(() => {
    setRecord(null);
    setError(null);
    api.getVerification(id).then(setRecord).catch(setError);
  }, [id]);
  useEffect(load, [load]);

  if (error && !record) return <ErrorBanner error={error} />;
  if (!record) return <Spinner />;

  const { decision, document, face_match: face, fraud } = record;
  const name = document?.fields.full_name ?? "Unknown applicant";

  return (
    <>
      <PageHeader
        breadcrumbs={[{ label: "Verifications", to: "/admin/verifications" }, { label: name }]}
        title={
          <>
            <h1>{name}</h1>
            <StatusBadge status={record.status} />
          </>
        }
        meta={
          <>
            <span>
              Reference <code>{record.id}</code>
            </span>
            <span>Submitted {formatDateTime(record.created_at)}</span>
            <span>Channel: {record.client.channel}</span>
            <span>Processed in {formatMs(record.processing_ms)}</span>
          </>
        }
      />
      {record.error && <ErrorBanner error={record.error} />}

      <div className="case-layout">
        <div className="case-main">
          <Card title="Evidence" actions={<span className="subtle">Card detector: {document?.card_detector ?? "—"}</span>}>
            <div className="evidence-grid">
              <figure>
                <AuthImage url={record.images.document} alt="Rectified ID document" />
                <figcaption>ID document, straightened</figcaption>
              </figure>
              <figure>
                <AuthImage url={record.images.document_face} alt="Portrait on the ID" />
                <figcaption>Portrait on the ID</figcaption>
              </figure>
              <figure>
                {record.images.selfie ? (
                  <AuthImage url={record.images.selfie} alt="Face image" />
                ) : (
                  <div className="image-placeholder">No face image</div>
                )}
                <figcaption>Face image</figcaption>
              </figure>
            </div>
            {face && (
              <p className="face-summary">
                <Badge tone={face.matched ? "good" : face.matched === false ? "critical" : "neutral"}>
                  {face.matched
                    ? "Faces match"
                    : face.matched === false
                      ? "Faces do not match"
                      : face.selfie_provided === false
                        ? "Face match skipped"
                        : "Not compared"}
                </Badge>
                <span>
                  {face.similarity !== null
                    ? `Cosine similarity ${face.similarity.toFixed(3)} · threshold ${face.threshold} · ${face.model}`
                    : face.detail}
                </span>
              </p>
            )}
          </Card>

          <section className="optional-checks" aria-labelledby="optional-checks-title">
            <div className="section-head">
              <h2 id="optional-checks-title">Optional checks</h2>
              <span className="subtle small">Run any of them, or none. The OCR result is never changed.</span>
            </div>
            {fresh && !record.liveness && !record.screening && (
              <p className="notice">
                {face?.selfie_provided === false
                  ? "The ID card has been read; the face match was skipped. You can add a face image, run a liveness check, a sanctions check, or any of them."
                  : "OCR and face matching are complete. You can now run a liveness check, a sanctions check, or both."}
              </p>
            )}
            <div className="optional-checks-grid">
              {face?.selfie_provided === false && (
                <FaceMatchCheck record={record} component={health?.components.face_recognition} />
              )}
              <LivenessCheck record={record} component={health?.components.liveness} onUpdated={setRecord} />
              <ScreeningCheck record={record} component={health?.components.watchlist_screening} onUpdated={setRecord} />
            </div>
          </section>

          {document && (
            <Card title="Extracted data" actions={<span className="subtle">OCR engine: {document.ocr_engine}</span>}>
              <table className="table compact">
                <tbody>
                  {FIELD_LABELS.map(([key, label]) => {
                    const value = document.fields[key];
                    const conf = document.field_confidence[key];
                    return (
                      <tr key={key}>
                        <th scope="row">{label}</th>
                        <td className={value ? "" : "subtle"}>
                          {value ? (DATE_FIELDS.has(key) ? formatDate(value) : key === "document_type" ? humanizeCode(value) : value) : "Not found"}
                        </td>
                        <td className="num subtle small">{conf !== undefined ? formatPercent(conf) : ""}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {document.mrz && (
                <p className="small" style={{ marginTop: "0.85rem", display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <span className="muted">Machine-readable zone ({document.mrz.format})</span>
                  <Badge tone={document.mrz.valid ? "good" : "critical"}>
                    {document.mrz.valid ? "Check digits valid" : "Check digits invalid"}
                  </Badge>
                </p>
              )}
              <details className="ocr-details" style={{ marginTop: "1rem" }}>
                <summary>Raw OCR text · {document.ocr_lines.length} lines</summary>
                <pre className="ocr-text" style={{ border: 0, borderRadius: 0 }}>
                  {document.ocr_lines.join("\n") || "(no text)"}
                </pre>
              </details>
            </Card>
          )}

          {document && (
            <Card
              title="Document checks"
              actions={
                <span className="subtle">
                  {document.checks.filter((c) => c.passed === true).length} of {document.checks.length} passed
                </span>
              }
            >
              <ul className="check-grid">
                {document.checks.map((check) => (
                  <li key={check.code} className="check-item">
                    <CheckMark passed={check.passed} />
                    <div>
                      <div className="check-label">{check.label}</div>
                      {check.detail && <div className="check-detail">{check.detail}</div>}
                    </div>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card title="Agent trace" actions={<span className="subtle">LangGraph, in execution order</span>}>
            <ol className="trace">
              {record.trace.map((t, i) => (
                <li key={`${t.agent}-${i}`} className={t.status === "error" ? "trace-error" : ""}>
                  <span className="trace-index">{i + 1}</span>
                  <div>
                    <div className="trace-name">
                      {humanizeCode(t.agent)} {t.status === "error" && <Badge tone="critical">Error</Badge>}
                    </div>
                    <div className="trace-summary">{t.summary}</div>
                  </div>
                  <span className="trace-time">{formatMs(t.duration_ms)}</span>
                </li>
              ))}
            </ol>
          </Card>
        </div>

        <aside className="case-side">
          {decision && (
            <Card title="Decision">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem" }}>
                <div className="confidence">
                  <span className="stat-value">{formatPercent(decision.confidence)}</span>
                  <span className="muted small">confidence</span>
                </div>
                <Badge tone={RISK_TONE[decision.risk_level]}>{humanizeCode(decision.risk_level)} risk</Badge>
              </div>
              <div className="score-stack" style={{ marginTop: "1rem" }}>
                <ScoreBar label="Document" value={decision.component_scores.document} />
                {face?.selfie_provided === false ? (
                  <div className="score-bar-head">
                    <span>Face match</span>
                    <span className="subtle">Skipped</span>
                  </div>
                ) : (
                  <ScoreBar label="Face match" value={decision.component_scores.face_match} />
                )}
                <ScoreBar label="Fraud risk" value={decision.component_scores.fraud_risk} invert />
              </div>
              <div className="divider" />
              <p className="summary">{decision.summary}</p>
              {decision.reasons.length > 0 && (
                <ul className="reason-list" style={{ marginTop: "0.75rem" }}>
                  {decision.reasons.map((r) => (
                    <li key={r}>
                      <ChevronRightIcon size={16} />
                      <span>{r}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}

          <ReviewPanel record={record} onDone={setRecord} />

          <Card
            title="Fraud signals"
            actions={fraud && <Badge tone={RISK_TONE[fraud.risk_level]}>{`Risk ${formatPercent(fraud.risk_score)}`}</Badge>}
          >
            {!fraud || fraud.flags.length === 0 ? (
              <p className="muted small">No fraud signals were raised.</p>
            ) : (
              <ul className="flag-list">
                {fraud.flags.map((flag) => (
                  <li key={flag.code}>
                    <Badge tone={SEVERITY_TONE[flag.severity]}>{humanizeCode(flag.severity)}</Badge>
                    <div>
                      <div className="check-label">{humanizeCode(flag.code)}</div>
                      <div className="check-detail">{flag.message}</div>
                      {flag.related_verification_ids.length > 0 && (
                        <div className="related">
                          {flag.related_verification_ids.map((rid) => (
                            <Link key={rid} to={`/admin/verifications/${rid}`}>
                              Related <code>{rid.slice(0, 8)}</code>
                            </Link>
                          ))}
                        </div>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <DangerZone id={record.id} />
        </aside>
      </div>
    </>
  );
}

function ReviewPanel({ record, onDone }: { record: VerificationDetail; onDone: (r: VerificationDetail) => void }) {
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (record.review) {
    return (
      <Card title="Manual review">
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
          <StatusBadge status={record.review.decision} />
          <span className="small muted">
            by <strong>{record.review.reviewer}</strong> · {formatDateTime(record.review.reviewed_at)}
          </span>
        </div>
        <p className="small subtle" style={{ marginTop: "0.5rem" }}>
          Previous status: {STATUS_LABEL[record.review.previous_status]}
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

  const needed = record.status === "manual_review";
  return (
    <Card title={needed ? "Your review is needed" : "Override decision"} className={needed ? "review-card" : ""}>
      <div className="form">
        <ErrorBanner error={error} />
        <label className="field">
          <span className="field-label">Reviewer notes</span>
          <textarea
            rows={3}
            value={notes}
            maxLength={2000}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="What did you check? Stored in the audit trail."
          />
        </label>
        <div className="actions actions-split">
          <button type="button" className="btn btn-danger-outline" disabled={busy} onClick={() => decide("rejected")}>
            Reject
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => decide("verified")}>
            Approve
          </button>
        </div>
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
    <Card title="Data erasure" className="danger-card">
      <ErrorBanner error={error} />
      <p className="muted small">Deletes the record, the extracted data, the face embedding and the stored images.</p>
      <button type="button" className="btn btn-danger-outline btn-small" style={{ marginTop: "0.75rem" }} onClick={erase}>
        Delete verification
      </button>
    </Card>
  );
}
