// New verification, inside the console:
//   1. ID document - OCR and the document checks run as soon as it is sent
//   2. OCR result  - what was read, shown with the next step
//   3. Face match  - a face image compared with the ID photo (can be skipped)
// then the case page opens, where the optional liveness and sanctions checks
// are offered as separate actions. Photos can be uploaded, pasted or taken
// with the device camera.

import { type DragEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../../api/client";
import type { DocumentFields, ProgressStep, VerificationDetail, VerificationProgress } from "../../api/types";
import { CameraIcon, CheckIcon, ClipboardIcon, CrossIcon, UploadIcon } from "../../components/icons";
import { AuthImage, Badge, Card, ErrorBanner, PageHeader, Spinner } from "../../components/ui";
import { type FacingMode, useCamera } from "../../hooks/useCamera";
import { formatDate } from "../../lib/format";

type Step = "document" | "reading" | "face" | "matching";

const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"];
const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);
/** Only suggest the keyboard shortcut where there is a keyboard and mouse. */
const HAS_KEYBOARD = typeof window !== "undefined" && window.matchMedia?.("(pointer: fine)").matches;

const STEPS = ["ID document", "OCR result", "Face match"];
const STEP_INDEX: Record<Step, number> = { document: 0, reading: 1, face: 2, matching: 2 };

const FIELDS: [keyof DocumentFields, string][] = [
  ["full_name", "Full name"],
  ["id_number", "ID number"],
  ["date_of_birth", "Date of birth"],
  ["expiry_date", "Expiry date"],
  ["issue_date", "Issue date"],
  ["nationality", "Nationality"],
];
const DATE_FIELDS = new Set<keyof DocumentFields>(["date_of_birth", "issue_date", "expiry_date"]);

/**
 * Also mounted at /admin/verifications/:id/face-match, to add the face image to
 * a case whose face match was skipped: the page then opens at the face step.
 */
