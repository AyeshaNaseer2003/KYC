// The two optional checks offered on a case once OCR and the face match are done.
// Each runs on its own, shows a progress bar while it runs and its result after;
// the case decision is re-evaluated by the backend and returned with the result.

import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../api/client";
import type { ComponentHealth, LivenessResult, ScreeningResult, VerificationDetail } from "../../api/types";
import { CameraIcon, FaceIcon, IdCardIcon, ShieldIcon } from "../../components/icons";
import { Badge, Card, ErrorBanner } from "../../components/ui";
import { useCamera } from "../../hooks/useCamera";
import { formatDateTime, formatPercent } from "../../lib/format";

type CheckProps = {
  record: VerificationDetail;
  component: ComponentHealth | undefined;
  onUpdated: (record: VerificationDetail) => void;
};

/** Why a check cannot be started now, or null when it can. */
function blockedReason(record: VerificationDetail, component: ComponentHealth | undefined): string | null {
  if (component && !component.available) return component.detail || "Not available on this server";
  if (record.status === "processing") return "Available once the verification has finished";
  if (!record.decision) return "This verification has no result to add a check to";
  if (record.review) return "The case has been reviewed; checks must run before the manual review";
  return null;
}

function Running({ label }: { label: string }) {
  return (
    <div className="check-running" role="status">
      <div className="check-running-label">
        <span>{label}</span>
        <span className="pipeline-outcome">In progress</span>
      </div>
      <div className="step-bar" aria-hidden="true">
        <span />
      </div>
    </div>
  );
}

