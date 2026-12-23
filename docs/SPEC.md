# KYC Sentinel: specification

| | |
|---|---|
| Version | 1.0 (MVP) |
| Status | Implemented; every requirement below is covered by tests (see [TRACE.md](TRACE.md)) |
| Scope | Identity verification from an ID-card photo and a live selfie, fraud detection, reviewer back office, partner API |

## 1. Problem

Businesses that onboard customers remotely (banks, fintechs, telecoms, marketplaces, healthcare portals) must confirm that the person is who they claim to be. Manual checks are slow and inconsistent. Fraudsters use three main attacks:

- **stolen IDs**: someone else's genuine card,
- **presentation attacks**: a printed photo or a video replayed on a screen instead of a live face (not addressed by this MVP, see §6),
- **synthetic identities**: one face used across many ID numbers.

The goal is to decide automatically on the clear cases and route only the ambiguous ones to a human, with the evidence and the reasoning attached.

## 2. Actors

| Actor | Description | Authentication |
|---|---|---|
| **End user** | Completes verification in the browser | None (anonymous). Rate-limited per IP address. |
| **Partner system** | A bank or app backend that calls the API | `X-API-Key` |
| **Reviewer (admin)** | Works the manual-review queue | Username and password, exchanged for a JWT |
| **Operator** | Deploys and configures the service | Environment variables |

## 3. Main flow

1. The user photographs the front of their ID, or uploads or pastes a photo of it.
2. The user takes a selfie with the front camera, or uploads or pastes one.
3. The client submits the document image and the selfie.
4. The agents analyse the submission and the server stores the result.
5. The submitter gets the response: anonymous users receive a receipt with what was read from their ID, the document checks and a face-match strength; API-key clients receive the full result.
6. Submissions in `manual_review` appear in the dashboard. A reviewer approves or rejects them, with notes.

## 4. Functional requirements

Each requirement has acceptance criteria (AC). The traceability matrix in [TRACE.md](TRACE.md) links every AC to code and tests.

### FR-01 Submission intake
The system accepts one document image and one selfie image as multipart upload.
- AC1: JPEG, PNG and WebP images are decoded. Images that are empty, corrupt or smaller than 120 px are refused with `422 invalid_upload`.
- AC2: A file larger than `MAX_UPLOAD_MB` (8 MB by default), or a missing document or selfie, is refused with `422`.
- AC3: A valid submission returns `201` with a verification id and a final status.

### FR-02 ID card detection
The system locates the card in the photo and rectifies it to a standard ID-1 aspect ratio (85.6 × 54 mm, 1.586).
- AC1: A rotated or perspective-distorted card is found and warped to a 1000 × 631 image.
- AC2: If no card outline is found, the system analyses the full frame and reports `card_detected = false`, without failing.
- AC3: A YOLO model is used when installed; otherwise OpenCV contour detection.

### FR-03 OCR and field extraction
The system reads the full name, ID number, date of birth, expiry date, issue date, nationality, sex and document type.
- AC1: Values are matched to their labels by layout: the value sits to the right of its label, or below it in the same column.
- AC2: Relative names such as "Father Name" and "Husband Name" are never taken as the holder's name.
- AC3: Dates in numeric, glued (`14.081994`) and textual formats are parsed.
- AC4: When an MRZ is present it is parsed (TD1 and TD3). Its data fills missing fields and is cross-checked against the printed text.
- AC5: The OCR is tolerant of dropped spaces and missing MRZ filler characters.

### FR-04 Document validation
The system checks the document's validity and consistency.
- AC1: An expired document fails `document_not_expired`.
- AC2: A holder younger than `MIN_AGE_YEARS` fails `age_eligible`.
- AC3: MRZ check digits are verified (ICAO 9303, weights 7-3-1). A tampered digit fails `mrz_checksum`.
- AC4: The ID number is checked against known national formats.
- AC5: The dates must be in order: birth, then issue, then expiry.
- AC6: A grayscale image is flagged as a possible photocopy.

### FR-05 Face detection
The system detects the portrait on the document and the face in the selfie.
- AC1: The portrait must cover 1–45 % of the card area. A document without a portrait cannot be auto-verified.
- AC2: Facial landmarks (eyes, nose, mouth corners) are returned for alignment.
- AC3: A selfie without a detectable face cannot be auto-verified; it goes to manual review.

### FR-06 Face matching
The system compares the document portrait with the selfie.
- AC1: Both faces are aligned to the ArcFace 112 × 112 template using 5 landmarks before embedding.
- AC2: When the selfie contains several faces, the largest one is used.
- AC3: Similarity is the cosine of the embeddings. It maps to a match, an uncertain zone or a mismatch, using per-model thresholds.

### FR-07 Liveness detection (removed)
Liveness detection was removed from the MVP so that verification needs only a single selfie photo. The number is kept so the other requirement IDs do not change. The consequence is listed in §6: a photo of the card holder can pass the selfie step.

