# KYC Sentinel: specification

| | |
|---|---|
| Version | 1.0 (MVP) |
| Status | Implemented; every requirement below is covered by tests (see [TRACE.md](TRACE.md)) |
| Scope | Identity verification from an ID-card photo and, optionally, a face image (selfie), fraud detection, optional liveness and sanctions checks on request, an operator and reviewer console, partner API |

## 1. Problem

Businesses that onboard customers remotely (banks, fintechs, telecoms, marketplaces, healthcare portals) must confirm that the person is who they claim to be. Manual checks are slow and inconsistent. Fraudsters use three main attacks:

- **stolen IDs**: someone else's genuine card,
- **presentation attacks**: a printed photo or a video replayed on a screen instead of a live face (partly addressed by the optional liveness check, FR-15; see §6 for what remains),
- **synthetic identities**: one face used across many ID numbers.

Regulated businesses must also check that they are not onboarding a sanctioned person, without telling the applicant that a check found something (tipping-off).

The goal is to decide automatically on the clear cases and route only the ambiguous ones to a human, with the evidence and the reasoning attached.

## 2. Actors

| Actor | Description | Authentication |
|---|---|---|
| **Applicant** | The person being verified. Photographed by a console user, or through a partner's app. Has no page of their own. | none |
| **Console user (admin)** | Runs new verifications and the optional checks, and works the manual-review queue | Username and password, exchanged for a JWT |
| **Partner system** | A bank or app backend that calls the API | `X-API-Key` |
| **Anonymous API caller** | Submits through the API without a key, when `REQUIRE_API_KEY=false` | None. Rate-limited per IP address. |
| **System operator** | Deploys and configures the service | Environment variables |

## 3. Main flow

1. A console user signs in and chooses **New verification**, or a partner system calls the API.
2. The front of the applicant's ID is photographed, uploaded or pasted.
3. In the console the document is sent on its own first: the four main agents (document, face match, fraud, decision) run, the user watches the document and fraud steps finish, and the OCR result is shown. A partner can send the document and the selfie in one request.
4. The applicant's face image is taken with the camera, uploaded or pasted, and compared with the photo on the ID (the face-match check, FR-18). This step can be skipped; the case then waits for a reviewer.
5. The server stores the result, and the console opens the case page.
6. The submitter gets the result: API-key clients and the console receive the full result; anonymous API callers receive a receipt with what was read from the ID, the document checks and a face-match strength.
7. Optionally, before the review, a console user or a partner runs the liveness check (live camera frames) and the sanctions check on the case, and can add a face image if it was skipped. Each one re-evaluates the risk and the decision without re-running OCR.
8. Submissions in `manual_review` appear in the dashboard. A reviewer approves or rejects them, with notes.

## 4. Functional requirements

Each requirement has acceptance criteria (AC). The traceability matrix in [TRACE.md](TRACE.md) links every AC to code and tests. Requirement numbers are never reused; FR-14 is not assigned.

### FR-01 Submission intake
The system accepts one document image and, optionally, one selfie image as multipart upload.
- AC1: JPEG, PNG and WebP images are decoded. Images that are empty, corrupt or smaller than 120 px are refused with `422 invalid_upload`.
- AC2: A file larger than `MAX_UPLOAD_MB` (8 MB by default), or a missing document, is refused with `422`. A missing selfie is accepted (FR-18).
- AC3: A valid submission returns `201` with a verification id and a final status. With `wait=false` it returns `202` at once instead (FR-17).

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

### FR-07 Active liveness detection (removed; see FR-15)
The original active liveness check, in which the user turned their head for the camera, was removed because it made verification slow and needed several selfie frames. The number is kept so the other requirement IDs do not change. Liveness is now an optional check on live camera frames: see FR-15.