export default function NewVerificationPage() {
  const navigate = useNavigate();
  const { id: existingId } = useParams();
  const [step, setStep] = useState<Step>(existingId ? "face" : "document");
  const [documentBlob, setDocumentBlob] = useState<Blob | null>(null);
  const [faceBlob, setFaceBlob] = useState<Blob | null>(null);
  const [progress, setProgress] = useState<VerificationProgress | null>(null);
  const [record, setRecord] = useState<VerificationDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Stops the progress polling when the page is left.
  const polling = useRef<AbortController | null>(null);
  useEffect(() => () => polling.current?.abort(), []);

  useEffect(() => {
    if (existingId) api.getVerification(existingId).then(setRecord).catch(setError);
  }, [existingId]);

  const openCase = (id: string) => navigate(`/admin/verifications/${id}`, { state: { fresh: true } });

  /** Step 1 -> 2: send the ID card alone; OCR and the document checks run in the background. */
  const readDocument = async () => {
    if (!documentBlob) return;
    polling.current?.abort();
    const controller = new AbortController();
    polling.current = controller;
    setStep("reading");
    setProgress(null);
    setError(null);
    try {
      const accepted = await api.startVerification({ document: documentBlob });
      const deadline = Date.now() + POLL_TIMEOUT_MS;
      for (;;) {
        const current = await api.getProgress(accepted.id, accepted.progress_token, controller.signal);
        setProgress(current);
        if (current.result) {
          await sleep(RESULT_PAUSE_MS, controller.signal); // let the last step land
          setRecord(await api.getVerification(accepted.id));
          setStep("face");
          return;
        }
        if (Date.now() > deadline) throw new Error("This is taking longer than usual. Please try again in a moment.");
        await sleep(POLL_INTERVAL_MS, controller.signal);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err);
      setStep("document");
    }
  };

  /** Step 3: compare the face image with the portrait read from the ID. */
  const matchFace = async () => {
    if (!record || !faceBlob) return;
    setStep("matching");
    setError(null);
    try {
      await api.runFaceMatchCheck(record.id, faceBlob);
      openCase(record.id);
    } catch (err) {
      setError(err);
      setStep("face");
    }
  };

  const activeIndex = STEP_INDEX[step];
  const portraitFound = Boolean(record?.face_match?.document_face_found || record?.document?.face_found);

  return (
    <>
      <PageHeader
        breadcrumbs={
          existingId
            ? [
                { label: "Verifications", to: "/admin/verifications" },
                { label: record?.document?.fields.full_name ?? "Case", to: `/admin/verifications/${existingId}` },
                { label: "Face match" },
              ]
            : [{ label: "Overview", to: "/admin" }, { label: "New verification" }]
        }
        title={existingId ? "Add a face image" : "New verification"}
        description="The ID card is read first. Then a face image is compared with the photo on the card. Liveness and sanctions checks are optional, on the case page."
      />
      <ol className="hstepper" aria-label="Progress">
        {STEPS.map((label, i) => {
          const state = i < activeIndex ? "done" : i === activeIndex ? "current" : "todo";
          return (
            <li key={label} className={state} aria-current={state === "current" ? "step" : undefined}>
              <span className="hstep-dot" aria-hidden="true">
                {state === "done" ? <CheckIcon size={13} /> : i + 1}
              </span>
              {label}
            </li>
          );
        })}
        <li className="todo optional">
          <span className="hstep-dot" aria-hidden="true">+</span>
          Liveness · Sanctions <span className="subtle">(optional)</span>
        </li>
      </ol>

      {step === "face" && record && <OcrResult record={record} />}

      <Card className="new-verification">
        <ErrorBanner error={error} />
        {step === "document" && (
          <PhotoStep
            index={1}
            title="ID document"
            intro="The front of a national ID card or the photo page of a passport. It is read as soon as you continue."
            tips={["Card on a dark, plain surface", "All four corners visible", "No glare on the photo"]}
            uploadLabel="Drop the ID photo here"
            alt="ID document"
            facingMode="environment"
            guide="card"
            value={documentBlob}
            onChange={setDocumentBlob}
            onBack={() => navigate("/admin")}
            backLabel="Cancel"
            nextLabel="Read document"
            onNext={readDocument}
          />
        )}
        {step === "reading" && <ReadingStep progress={progress} />}
        {step === "face" && !record && !error && <Spinner />}
        {step === "face" && record && !portraitFound && (
          <div className="step-head">
            <span className="eyebrow">Step 3 of 3</span>
            <h2>Face match not possible</h2>
            <p className="muted">
              No face was found on the ID photo, so there is nothing to compare a face image with. The case has been
              saved with the OCR result for a reviewer.
            </p>
            <div className="actions">
              <button type="button" className="btn btn-primary btn-large" onClick={() => openCase(record.id)}>
                Open the case
              </button>
            </div>
          </div>
        )}
        {step === "face" && record && portraitFound && (
          <PhotoStep
            index={3}
            title="Face image"
            intro="A clear, front-facing photo of the person. It is compared with the photo on the ID card."
            tips={["Even, frontal light", "No sunglasses, mask or hat", "Only one person in the picture"]}
            uploadLabel="Drop a photo of the face here"
            alt="Face image"
            facingMode="user"
            guide="face"
            mirrored
            value={faceBlob}
            onChange={setFaceBlob}
            onBack={() => openCase(record.id)}
            backLabel="Skip face match"
            nextLabel="Run face match"
            onNext={matchFace}
          />
        )}
        {step === "matching" && (
          <div className="processing" aria-live="polite" aria-busy="true">
            <div className="processing-head">
              <span className="spinner spinner-large" aria-hidden="true" />
              <div>
                <h2>Comparing the face with the ID photo</h2>
                <p className="muted">The case opens when the face match and the updated decision are ready.</p>
              </div>
            </div>
            <div className="progress-track" aria-hidden="true">
              <div className="progress-fill indeterminate" />
            </div>
          </div>
        )}
      </Card>
    </>
  );
}