function CheckCard({
  title,
  icon,
  badge,
  children,
}: {
  title: string;
  icon: ReactNode;
  badge: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card
      className="optional-check"
      title={
        <span className="optional-check-title">
          <span className="icon-chip small">{icon}</span>
          {title}
        </span>
      }
      actions={badge}
    >
      {children}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Face match (only offered when the case was created without a face image)
// ---------------------------------------------------------------------------
export function FaceMatchCheck({ record, component }: Omit<CheckProps, "onUpdated">) {
  const portrait = Boolean(record.face_match?.document_face_found || record.document?.face_found);
  const blocked =
    blockedReason(record, component) ?? (portrait ? null : "No face was found on the ID photo to compare with");
  return (
    <CheckCard title="Face match" icon={<IdCardIcon size={18} />} badge={<Badge tone="neutral">Skipped</Badge>}>
      <p className="muted small">
        No face image was given, so only the ID card was checked and the case waits for a reviewer. Add a photo of the
        person to compare it with the photo on the ID; a match can verify the case automatically.
      </p>
      <div className="optional-check-actions">
        {blocked ? (
          <>
            <button type="button" className="btn btn-primary" disabled>
              <CameraIcon size={16} /> Add face image
            </button>
            <span className="field-hint">{blocked}</span>
          </>
        ) : (
          <Link to={`/admin/verifications/${record.id}/face-match`} className="btn btn-primary">
            <CameraIcon size={16} /> Add face image
          </Link>
        )}
      </div>
    </CheckCard>
  );
}

// ---------------------------------------------------------------------------
// Liveness
// ---------------------------------------------------------------------------
const FRAME_COUNT = 3;
const FRAME_GAP_MS = 250;

export function LivenessCheck({ record, component, onUpdated }: CheckProps) {
  const [phase, setPhase] = useState<"idle" | "camera" | "capturing" | "running">("idle");
  const [error, setError] = useState<unknown>(null);
  const camera = useCamera();
  const result = record.liveness ?? null;
  const blocked = blockedReason(record, component);

  useEffect(() => {
    if (phase === "camera") void camera.start("user");
    if (phase === "idle") camera.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase]);

  const capture = async () => {
    setError(null);
    setPhase("capturing");
    try {
      // A few frames a moment apart: the backend uses the median score, so one blurred frame does not decide.
      const frames: Blob[] = [];
      for (let i = 0; i < FRAME_COUNT; i++) {
        if (i) await new Promise((r) => window.setTimeout(r, FRAME_GAP_MS));
        frames.push(await camera.capture());
      }
      camera.stop();
      setPhase("running");
      onUpdated(await api.runLivenessCheck(record.id, frames));
      setPhase("idle");
    } catch (err) {
      setError(err);
      setPhase("idle");
    }
  };

  const badge = result ? livenessBadge(result) : <Badge tone="neutral">Not run</Badge>;
  return (
    <CheckCard title="Liveness check" icon={<FaceIcon size={18} />} badge={badge}>
      <ErrorBanner error={error ?? camera.error} />
      {phase === "idle" && (
        <>
          {result ? (
            <LivenessResultView result={result} />
          ) : (
            <p className="muted small">
              Confirms a real person is in front of the camera right now - not a printed photo or a screen - and that
              it is the same person as the {record.face_match?.selfie_face_found ? "verified face image" : "photo on the ID"}. Takes a few seconds, no gestures needed.
            </p>
          )}
          <div className="optional-check-actions">
            <button
              type="button"
              className={`btn ${result ? "btn-secondary" : "btn-primary"}`}
              disabled={!!blocked}
              onClick={() => setPhase("camera")}
            >
              <CameraIcon size={16} /> {result ? "Run again" : "Start liveness check"}
            </button>
            {blocked && <span className="field-hint">{blocked}</span>}
          </div>
        </>
      )}
      {(phase === "camera" || phase === "capturing") && (
        <div className="liveness-camera">
          <div className="camera-frame">
            <video ref={camera.videoRef} playsInline muted className="camera-video mirrored" />
            <div className="camera-guide guide-face" aria-hidden="true" />
          </div>
          <p className="small muted">Face the camera in even light, with the whole face inside the oval.</p>
          <div className="optional-check-actions">
            <button type="button" className="btn btn-secondary" disabled={phase === "capturing"} onClick={() => setPhase("idle")}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!camera.active || phase === "capturing"}
              onClick={capture}
            >
              <CameraIcon size={16} /> {phase === "capturing" ? "Capturing…" : "Capture"}
            </button>
          </div>
        </div>
      )}
      {phase === "running" && <Running label="Analysing the live frames" />}
    </CheckCard>
  );
}

function livenessBadge(result: LivenessResult) {
  if (result.same_person === false) return <Badge tone="critical">Different person</Badge>;
  if (result.passed === false) return <Badge tone="critical">Possible spoof</Badge>;
  if (result.passed === true && result.same_person !== true && result.face_similarity !== null)
    return <Badge tone="warning">Identity unconfirmed</Badge>;
  if (result.passed === true) return <Badge tone="good">Live</Badge>;
  return <Badge tone="neutral">Not evaluated</Badge>;
}

function LivenessResultView({ result }: { result: LivenessResult }) {
  return (
    <div className="check-result">
      <dl className="kv">
        <dt>Live probability</dt>
        <dd>
          {result.score !== null ? formatPercent(result.score) : "—"}
          {result.threshold !== null && <span className="subtle"> · threshold {formatPercent(result.threshold)}</span>}
        </dd>
        <dt>Same person as selfie</dt>
        <dd>
          {result.same_person === true ? "Yes" : result.same_person === false ? "No" : "Not confirmed"}
          {result.face_similarity !== null && (
            <span className="subtle"> · similarity {result.face_similarity.toFixed(2)}</span>
          )}
        </dd>
        <dt>Frames analysed</dt>
        <dd>
          {result.frames_evaluated} · {result.model}
        </dd>
        {result.checked_at && (
          <>
            <dt>Checked</dt>
            <dd>{formatDateTime(result.checked_at)}</dd>
          </>
        )}
      </dl>
      <p className="small muted">{result.detail}</p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sanctions screening
// ---------------------------------------------------------------------------
const SCREENING_BADGE: Record<ScreeningResult["status"], [tone: "good" | "critical" | "warning" | "neutral", label: string]> = {
  clear: ["good", "No match"],
  potential_match: ["critical", "Potential match"],
  not_screened: ["neutral", "Not screened"],
  error: ["warning", "Check failed"],
};

const CATEGORY_LABEL = { sanctions: "Sanctions", pep: "PEP", watchlist: "Watchlist" } as const;

export function ScreeningCheck({ record, component, onUpdated }: CheckProps) {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const result = record.screening ?? null;
  const name = record.document?.fields.full_name;
  const blocked = blockedReason(record, component) ?? (name ? null : "No name was read from the document");
  const lists = component?.detail?.split(": ")[1];

  const run = async () => {
    setError(null);
    setRunning(true);
    try {
      onUpdated(await api.runScreeningCheck(record.id));
    } catch (err) {
      setError(err);
    } finally {
      setRunning(false);
    }
  };

  const [tone, label] = result ? SCREENING_BADGE[result.status] : (["neutral", "Not run"] as const);
  return (
    <CheckCard title="Sanctions check" icon={<ShieldIcon size={18} />} badge={<Badge tone={tone}>{label}</Badge>}>
      <ErrorBanner error={error} />
      {running ? (
        <Running label={`Screening ${name ?? "the applicant"} against ${lists ?? "the sanctions lists"}`} />
      ) : (
        <>
          {result ? (
            <ScreeningResultView result={result} />
          ) : (
            <p className="muted small">
              Checks the name and date of birth read from the ID against official sanctions lists
              {lists ? ` (${lists})` : ""}. A similar name is a lead for review, never an automatic rejection.
            </p>
          )}
          <div className="optional-check-actions">
            <button
              type="button"
              className={`btn ${result ? "btn-secondary" : "btn-primary"}`}
              disabled={!!blocked}
              onClick={run}
            >
              <ShieldIcon size={16} /> {result ? "Run again" : "Run sanctions check"}
            </button>
            {blocked && <span className="field-hint">{blocked}</span>}
          </div>
        </>
      )}
    </CheckCard>
  );
}

function ScreeningResultView({ result }: { result: ScreeningResult }) {
  return (
    <div className="check-result">
      <dl className="kv">
        <dt>Screened</dt>
        <dd>{result.screened_name ?? "—"}</dd>
        <dt>Lists</dt>
        <dd>{result.lists.join(" · ") || result.provider}</dd>
        {result.checked_at && (
          <>
            <dt>Checked</dt>
            <dd>{formatDateTime(result.checked_at)}</dd>
          </>
        )}
      </dl>
      <p className="small muted">{result.detail}</p>
      {result.matches.length > 0 && (
        <>
          <table className="table compact">
            <thead>
              <tr>
                <th scope="col">Listed name</th>
                <th scope="col">List</th>
                <th scope="col">Date of birth</th>
                <th scope="col" className="num">
                  Name match
                </th>
              </tr>
            </thead>
            <tbody>
              {result.matches.map((m) => (
                <tr key={m.entry_id}>
                  <td>
                    {m.url ? (
                      <a href={m.url} target="_blank" rel="noreferrer noopener">
                        {m.listed_name}
                      </a>
                    ) : (
                      m.listed_name
                    )}
                    {m.programs.length > 0 && <div className="subtle small">{m.programs.join(", ")}</div>}
                  </td>
                  <td>
                    <Badge tone={m.category === "pep" ? "warning" : "critical"}>{CATEGORY_LABEL[m.category]}</Badge>{" "}
                    <span className="small">{m.list_name}</span>
                  </td>
                  <td className="small">
                    {m.birth_dates.join("; ") || "Not listed"}
                    <div className="subtle">
                      {m.birth_date_match === true ? "Matches the document" : m.birth_date_match === null ? "Not compared" : ""}
                    </div>
                  </td>
                  <td className="num">{formatPercent(m.score)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="small muted">
            Confirm with the date of birth, nationality and the list entry before approving or rejecting.
          </p>
        </>
      )}
    </div>
  );
}