### FR-08 Fraud detection
The system aggregates signals into typed flags and a risk score.
- AC1: A face mismatch is a critical flag.
- AC2: An ID number seen before with a different face is a critical flag (`DUPLICATE_ID_DIFFERENT_FACE`).
- AC3: A face seen before with a different ID number is a high flag (`FACE_REUSED_WITH_DIFFERENT_ID`).
- AC4: Resubmitting an ID that was rejected before, and at least `VELOCITY_MAX_PER_HOUR` other submissions from one IP address within an hour, are flagged.
- AC5: Risk = 1 − ∏(1 − wᵢ). It is monotonic: adding a flag never lowers the risk.

### FR-09 Decision and confidence score
The system produces a confidence score and one of three outcomes: verified, rejected or manual review.
- AC1: Confidence = 0.40·document + 0.45·face + 0.15·(1 − risk). Without a face image the face weight is left out: (0.40·document + 0.15·(1 − risk)) / 0.55.
- AC2: An expired document, an underage holder or any critical flag means **rejected**.
- AC3: Confidence below `REJECT_THRESHOLD` means **rejected**, but only when every piece of evidence was collected. Otherwise the submission goes to **manual review**.
- AC4: High flags, failed or unavailable checks, no face image, or confidence below `VERIFY_THRESHOLD` mean **manual review**.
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
- AC4: The end user sees the fields and text read from their ID, every document check, the faces, and a coarse face-match strength. They never see the similarity score, thresholds, the confidence, fraud signals, or liveness and screening results, and these details are only in the response to the submission (or the finished progress view, FR-17). This applies to anonymous API callers; there is no public applicant page.

### FR-12 Dashboard and history
- AC1: The statistics include the total, the count per status, the pending reviews, the automatic-decision rate, the average confidence, the average processing time, the counts per day and the top fraud flags.
- AC2: The history can be filtered by status, searched by name, ID number or id prefix, and paginated.

### FR-13 Partner API
- AC1: Partners authenticate with `X-API-Key` and receive the full result.
- AC2: With `REQUIRE_API_KEY=true`, anonymous submissions are refused.
- AC3: Every error uses the envelope `{"error": {"code", "message", "details"}}`.

### FR-15 Optional liveness check
On request, after the main verification, the system checks that a live person is in front of the camera, not a recapture (a printed photo, or a phone or monitor screen held up to the camera), and that it is the same person as the one verified for the case.
- AC1: `POST /verifications/{id}/checks/liveness` (admin or API key) accepts 1 to 5 camera frames. The console captures 3 frames from the live camera, with no upload option and no gesture.
- AC2: In each frame the largest face is cropped (1.5 × its larger side, reflect padding), letterboxed to 128 × 128 and scored by a passive anti-spoofing model. The median score is compared with `LIVENESS_THRESHOLD` (0.5); below it the check fails and raises the high flag `LIVENESS_FAILED` (manual review, never an automatic rejection).
- AC3: The largest live face is compared with the face embedding stored for the case: the selfie's, or the ID portrait's when the case has no matched selfie. A confidently different face raises `LIVENESS_DIFFERENT_PERSON` (critical, rejection); a weak match raises `LIVENESS_IDENTITY_UNCONFIRMED` (high, manual review).
- AC4: When no frame has a usable face (none, or smaller than 64 px), or the model fails, the check is not evaluated (`passed = null`) and never counts against the person.
- AC5: Only the fraud flags and the decision are re-evaluated; OCR and the face match are never recomputed or changed. The check can be re-run, and its trace entries are appended.
- AC6: Without a liveness model the check is refused with `409 check_unavailable`, and the console disables it with the reason. It is also refused (`409`) while the case is processing, when it has no decision, and once it has been reviewed. A request without frames returns `422`.
- AC7: The result is shown to console users and API-key clients, never to the applicant.