/** What OCR read from the card, shown above the face step. */
function OcrResult({ record }: { record: VerificationDetail }) {
  const document = record.document;
  if (!document) return null;
  const passed = document.checks.filter((c) => c.passed).length;
  const failed = document.checks.filter((c) => c.passed === false);
  return (
    <Card
      title="OCR result"
      actions={
        <Badge tone={document.passed ? "good" : failed.length ? "warning" : "neutral"}>
          {passed} of {document.checks.length} document checks passed
        </Badge>
      }
    >
      <div className="ocr-result">
        <AuthImage url={record.images.document} alt="ID document, straightened" />
        <div>
          <dl className="field-list">
            {FIELDS.map(([key, label]) => {
              const value = document.fields[key];
              return (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd className={value ? "" : "missing"}>
                    {value ? (DATE_FIELDS.has(key) ? formatDate(String(value)) : String(value)) : "Not found"}
                  </dd>
                </div>
              );
            })}
          </dl>
          {failed.length > 0 && (
            <ul className="ocr-warnings">
              {failed.map((c) => (
                <li key={c.code}>
                  <CrossIcon size={12} /> {c.label}
                  {c.detail && <span className="subtle"> · {c.detail}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  );
}

function StepHead({ index, title, intro }: { index: number; title: string; intro: string }) {
  return (
    <div className="step-head">
      <span className="eyebrow">Step {index} of 3</span>
      <h2>{title}</h2>
      <p className="muted">{intro}</p>
    </div>
  );
}

// ---------------------------------------------------------------------------
function PhotoStep({
  index,
  title,
  intro,
  tips,
  uploadLabel,
  alt,
  facingMode,
  guide,
  mirrored = false,
  value,
  onChange,
  onBack,
  backLabel = "Back",
  nextLabel,
  onNext,
}: {
  index: number;
  title: string;
  intro: string;
  tips: string[];
  uploadLabel: string;
  alt: string;
  facingMode: FacingMode;
  guide: "card" | "face";
  mirrored?: boolean;
  value: Blob | null;
  onChange: (blob: Blob | null) => void;
  onBack: () => void;
  backLabel?: string;
  nextLabel: string;
  onNext: () => void;
}) {
  const [mode, setMode] = useState<"upload" | "camera">("upload");
  const [preview, setPreview] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [pasteError, setPasteError] = useState<string | null>(null);
  const camera = useCamera();

  /** Validates a pasted image before using it, so a bad paste explains itself here instead of failing at submit. */
  const acceptPasted = (blob: Blob | null | undefined) => {
    if (!blob) {
      setPasteError("There's no image on the clipboard. Copy a photo or screenshot, then paste again.");
    } else if (!ACCEPTED_TYPES.includes(blob.type)) {
      setPasteError("That image format isn't supported. Paste a JPEG, PNG or WebP image.");
    } else {
      setPasteError(null);
      onChange(blob);
    }
  };

  // Ctrl+V / Cmd+V anywhere on the step. Each step has its own listener, removed when the step unmounts.
  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      const items = Array.from(event.clipboardData?.items ?? []);
      if (!items.some((item) => item.kind === "file")) {
        setPasteError("There's no image on the clipboard. Copy a photo or screenshot, then paste again.");
        return;
      }
      event.preventDefault();
      const image = items.find((item) => item.kind === "file" && item.type.startsWith("image/"));
      acceptPasted(image ? image.getAsFile() : null);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  });

  // The Paste button reads the clipboard directly: the only way to paste on phones and tablets.
  const pasteFromClipboard = async () => {
    const shortcut = IS_MAC ? "⌘V" : "Ctrl+V";
    if (!navigator.clipboard?.read) {
      setPasteError(`This browser can't read the clipboard from a button. Press ${shortcut} to paste instead.`);
      return;
    }
    try {
      for (const item of await navigator.clipboard.read()) {
        const type = item.types.find((t) => t.startsWith("image/"));
        if (type) return acceptPasted(await item.getType(type));
      }
      acceptPasted(null);
    } catch {
      setPasteError(`The browser blocked clipboard access. Press ${shortcut} to paste instead.`);
    }
  };

  useEffect(() => {
    if (value) setPasteError(null);
  }, [value]);

  useEffect(() => {
    if (!value) return setPreview(null);
    const url = URL.createObjectURL(value);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [value]);

  // The camera runs only while it is needed: camera mode, and no photo taken yet.
  useEffect(() => {
    if (mode === "camera" && !value) void camera.start(facingMode);
    else camera.stop();
  }, [mode, value, facingMode]);

  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file && file.type.startsWith("image/")) onChange(file);
  };

  return (
    <>
      <StepHead index={index} title={title} intro={intro} />

      {!preview && (
        <div className="source-bar">
          <div className="segmented" role="tablist" aria-label="Photo source">
            <button type="button" role="tab" aria-selected={mode === "upload"} onClick={() => setMode("upload")}>
              <UploadIcon size={16} /> Upload
            </button>
            <button type="button" role="tab" aria-selected={mode === "camera"} onClick={() => setMode("camera")}>
              <CameraIcon size={16} /> Use camera
            </button>
          </div>
          <div className="source-extra">
            <span className="subtle small">JPEG, PNG or WebP · up to 8 MB</span>
            <button type="button" className="btn btn-secondary btn-small" onClick={pasteFromClipboard}>
              <ClipboardIcon size={16} /> Paste image
            </button>
          </div>
        </div>
      )}
      {pasteError && <ErrorBanner error={pasteError} />}

      {preview ? (
        <div className="capture-preview">
          <img src={preview} alt={alt} />
          <div className="preview-bar">
            <span className="ok-text">
              <CheckIcon size={16} /> Photo added
            </span>
            <button type="button" className="btn btn-secondary btn-small" onClick={() => onChange(null)}>
              Replace photo
            </button>
          </div>
        </div>
      ) : mode === "upload" ? (
        <label
          className={`dropzone${dragging ? " dragging" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            onChange={(e) => {
              if (e.target.files?.[0]) onChange(e.target.files[0]);
              e.target.value = ""; // so choosing the same file again still fires
            }}
          />
          <span className="dropzone-icon">
            <UploadIcon size={22} />
          </span>
          <strong>{uploadLabel}</strong>
          <span className="muted small">
            or <span className="dropzone-link">browse your files</span>
            {HAS_KEYBOARD && (
              <>
                {" "}
                · paste with <kbd>{IS_MAC ? "⌘" : "Ctrl"}</kbd> <kbd>V</kbd>
              </>
            )}
          </span>
        </label>
      ) : (
        <div className="camera-box">
          <div className="camera-frame">
            <video ref={camera.videoRef} playsInline muted className={`camera-video${mirrored ? " mirrored" : ""}`} />
            <div className={`camera-guide guide-${guide}`} aria-hidden="true" />
            {!camera.active && !camera.error && <span className="camera-status">Starting camera…</span>}
          </div>
          {camera.error && <ErrorBanner error={camera.error} />}
          <button
            type="button"
            className="btn btn-primary"
            disabled={!camera.active}
            onClick={async () => onChange(await camera.capture())}
          >
            <CameraIcon size={18} /> Take photo
          </button>
        </div>
      )}

      <ul className="tip-row" aria-label="Tips">
        {tips.map((tip) => (
          <li key={tip}>
            <CheckIcon size={15} />
            {tip}
          </li>
        ))}
      </ul>

      <div className="actions actions-split">
        <button type="button" className="btn btn-secondary btn-large" onClick={onBack}>
          {backLabel}
        </button>
        <button type="button" className="btn btn-primary btn-large" disabled={!value} onClick={onNext}>
          {nextLabel}
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
const POLL_INTERVAL_MS = 350;
const POLL_TIMEOUT_MS = 120_000;
const RESULT_PAUSE_MS = 700;

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    });
  });
}

// The steps of the document run shown here. The face step comes next, on its own,
// and the decision is made again after it, so neither is shown in this view.
const SHOWN_STEPS = ["document_agent", "fraud_agent"];
// Shown until the first progress response arrives (upload in flight).
const PLACEHOLDER_STEPS: ProgressStep[] = ["Reading and validating the ID document", "Checking for fraud signals"].map((label, i) => ({ key: String(i), label, state: "pending", outcome: null, note: "" }));

const OUTCOME_ICON: Record<NonNullable<ProgressStep["outcome"]>, ReactNode> = {
  passed: <CheckIcon size={12} />,
  completed: <CheckIcon size={12} />,
  review: <span aria-hidden="true">!</span>,
  failed: <CrossIcon size={12} />,
  skipped: <span aria-hidden="true">–</span>,
};

const OUTCOME_TEXT: Record<NonNullable<ProgressStep["outcome"]>, string> = {
  passed: "Passed",
  completed: "Done",
  review: "Needs review",
  failed: "Failed",
  skipped: "Skipped",
};

/** Live progress of the document run: finished steps show their result, the running one an animated bar. */
function ReadingStep({ progress }: { progress: VerificationProgress | null }) {
  const steps = progress ? progress.steps.filter((s) => SHOWN_STEPS.includes(s.key)) : PLACEHOLDER_STEPS;
  const uploading = progress === null;
  const percent = Math.round((100 * steps.filter((s) => s.state === "done").length) / steps.length);
  return (
    <div className="processing" aria-live="polite" aria-busy="true">
      <div className="processing-head">
        <span className="spinner spinner-large" aria-hidden="true" />
        <div>
          <h2>Reading the ID document</h2>
          <p className="muted">
            {uploading ? "Uploading the photo…" : "OCR and the document checks are running. The face image is asked for next."}
          </p>
        </div>
      </div>
      <div
        className="progress-track"
        role="progressbar"
        aria-label="Document reading progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div className={`progress-fill${uploading ? " indeterminate" : ""}`} style={{ width: uploading ? undefined : `${Math.max(percent, 4)}%` }} />
      </div>
      <ol className="pipeline">
        {steps.map((s) => {
          const outcome = s.state === "done" ? (s.outcome ?? "completed") : null;
          return (
            <li key={s.key} className={`${s.state === "running" ? "current" : s.state}${outcome ? ` outcome-${outcome}` : ""}`}>
              <span className="pipeline-dot" aria-hidden="true">
                {outcome ? OUTCOME_ICON[outcome] : null}
              </span>
              <div className="pipeline-body">
                <div className="pipeline-label">
                  <span>{s.label}</span>
                  {outcome && <span className="pipeline-outcome">{OUTCOME_TEXT[outcome]}</span>}
                  {s.state === "running" && <span className="pipeline-outcome">In progress</span>}
                </div>
                {outcome && s.note && <div className="pipeline-note">{s.note}</div>}
                {s.state === "running" && (
                  <div className="step-bar" aria-hidden="true">
                    <span />
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
