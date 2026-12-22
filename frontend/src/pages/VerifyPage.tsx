// End-user verification wizard:
//   1. consent  2. ID document photo  3. selfie photo  4. result
// Both photos can be uploaded or taken with the device camera.

import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { VerificationReceipt } from "../api/types";
import { Badge, Card, ErrorBanner, Spinner, StatusBadge } from "../components/ui";
import { type FacingMode, useCamera } from "../hooks/useCamera";
import { STATUS_TONE, STEP_TONE, formatMs } from "../lib/format";

type Step = "consent" | "document" | "selfie" | "submitting" | "result";
const STEPS: { key: Step; label: string }[] = [
  { key: "consent", label: "Consent" },
  { key: "document", label: "ID document" },
  { key: "selfie", label: "Selfie" },
  { key: "result", label: "Result" },
];

export default function VerifyPage() {
  const [step, setStep] = useState<Step>("consent");
  const [documentBlob, setDocumentBlob] = useState<Blob | null>(null);
  const [selfieBlob, setSelfieBlob] = useState<Blob | null>(null);
  const [receipt, setReceipt] = useState<VerificationReceipt | null>(null);
  const [error, setError] = useState<unknown>(null);

  const restart = () => {
    setStep("consent");
    setDocumentBlob(null);
    setSelfieBlob(null);
    setReceipt(null);
    setError(null);
  };

  const submit = async () => {
    if (!documentBlob || !selfieBlob) return;
    setStep("submitting");
    setError(null);
    try {
      setReceipt(await api.submitVerification({ document: documentBlob, selfie: selfieBlob }));
      setStep("result");
    } catch (err) {
      setError(err);
      setStep("selfie");
    }
  };

  const activeIndex = STEPS.findIndex((s) => s.key === (step === "submitting" ? "selfie" : step));

  return (
    <div className="verify-page">
      <div className="page-intro">
        <h1>Verify your identity</h1>
        <p className="muted">Takes about a minute. You need your ID card and a photo of your face.</p>
      </div>

      <ol className="stepper" aria-label="Progress">
        {STEPS.map((s, i) => (
          <li key={s.key} className={i < activeIndex ? "done" : i === activeIndex ? "current" : ""}>
            <span className="stepper-dot" aria-hidden="true">
              {i < activeIndex ? "✓" : i + 1}
            </span>
            <span>{s.label}</span>
          </li>
        ))}
      </ol>

      <ErrorBanner error={error} />

      {step === "consent" && <ConsentStep onNext={() => setStep("document")} />}
      {step === "document" && (
        <PhotoStep
          title="Photograph your ID card"
          hint="Place the card on a dark, plain surface. Make sure all four corners are visible, the text is sharp and there is no glare."
          uploadLabel="Choose a photo of your ID"
          alt="Your ID document"
          facingMode="environment"
          guideClass="card-guide"
          value={documentBlob}
          onChange={setDocumentBlob}
          onBack={() => setStep("consent")}
          nextLabel="Continue"
          onNext={() => setStep("selfie")}
        />
      )}
      {step === "selfie" && (
        <PhotoStep
          title="Take a selfie"
          hint="Face the camera in good light, with nothing covering your face (no sunglasses, mask or hat). Only you should be in the picture."
          uploadLabel="Choose a photo of your face"
          alt="Your selfie"
          facingMode="user"
          guideClass="face-guide"
          mirrored
          value={selfieBlob}
          onChange={setSelfieBlob}
          onBack={() => setStep("document")}
          nextLabel="Submit verification"
          onNext={submit}
        />
      )}
      {step === "submitting" && (
        <Card>
          <Spinner label="Our AI agents are reading your document and comparing your face with the ID photo" />
        </Card>
      )}
      {step === "result" && receipt && <ResultStep receipt={receipt} onRestart={restart} />}
    </div>
  );
}