### FR-16 Optional sanctions screening
On request, after the main verification, the system checks the full name and date of birth read from the document against sanctions lists.
- AC1: `POST /verifications/{id}/checks/screening` (admin or API key, no body) runs the check. The provider is configurable: a local list built from the official OFAC SDN list (with aliases) and the UN Security Council Consolidated List, individuals only; or the OpenSanctions match API, which adds PEPs and is off unless explicitly configured with an API key.
- AC2: Names are normalised and matched with their words in any order, tolerating OCR-merged words and one misread letter. A different first name does not match; weaker evidence (a name just below the threshold, or a partial name) counts only when the date of birth confirms it; a contradicting listed date of birth excludes the entry; names under 5 letters are not screened.
- AC3: A potential match raises `SANCTIONS_MATCH`, `PEP_MATCH` or `WATCHLIST_MATCH` (high), which sends the case to manual review, never to an automatic rejection. The reviewer sees each matched entry with its list, programmes, listed birth dates, whether the date of birth matches, the name similarity and a link.
- AC4: Screening that is not configured or not available (no list file, no key) is refused with `409 check_unavailable`, and the console disables it with the reason. A provider that fails during the check is recorded as `error` and sends the case to manual review ("Watchlist screening could not be completed").
- AC5: As for FR-15, only the fraud flags and the decision are re-evaluated, the check can be re-run, and it is refused while processing, without a decision, or after the review. The results of the other optional checks stay in force.
- AC6: The applicant is never told about screening (no tipping-off).

### FR-17 Non-blocking submission with live progress
The console does not keep the user waiting on a blank screen: they see each step of the main verification finish.
- AC1: `POST /verifications?wait=false` returns `202` at once with the id, status `processing`, a progress token and a progress URL, and runs the pipeline in the background.
- AC2: `GET /verifications/{id}/progress` with `X-Progress-Token` returns the four main steps in order with their state (`pending`, `running`, `done`), the outcome of each finished step, an overall percentage and, once finished, the receipt with `details`.
- AC3: A missing or wrong token, and an unknown id, return the same `404`. Only the SHA-256 hash of the token is stored, and the response is sent with `Cache-Control: no-store`.
- AC4: The document and face-match steps report an outcome at the same level of detail as the final receipt (the face step reports `skipped` without a face image); the fraud step only ever reports `completed`.
- AC5: The default `wait=true` keeps the blocking `201` behaviour unchanged for API integrations.
- AC6: While the document is read, the New verification page polls about every 350 ms and shows the document and fraud steps: finished steps with their result, the running step with its own animated progress bar, pending steps greyed out, and an overall progress bar. Then it shows the OCR result and the face-image step. Each optional check shows its own progress bar while it runs.

### FR-18 Document-only verification and adding the face later
OCR works on its own: a person who does not want to give a face image can still have their document read and checked.
- AC1: `POST /verifications` without a `selfie` reads and checks the document as usual. The ID portrait is still embedded; the face match is marked as skipped (`selfie_provided = false`), the progress step reports `skipped` and the receipt's face-match strength is `not_provided`.
- AC2: Such a case is never verified automatically: it goes to **manual review** with the reason "No face image provided: the holder's identity was not confirmed by a face match". Hard rejection rules (expired document, underage holder, critical flags) still apply.
- AC3: `POST /verifications/{id}/checks/face_match` (admin or API key) with a `selfie` compares it with the stored ID-portrait embedding, then re-evaluates the fraud flags and the decision; OCR is never re-run. A match can verify the case; a different person raises `FACE_MISMATCH` and the case is rejected. The selfie is stored and becomes the case's face for later checks.
- AC4: The face-match check is refused with `409` when the ID photo has no face, with `409 check_unavailable` when no face model is installed, and like the other checks while processing, without a decision or after the review. A request without a selfie returns `422`.
- AC5: In the console, the face-image step after the OCR result has **Run face match** and **Skip face match**. When the face match was skipped, the case page offers a Face match card ("Add face image").
- AC6: The liveness check on a case without a matched selfie compares the live face with the ID portrait.

## 5. Non-functional requirements

