// End-user verification wizard:
//   1. consent  2. ID document photo  3. selfie photo  4. result
// Both photos can be uploaded or taken with the device camera. The result shows
// the user what was read from their ID, the document checks and a face-match
// strength (never the raw similarity score; see SubmissionDetails in the API).

import { type DragEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type {
  CheckSummary,
  DocumentFields,
  ProgressStep,
  SubmissionDetails,
  VerificationProgress,
  VerificationReceipt,
} from "../api/types";
import { FlowShell } from "../components/FlowShell";
import {
  CameraIcon,
  CheckIcon,
  ClipboardIcon,
  ClockIcon,
  CrossIcon,
  FaceIcon,
  IdCardIcon,
  LockIcon,
  QuestionIcon,
  ShieldIcon,
  SparkIcon,
  TextIcon,
  TrashIcon,
  UploadIcon,
} from "../components/icons";
import { Badge, Card, CheckMark, ErrorBanner } from "../components/ui";
import { type FacingMode, useCamera } from "../hooks/useCamera";
import { MATCH_STRENGTH, STATUS_TONE, STEP_TONE, type Tone, formatDate, formatMs, humanizeCode } from "../lib/format";

type Step = "consent" | "document" | "selfie" | "submitting" | "result";
/** What the API accepts; clipboard images are usually PNG. */
const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"];
const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);
/** Only suggest the keyboard shortcut where there is a keyboard and mouse. */
const HAS_KEYBOARD = typeof window !== "undefined" && window.matchMedia?.("(pointer: fine)").matches;

const STEPS: { key: Step; label: string; description: string }[] = [
  { key: "consent", label: "Consent", description: "How your data is used" },
  { key: "document", label: "ID document", description: "The front of your ID card" },
  { key: "selfie", label: "Selfie", description: "A clear photo of your face" },
  { key: "result", label: "Result", description: "Your verification outcome" },
];

export default function VerifyPage() {
  const [step, setStep] = useState<Step>("consent");
  const [documentBlob, setDocumentBlob] = useState<Blob | null>(null);
  const [selfieBlob, setSelfieBlob] = useState<Blob | null>(null);
  const [receipt, setReceipt] = useState<VerificationReceipt | null>(null);
  const [progress, setProgress] = useState<VerificationProgress | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Stops the progress polling when the page is left or the flow restarts.
  const polling = useRef<AbortController | null>(null);
  useEffect(() => () => polling.current?.abort(), []);

  const restart = () => {
    polling.current?.abort();
    setProgress(null);
    setStep("consent");
    setDocumentBlob(null);
    setSelfieBlob(null);
    setReceipt(null);
    setError(null);
  };

  const submit = async () => {
    if (!documentBlob || !selfieBlob) return;
    polling.current?.abort();
    const controller = new AbortController();
    polling.current = controller;
    setStep("submitting");
    setProgress(null);
    setError(null);
    try {
      // The server answers at once and runs the agents in the background; each finished
      // step appears below as soon as it is done.
      const accepted = await api.startVerification({ document: documentBlob, selfie: selfieBlob });
      const deadline = Date.now() + POLL_TIMEOUT_MS;
      for (;;) {
        const current = await api.getProgress(accepted.id, accepted.progress_token, controller.signal);
        setProgress(current);
        if (current.result) {
          await sleep(RESULT_PAUSE_MS, controller.signal); // let the last step land before the result replaces it
          setReceipt(current.result);
          setStep("result");
          return;
        }
        if (Date.now() > deadline) throw new Error("This is taking longer than usual. Please try again in a moment.");
        await sleep(POLL_INTERVAL_MS, controller.signal);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err);
      setStep("selfie");
    }
  };

  // Each step starts at the top of the page, which matters on phones.
  // (Block body: newer browsers return a Promise from scrollTo, and an effect must not return one.)
  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [step]);

  const activeIndex = STEPS.findIndex((s) => s.key === (step === "submitting" ? "selfie" : step));
  const done = step === "result";

  return (
    <FlowShell
      aside={<FlowAside activeIndex={activeIndex} done={done} />}
      progress={done ? 1 : (activeIndex + 0.5) / STEPS.length}
      progressLabel={`Step ${activeIndex + 1} of ${STEPS.length}`}
      wide={done}
    >
      <ErrorBanner error={error} />

      {step === "consent" && <ConsentStep onNext={() => setStep("document")} />}
      {step === "document" && (
        <PhotoStep
          index={2}
          title="Add a photo of your ID"
          intro="The front of your national ID card or the photo page of your passport."
          tips={["Card on a dark, plain surface", "All four corners visible", "No glare on the photo"]}
          uploadLabel="Drop your ID photo here"
          alt="Your ID document"
          facingMode="environment"
          guide="card"
          value={documentBlob}
          onChange={setDocumentBlob}
          onBack={() => setStep("consent")}
          nextLabel="Continue"
          onNext={() => setStep("selfie")}
        />
      )}
      {step === "selfie" && (
        <PhotoStep
          index={3}
          title="Take a selfie"
          intro="We compare it with the photo on your ID. Make sure your whole face is visible."
          tips={["Even, frontal light", "No sunglasses, mask or hat", "Only you in the picture"]}
          uploadLabel="Drop a photo of your face here"
          alt="Your selfie"
          facingMode="user"
          guide="face"
          mirrored
          value={selfieBlob}
          onChange={setSelfieBlob}
          onBack={() => setStep("document")}
          nextLabel="Submit for verification"
          onNext={submit}
        />
      )}
      {step === "submitting" && <SubmittingStep progress={progress} />}
      {step === "result" && receipt && <ResultStep receipt={receipt} onRestart={restart} />}
    </FlowShell>
  );
}