### FR-08 Fraud detection
The system aggregates signals into typed flags and a risk score.
- AC1: A face mismatch is a critical flag.
- AC2: An ID number seen before with a different face is a critical flag (`DUPLICATE_ID_DIFFERENT_FACE`).
- AC3: A face seen before with a different ID number is a high flag (`FACE_REUSED_WITH_DIFFERENT_ID`).
- AC4: Resubmitting an ID that was rejected before, and at least `VELOCITY_MAX_PER_HOUR` other submissions from one IP address within an hour, are flagged.
- AC5: Risk = 1 − ∏(1 − wᵢ). It is monotonic: adding a flag never lowers the risk.

### FR-09 Decision and confidence score
The system produces a confidence score and one of three outcomes: verified, rejected or manual review.
- AC1: Confidence = 0.40·document + 0.45·face + 0.15·(1 − risk).
- AC2: An expired document, an underage holder or any critical flag means **rejected**.
- AC3: Confidence below `REJECT_THRESHOLD` means **rejected**, but only when every piece of evidence was collected. Otherwise the submission goes to **manual review**.
- AC4: High flags, failed or unavailable checks, or confidence below `VERIFY_THRESHOLD` mean **manual review**.
- AC5: Precedence is rejected > manual review > verified. All the reasons that applied are listed.
- AC6: Every decision carries a plain-language summary built from its reasons.

### FR-10 Reviewer authentication and manual review
- AC1: Admin login returns a JWT. Expired or forged tokens are refused with `401`.
- AC2: Only admins can list, review and delete verifications. API keys receive `403`.
- AC3: A review records the reviewer, the previous status, the notes and a timestamp. A record that is still processing cannot be reviewed (`409`).

### FR-11 Explainability and audit trail
- AC1: Every agent writes a trace entry with its start time, duration, status and a summary.
- AC2: An agent crash is contained. Its trace entry has status `error` and the submission goes to manual review, never to rejection.
- AC3: The detail view shows every check with its label, its result and the reason.
- AC4: The end user sees the fields and text read from their ID, every document check, both faces, and a coarse face-match strength. They never see the similarity score, thresholds, the confidence or fraud signals, and these details are only in the response to the submission.

### FR-12 Dashboard and history
- AC1: The statistics include the total, the count per status, the pending reviews, the automatic-decision rate, the average confidence, the average processing time, the counts per day and the top fraud flags.
- AC2: The history can be filtered by status, searched by name, ID number or id prefix, and paginated.

### FR-13 Partner API
- AC1: Partners authenticate with `X-API-Key` and receive the full result.
- AC2: With `REQUIRE_API_KEY=true`, anonymous submissions are refused.
- AC3: Every error uses the envelope `{"error": {"code", "message", "details"}}`.

## 5. Non-functional requirements

| ID | Requirement | How it is met |
|---|---|---|
| NFR-01 Performance | A verification completes in under 5 s on a laptop CPU with the default models | Models are loaded once and cached; images are capped at 1920 px. Measured 1.0–2.6 s across 10 real submissions (see MODELS.md §6). |
| NFR-02 Availability | A missing model or a crashed agent never blocks the service | Every engine has a fallback; agents are wrapped in error handling; `/health` reports each component. |
| NFR-03 Security | Secrets are never left at their defaults in production; credentials are compared in constant time; abuse is limited | The startup guard refuses default secrets; `hmac.compare_digest` is used; per-IP and per-key rate limits; anonymous users only get a receipt. |
| NFR-04 Privacy | Data minimisation and the right to erasure | 3 evidence images kept; embeddings never returned; the user's own data is returned only in the submission response (`no-store`), never by the public receipt; IDs hashed for lookup; a `DELETE` endpoint. |
| NFR-05 Explainability | Every decision can be explained to the user and to an auditor | A deterministic policy; reasons and traces; check labels. |
| NFR-06 Portability | Runs without a GPU or MongoDB for a demo | CPU ONNX models; in-memory repository. |
| NFR-07 Maintainability | Clean layering and tests | Agents, services, repositories and the API are separated; 102 tests; ruff; strict TypeScript; CI. |
| NFR-08 Accessibility | The UI works with a keyboard and a screen reader, and in dark mode | Status shown with an icon, colour and text; a table view for charts; ARIA labels; a dark theme. |

## 6. Out of scope for the MVP

- NFC chip reading, hologram and UV checks, back-of-card barcodes (PDF417).
- Liveness detection of any kind, including certified (ISO 30107-3) presentation-attack detection. Without it, a printed photo, a photo of a screen or a deepfake image of the card holder can pass the face match. Add a PAD model or a vendor liveness SDK before production use in regulated onboarding.
- Multi-tenant configuration and reviewer roles beyond a single admin.
- Webhooks and asynchronous processing.

## 7. Glossary

| Term | Meaning |
|---|---|
| **MRZ** | Machine Readable Zone: the `<<<` lines on passports and ID cards (ICAO 9303). TD1 is 3 × 30 characters (ID cards); TD3 is 2 × 44 characters (passports). |
| **PAD** | Presentation Attack Detection. |
| **Embedding** | A vector representing a face. The more similar two faces are, the closer the cosine of their embeddings is to 1. |