// ---------------------------------------------------------------------------
function ConsentStep({ onNext }: { onNext: () => void }) {
  const [agreed, setAgreed] = useState(false);
  return (
    <Card title="Before you start">
      <ul className="bullets">
        <li>We will ask for a photo of your ID card and a selfie.</li>
        <li>AI models read your document, check that it is valid and compare your face with the ID photo.</li>
        <li>Only a cropped document image, its portrait and your selfie are stored, for audit purposes.</li>
        <li>You can ask for your data to be deleted at any time.</li>
      </ul>
      <label className="checkbox">
        <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />I agree to the
        processing of my identity document and biometric data for identity verification.
      </label>
      <div className="actions">
        <button type="button" className="btn btn-primary" disabled={!agreed} onClick={onNext}>
          Start verification
        </button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
/** One photo, uploaded or taken with the camera, with a preview and Retake. */
function PhotoStep({
  title,
  hint,
  uploadLabel,
  alt,
  facingMode,
  guideClass,
  mirrored = false,
  value,
  onChange,
  onBack,
  nextLabel,
  onNext,
}: {
  title: string;
  hint: string;
  uploadLabel: string;
  alt: string;
  facingMode: FacingMode;
  guideClass: string;
  mirrored?: boolean;
  value: Blob | null;
  onChange: (blob: Blob | null) => void;
  onBack: () => void;
  nextLabel: string;
  onNext: () => void;
}) {
  const [mode, setMode] = useState<"upload" | "camera">("upload");
  const [preview, setPreview] = useState<string | null>(null);
  const camera = useCamera();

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

  return (
    <Card
      title={title}
      actions={
        <div className="segmented" role="tablist">
          <button type="button" role="tab" aria-selected={mode === "upload"} onClick={() => setMode("upload")}>
            Upload
          </button>
          <button type="button" role="tab" aria-selected={mode === "camera"} onClick={() => setMode("camera")}>
            Use camera
          </button>
        </div>
      }
    >
      <p className="muted">{hint}</p>

      {preview ? (
        <div className="capture-preview">
          <img src={preview} alt={alt} />
          <button type="button" className="btn btn-ghost" onClick={() => onChange(null)}>
            Retake
          </button>
        </div>
      ) : mode === "upload" ? (
        <label className="dropzone">
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            onChange={(e) => e.target.files?.[0] && onChange(e.target.files[0])}
          />
          <strong>{uploadLabel}</strong>
          <span className="muted">JPEG, PNG or WebP, up to 8 MB</span>
        </label>
      ) : (
        <div className="camera-box">
          <video
            ref={camera.videoRef}
            playsInline
            muted
            className={`camera-video ${guideClass}${mirrored ? " mirrored" : ""}`}
          />
          {camera.error && <ErrorBanner error={camera.error} />}
          <button
            type="button"
            className="btn btn-primary"
            disabled={!camera.active}
            onClick={async () => onChange(await camera.capture())}
          >
            Capture
          </button>
        </div>
      )}

      <div className="actions">
        <button type="button" className="btn btn-ghost" onClick={onBack}>
          Back
        </button>
        <button type="button" className="btn btn-primary" disabled={!value} onClick={onNext}>
          {nextLabel}
        </button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
function ResultStep({ receipt, onRestart }: { receipt: VerificationReceipt; onRestart: () => void }) {
  const steps = receipt.steps;
  return (
    <Card className={`result-card tone-border-${STATUS_TONE[receipt.status]}`}>
      <div className="result-head">
        <StatusBadge status={receipt.status} />
        <h2>{receipt.message}</h2>
      </div>
      {steps && (
        <ul className="step-results">
          {(
            [
              ["ID document", steps.document],
              ["Face match", steps.face_match],
            ] as const
          ).map(([label, outcome]) => (
            <li key={label}>
              <span>{label}</span>
              <Badge tone={STEP_TONE[outcome]}>{outcome === "review" ? "Under review" : outcome}</Badge>
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">
        Reference <code>{receipt.id}</code> · processed in {formatMs(receipt.processing_ms)}
      </p>
      <div className="actions">
        <button type="button" className="btn btn-ghost" onClick={onRestart}>
          Start a new verification
        </button>
      </div>
    </Card>
  );
}