// ---------------------------------------------------------------------------
function FlowAside({ activeIndex, done }: { activeIndex: number; done: boolean }) {
  return (
    <>
      <div className="flow-aside-intro">
        <h2>Verify your identity</h2>
        <p>Takes about a minute. You need your ID card and a photo of your face.</p>
      </div>
      <ol className="vsteps" aria-label="Progress">
        {STEPS.map((s, i) => {
          const state = done || i < activeIndex ? "done" : i === activeIndex ? "current" : "todo";
          return (
            <li key={s.key} className={state} aria-current={state === "current" ? "step" : undefined}>
              <span className="vstep-dot" aria-hidden="true">
                {state === "done" ? <CheckIcon size={14} /> : i + 1}
              </span>
              <div>
                <div className="vstep-title">{s.label}</div>
                <div className="vstep-desc">{s.description}</div>
              </div>
            </li>
          );
        })}
      </ol>
      <div className="flow-aside-foot">
        <ul className="trust-list">
          <li>
            <LockIcon size={16} /> Photos are analysed on our servers
          </li>
          <li>
            <ShieldIcon size={16} /> Only three images are kept, for audit
          </li>
          <li>
            <TrashIcon size={16} /> Ask for deletion at any time
          </li>
        </ul>
        <span>
          Reviewer? <Link to="/admin/login">Sign in to the console</Link>
        </span>
      </div>
    </>
  );
}

function StepHead({ index, title, intro }: { index: number; title: string; intro: string }) {
  return (
    <div className="step-head">
      <span className="eyebrow">
        Step {index} of {STEPS.length}
      </span>
      <h1>{title}</h1>
      <p className="muted">{intro}</p>
    </div>
  );
}