| ID | Requirement | How it is met |
|---|---|---|
| NFR-01 Performance | A verification completes in under 5 s on a laptop CPU with the default models | Models are loaded once and cached; images are capped at 1920 px. Measured 1.0–2.6 s across 10 real submissions with warm models (see MODELS.md §8); the first submissions after a restart took 3.7–5.9 s while the models loaded (`WARMUP_MODELS=true` avoids this). The optional checks are separate requests: about 555 ms for a 3-frame liveness check and about 160 ms for screening. In the console the user sees each step finish instead of waiting for the whole run (FR-17). |
| NFR-02 Availability | A missing model or a crashed agent never blocks the service | Every engine has a fallback; agents are wrapped in error handling; `/health` reports each component. |
| NFR-03 Security | Secrets are never left at their defaults in production; credentials are compared in constant time; abuse is limited | The startup guard refuses default secrets; `hmac.compare_digest` is used; per-IP and per-key rate limits; anonymous users only get a receipt. |
| NFR-04 Privacy | Data minimisation and the right to erasure | 3 evidence images kept; embeddings never returned; the user's own data is returned only in the submission response (`no-store`), never by the public receipt; IDs hashed for lookup; a `DELETE` endpoint. No personal data leaves the server by default: only the optional OpenSanctions provider sends the name and date of birth to a third party. |
| NFR-05 Explainability | Every decision can be explained to the user and to an auditor | A deterministic policy; reasons and traces; check labels. |
| NFR-06 Portability | Runs without a GPU or MongoDB for a demo | CPU ONNX models; in-memory repository. |
| NFR-07 Maintainability | Clean layering and tests | Agents, services, repositories and the API are separated; 175 tests (166 backend, 9 frontend); ruff; strict TypeScript; CI. |
| NFR-08 Accessibility | The UI works with a keyboard and a screen reader, and in dark mode | Status shown with an icon, colour and text; a table view for charts; ARIA labels; a dark theme; the progress view is an ARIA live region with a `progressbar`. |
| NFR-09 No tipping-off | The applicant never learns the result of a liveness or watchlist check | Liveness and screening results are absent from the anonymous submission response, `SubmissionDetails`, the receipt and the progress view; they appear only in `VerificationDetail` (key or admin) and on the case page. There is no applicant-facing page. |

## 6. Out of scope for the MVP

- NFC chip reading, hologram and UV checks, back-of-card barcodes (PDF417).
- Certified (ISO/IEC 30107-3) presentation-attack detection and injection-attack detection. The optional liveness check (FR-15) catches recaptures such as a printed photo or a screen, and a different person at the camera, but only when it is run; it does not detect a 3D mask, or a deepfake or static image injected through a virtual camera or sent directly to the API. The main verification does not check liveness, and its selfie can be uploaded. Running the optional checks automatically on every case is not built in. Add a certified PAD model or a vendor liveness SDK before production use in regulated onboarding.
- PEP screening with the free lists. The local watchlist covers sanctions only (OFAC SDN and the UN Consolidated List); PEP screening needs the optional OpenSanctions provider, which requires a commercial licence for business use. Ongoing (periodic) re-screening of existing customers is not automated.
- Multi-tenant configuration and reviewer roles beyond a single admin.
- Webhooks and a job queue. Background processing (FR-17) runs inside the API process, so a restart during processing leaves that record in `processing`.

## 7. Glossary

| Term | Meaning |
|---|---|
| **MRZ** | Machine Readable Zone: the `<<<` lines on passports and ID cards (ICAO 9303). TD1 is 3 × 30 characters (ID cards); TD3 is 2 × 44 characters (passports). |
| **PAD** | Presentation Attack Detection. |
| **Recapture** | A photo of a photo: a printed picture or a screen held up to the camera instead of a live face. |
| **PEP** | Politically Exposed Person: someone with a prominent public function, or a relative or close associate of one. |
| **OFAC SDN** | The US Treasury's Specially Designated Nationals list of sanctioned persons. |
| **Tipping-off** | Telling a customer, directly or indirectly, that a compliance check (such as sanctions screening) found something about them. |
| **Optional check** | A check run on request on a finished case, after the main verification: the face match added later (FR-18), liveness (FR-15) or sanctions screening (FR-16). It re-evaluates the fraud flags and the decision without re-running OCR. |
| **Embedding** | A vector representing a face. The more similar two faces are, the closer the cosine of their embeddings is to 1. |