// ---------------------------------------------------------------------------
function ConsentStep({ onNext }: { onNext: () => void }) {
  const [agreed, setAgreed] = useState(false);
  return (
    <>
      <StepHead index={1} title="Before you start" intro="We'll ask for two photos. Here's what happens with them." />
      <div className="need-grid">
        <div className="need-tile">
          <span className="icon-chip">
            <IdCardIcon size={22} />
          </span>
          <div>
            <strong>Your ID card</strong>
            <span className="muted">National ID or passport photo page</span>
          </div>
        </div>
        <div className="need-tile">
          <span className="icon-chip">
            <FaceIcon size={22} />
          </span>
          <div>
            <strong>A selfie</strong>
            <span className="muted">From your camera or an existing photo</span>
          </div>
        </div>
      </div>

      <ul className="info-list">
        <li>
          <SparkIcon size={18} />
          <span>
            AI models read your document, check that it is valid, confirm your selfie is a live photo and compare
            your face with the ID photo. As required by law, your name is also checked against official sanctions
            lists.
          </span>
        </li>
        <li>
          <LockIcon size={18} />
          <span>Only a cropped image of the document, its portrait and your selfie are kept, for audit purposes.</span>
        </li>
        <li>
          <TrashIcon size={18} />
          <span>You can ask for your data to be deleted at any time.</span>
        </li>
      </ul>

      <label className="consent-box">
        <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
        <span>I agree to the processing of my identity document and biometric data for identity verification.</span>
      </label>
      <div className="actions">
        <button type="button" className="btn btn-primary btn-large" disabled={!agreed} onClick={onNext}>
          Start verification
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
/** One photo, uploaded (click, drag and drop, or paste) or taken with the camera, with a preview. */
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
          Back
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

// Shown until the first progress response arrives (upload in flight).
const PLACEHOLDER_STEPS: ProgressStep[] = [
  "Reading and validating your ID",
  "Comparing your selfie with the ID photo",
  "Confirming the selfie is a live photo",
  "Running compliance checks",
  "Checking for fraud signals",
  "Making the decision",
].map((label, i) => ({ key: String(i), label, state: "pending", outcome: null, note: "" }));

const OUTCOME_ICON: Record<NonNullable<ProgressStep["outcome"]>, ReactNode> = {
  passed: <CheckIcon size={12} />,
  completed: <CheckIcon size={12} />,
  review: <span aria-hidden="true">!</span>,
  failed: <CrossIcon size={12} />,
};

const OUTCOME_TEXT: Record<NonNullable<ProgressStep["outcome"]>, string> = {
  passed: "Passed",
  completed: "Done",
  review: "Needs review",
  failed: "Failed",
};

/** Live progress: finished steps show their result, the running one an animated bar. */
function SubmittingStep({ progress }: { progress: VerificationProgress | null }) {
  const steps = progress?.steps ?? PLACEHOLDER_STEPS;
  const uploading = progress === null;
  const percent = progress?.percent ?? 0;
  return (
    <div className="processing" aria-live="polite" aria-busy="true">
      <div className="processing-head">
        <span className="spinner spinner-large" aria-hidden="true" />
        <div>
          <h1>Checking your identity</h1>
          <p className="muted">
            {uploading ? "Uploading your photos…" : "Results appear below as each check finishes."}
          </p>
        </div>
      </div>
      <div
        className="progress-track"
        role="progressbar"
        aria-label="Verification progress"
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

// ---------------------------------------------------------------------------
const RESULT_TITLE: Record<VerificationReceipt["status"], string> = {
  verified: "Identity verified",
  manual_review: "Additional review needed",
  rejected: "Verification unsuccessful",
  error: "Something went wrong",
  processing: "Still processing",
};

const NEXT_STEP: Partial<Record<VerificationReceipt["status"], string>> = {
  manual_review: "A member of our team will check your submission. You don't need to do anything else.",
  rejected: "Check that your document is valid and that the selfie shows you clearly, then try again.",
  error: "Please try again in a moment.",
};

const STATUS_ICON: Record<Tone, ReactNode> = {
  good: <CheckIcon size={26} />,
  warning: <ClockIcon size={26} />,
  critical: <CrossIcon size={26} />,
  serious: <QuestionIcon size={26} />,
  neutral: <ClockIcon size={26} />,
};

function ResultStep({ receipt, onRestart }: { receipt: VerificationReceipt; onRestart: () => void }) {
  const tone = STATUS_TONE[receipt.status];
  const details = receipt.details;
  return (
    <div className="result">
      <section className={`result-hero tone-hero-${tone}`}>
        <span className="result-icon">{STATUS_ICON[tone]}</span>
        <div className="result-text">
          <h2>{RESULT_TITLE[receipt.status]}</h2>
          <p className="muted">{NEXT_STEP[receipt.status] ?? receipt.message}</p>
        </div>
        {receipt.steps && (
          <ul className="step-chips">
            <li>
              <span>ID document</span>
              <Badge tone={STEP_TONE[receipt.steps.document]}>{stepWord(receipt.steps.document)}</Badge>
            </li>
            <li>
              <span>Face match</span>
              <Badge tone={STEP_TONE[receipt.steps.face_match]}>{stepWord(receipt.steps.face_match)}</Badge>
            </li>
          </ul>
        )}
      </section>

      {details && (
        <div className="result-grid">
          <DocumentPanel details={details} />
          <FacePanel details={details} />
          <ChecksPanel checks={details.checks} />
        </div>
      )}

      <footer className="result-footer">
        <span className="ref">
          Reference <code>{receipt.id}</code> · {formatMs(receipt.processing_ms)}
        </span>
        <button type="button" className="btn btn-secondary" onClick={onRestart}>
          Start a new verification
        </button>
      </footer>
    </div>
  );
}

function stepWord(outcome: "passed" | "failed" | "review"): string {
  return outcome === "review" ? "In review" : outcome === "passed" ? "Passed" : "Failed";
}

const FIELD_ROWS: { key: keyof DocumentFields; label: string; format?: (v: string) => string }[] = [
  { key: "full_name", label: "Full name" },
  { key: "id_number", label: "ID number" },
  { key: "date_of_birth", label: "Date of birth", format: formatDate },
  { key: "issue_date", label: "Issue date", format: formatDate },
  { key: "expiry_date", label: "Expiry date", format: formatDate },
  { key: "sex", label: "Sex" },
  { key: "nationality", label: "Nationality" },
  { key: "document_type", label: "Document type", format: humanizeCode },
];

function DocumentPanel({ details }: { details: SubmissionDetails }) {
  const found = FIELD_ROWS.filter((row) => details.fields[row.key]).length;
  return (
    <Card title="Read from your ID" actions={<span className="subtle">{found} of {FIELD_ROWS.length} fields</span>}>
      <Preview src={details.images.document} alt="Your ID card, straightened" className="doc-preview">
        {details.card_detected ? "Card detected and straightened" : "No card outline found · the full photo was read"}
      </Preview>

      <dl className="field-list">
        {FIELD_ROWS.map(({ key, label, format }) => {
          const value = details.fields[key];
          return (
            <div key={key}>
              <dt>{label}</dt>
              <dd className={value ? "" : "missing"}>{value ? (format ? format(value) : value) : "Not found"}</dd>
            </div>
          );
        })}
      </dl>

      <details className="ocr-details">
        <summary>
          <TextIcon size={16} /> Text recognised on your ID · {details.ocr_text.length} lines
        </summary>
        {details.ocr_text.length ? (
          <ol className="ocr-lines">
            {details.ocr_text.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ol>
        ) : (
          <p className="muted small" style={{ padding: "0.75rem 0.9rem" }}>
            No text could be read from the photo.
          </p>
        )}
      </details>
    </Card>
  );
}

function FacePanel({ details }: { details: SubmissionDetails }) {
  const strength = MATCH_STRENGTH[details.face_match];
  const linkIcon =
    strength.tone === "good" ? (
      <CheckIcon size={16} />
    ) : strength.tone === "critical" ? (
      <CrossIcon size={16} />
    ) : (
      <QuestionIcon size={16} />
    );
  return (
    <Card title="Face comparison">
      <div className="face-pair">
        <Preview src={details.images.document_face} alt="Photo on your ID" className="face-photo">
          Photo on your ID
        </Preview>
        <span className={`face-link tone-${strength.tone}`} aria-hidden="true">
          {linkIcon}
        </span>
        <Preview src={details.images.selfie} alt="Your selfie" className="face-photo">
          Your selfie
        </Preview>
      </div>

      <div className="strength">
        <div className="strength-head">
          <h3>{strength.label}</h3>
          <Badge tone={strength.tone}>{strength.tone === "good" ? "Same person" : strength.label}</Badge>
        </div>
        <div
          className={`strength-meter tone-meter-${strength.tone}`}
          role="meter"
          aria-label="Face match strength"
          aria-valuemin={0}
          aria-valuemax={4}
          aria-valuenow={strength.level}
          aria-valuetext={strength.label}
        >
          {[1, 2, 3, 4].map((n) => (
            <span key={n} className={n <= strength.level ? "on" : ""} />
          ))}
        </div>
        <p className="muted small">{strength.hint}</p>
      </div>

      <ul className="face-facts">
        <Fact ok={details.document_face_found}>Face detected on your ID</Fact>
        <Fact ok={details.selfie_face_found}>Face detected in your selfie</Fact>
      </ul>
    </Card>
  );
}

function Fact({ ok, children }: { ok: boolean; children: ReactNode }) {
  return (
    <li className={ok ? "fact-ok" : "fact-missing"}>
      {ok ? <CheckIcon size={16} /> : <CrossIcon size={16} />}
      <span>{children}</span>
      <span className="visually-hidden">{ok ? "yes" : "no"}</span>
    </li>
  );
}

function ChecksPanel({ checks }: { checks: CheckSummary[] }) {
  const passed = checks.filter((c) => c.passed === true).length;
  const failed = checks.filter((c) => c.passed === false).length;
  const skipped = checks.length - passed - failed;
  return (
    <Card
      className="checks-panel"
      title="Document checks"
      actions={
        <span className="subtle">
          {passed} passed{failed ? ` · ${failed} failed` : ""}
          {skipped ? ` · ${skipped} not applicable` : ""}
        </span>
      }
    >
      <ul className="check-grid">
        {checks.map((check) => (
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
  );
}

function Preview({ src, alt, className, children }: { src?: string; alt: string; className: string; children: ReactNode }) {
  return (
    <figure className={className}>
      {src ? <img src={src} alt={alt} /> : <div className="image-placeholder">Not available</div>}
      <figcaption>{children}</figcaption>
    </figure>
  );
}
