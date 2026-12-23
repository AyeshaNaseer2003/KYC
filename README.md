# KYC Sentinel: AI identity verification and fraud detection

KYC Sentinel checks that the person opening an account is the real owner of the ID card they hold up. An operator signs in to the console, sends a photo of the ID card and, optionally, a face image of the person. Four AI agents then do the following:

1. find the card, read it (OCR) and check that the document is valid,
2. detect the face on the card and compare it with the face image (skipped when there is none),
3. look for fraud patterns across earlier submissions,
4. decide the outcome.

Three **optional checks** can then be run on the case, on request: a **face match** with a face image added later (when it was skipped), a **liveness check** on live camera frames (is it a live person, and the same one, not a printed photo or a screen?), and **sanctions screening** of the holder's name and date of birth against official lists. Each check re-evaluates the risk and the decision without re-running OCR.

The result is a confidence score and one of three outcomes: **verified**, **rejected** or **manual review**. Each outcome comes with plain-language reasons. Reviewers work in the same console, which shows the evidence, a per-agent trace and the full verification history. Partners integrate through a REST API with API keys.

```mermaid
flowchart LR
    U[Console or partner:<br/>ID photo + optional face image] --> API[FastAPI]
    API --> G{{LangGraph}}
    G --> D[Document agent<br/>YOLO/OpenCV + OCR + MRZ]
    D --> F[Face-match agent<br/>YuNet + ArcFace/SFace]
    F --> X[Fraud agent<br/>cross-submission checks]
    X --> DEC[Decision agent<br/>deterministic policy + summary]
    DEC --> DB[(MongoDB)]
    DB --> ADM[React console]
    ADM -. on request .-> OC[Optional checks:<br/>face match, liveness, sanctions]
    OC -. re-run fraud + decision .-> DB
```

|                     |                                                                                                                                     |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| **Backend**   | Python, FastAPI, LangGraph multi-agent graphs, OpenCV, ONNX Runtime                                                                 |
| **AI models** | YOLO (optional) or OpenCV contours for card detection; PaddleOCR or RapidOCR; YuNet face detector; ArcFace or SFace face embeddings; MiniFASNet passive anti-spoofing for the liveness check |
| **Screening** | OFAC SDN and UN Security Council sanctions lists (local, free); optional OpenSanctions API for PEPs (licensed)                     |
| **Frontend**  | React 19, TypeScript, Vite; one console with a sidebar: OCR-first New verification flow with live per-step progress, optional-check cards with progress bars, review queue, light and dark themes; photos by upload, drag and drop, paste or camera |
| **Storage**   | MongoDB, or an in-memory store for zero-setup demos; evidence images on disk                                                        |
| **Quality**   | 166 backend tests (unit, pipeline, optional checks, API) and 9 frontend tests, ruff, strict TypeScript, CI                          |

---

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Trying it end to end](#trying-it-end-to-end)
- [Configuration](#configuration)
- [AI models](#ai-models)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Documentation](#documentation)
- [Security and privacy](#security-and-privacy)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)

---

## Features

**New verification** (console sidebar, `/admin/new`)

- Step 1, ID document: an upload, a pasted image or a camera capture. **Read document** sends it on its own; OCR and the document checks start at once.
- Live progress while it is read: each finished step shows its result, the running step has its own progress bar, and an overall bar shows how far along it is. The operator is never left on a blank screen.
- Step 2, OCR result: the fields read from the ID and every document check.
- Step 3, face image: an upload, a pasted image or a camera capture, then **Run face match**, or **Skip face match** if the person does not want to give a photo. OCR works on its own: a case without a face image goes to manual review, and a face image can be added later.
- Then the case page opens.

**AI pipeline** (LangGraph; six agents: the four below run in sequence on every submission, and the liveness and screening agents run as optional checks)

- **Document agent:**
  - Finds the card and corrects its perspective.
  - Runs OCR and reads fields by layout (a label above its value, or to its left).
  - Parses MRZ lines (ICAO 9303 TD1/TD3) and verifies their check digits.
  - Checks the result against printed text and known ID number formats (PK CNIC, IN Aadhaar, AE Emirates ID).
  - Checks expiry, minimum age, date logic, the portrait and photocopy signs.
- **Face-match agent:** detects the face on the ID and in the face image, aligns both with 5 landmarks, then compares their embeddings by cosine similarity using calibrated thresholds. Without a face image it still embeds the ID portrait and marks the comparison as skipped.
- **Fraud agent:** turns failed checks, and the results of the optional checks, into typed flags with severities. Across submissions, it detects:
  - an ID number reused with a different face,
  - a face reused with a different ID number,
  - a resubmission after a rejection,
  - high submission velocity from one IP address.
- **Decision agent:** a deterministic, unit-tested policy sets the outcome and the confidence, and writes a short summary with the reasons for reviewers.

**Optional checks** (case page, on request; each one has a progress bar while it runs and can be run again)

- **Face match:** shown when the face match was skipped. Adds a face image and compares it with the ID portrait stored for the case; a match can verify the case, another person's face rejects it.
- **Liveness:** the console captures 3 frames from the live camera (no upload). A passive anti-spoofing model (MiniFASNetV2-SE) scores each frame and the median decides; the face is also compared with the face verified for the case (the selfie, or the ID photo). A likely recapture (a printed photo, or a phone or monitor screen) sends the case to manual review, never to an automatic rejection; a different person rejects it.
- **Sanctions check:** the name and date of birth read from the ID against the OFAC SDN list and the UN Security Council Consolidated List, with matching that tolerates word order and OCR errors but uses the date of birth to avoid false hits. A potential match sends the case to manual review. PEP screening is available through the optional, licensed OpenSanctions API.
- A card is disabled, with the reason, when its component is not installed, or when the case is processing or already reviewed.

**Console** (`/admin`; `/` redirects here)

- KPIs, outcomes per day (a chart with a table view), and the most frequent fraud flags.
- Verification history with status filters, search and pagination.
- A case page showing the evidence images, every check, the optional checks with their results (including any matched watchlist entries), the fraud flags, the agent trace and the OCR text.
- Manual review (approve or reject with notes, kept as an audit trail) and erasure of a record with its images (right to erasure).

**Integration API**

- `X-API-Key` for partners, JWT for console users, and optional anonymous submissions (receipt only).
- A blocking submission (`201` with the result) or a non-blocking one (`?wait=false`: `202` at once, then a token-protected progress endpoint). The selfie is optional.
- The optional checks as endpoints: `POST /verifications/{id}/checks/face_match`, `/checks/liveness` and `/checks/screening` (key or admin).
- An optional mode that requires an API key, rate limiting, a uniform error envelope, and OpenAPI docs at `/docs`.

## Quick start

You need **Python 3.11+** (developed on 3.14) and **Node 20.19+** (or 22.12+).

```bash
# 1. Backend: http://localhost:8000 (OpenAPI docs at /docs)
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows. On macOS or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # development defaults work as-is
python scripts/download_models.py # YuNet + SFace face models and the liveness model (about 40 MB)
python scripts/download_watchlists.py  # OFAC + UN sanctions lists for screening (optional)
uvicorn app.main:app --reload --port 8000
```

```bash
# 2. Frontend: http://localhost:5173 (proxies /api to the backend)
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and sign in to the console; the development credentials are `admin` / `admin123`. Choose **New verification** in the sidebar to verify an identity.

By default `DATABASE_BACKEND=memory`, so MongoDB is not needed for a demo, but data is lost when the server restarts. To use MongoDB, set `DATABASE_BACKEND=mongo` and `MONGO_URI`.

The optional checks need their components: without the liveness model the Liveness card is disabled, and without the watchlist file (or an OpenSanctions key) the Sanctions card is disabled; the API returns `409 check_unavailable` for them. The sanctions lists change several times a week, so in production re-run `download_watchlists.py` daily and restart the backend afterwards.

**Production:** build the frontend with `npm run build`, run the API with `uvicorn` on a server, and serve both behind one web server. [docs/ARCHITECTURE.md §8](docs/ARCHITECTURE.md#8-deployment) has the steps.

## Trying it end to end

You need an ID card image. To avoid real personal data, generate a fictional specimen card:

```bash
cd backend
python scripts/make_specimen_card.py --photo me.jpg --mrz --scene --out specimen.jpg
#   --photo     portrait to print on the card (use your own photo so the face match succeeds)
#   --mrz       add a valid TD1 machine-readable zone
#   --scene     render it as a tilted phone photo on a desk, which exercises card detection
#   --expired   produce an expired card, which is rejected
#   --name      the holder's name (default ALEX SAMPLE; the date of birth is fixed at 14.08.1994)
```

In the console, choose **New verification**, upload `specimen.jpg` and choose **Read document**. Then take or upload a face image of the person whose photo is on the card and choose **Run face match**. On the case page you can see how each agent scored the submission, and run the liveness check in front of your camera and the sanctions check. `--name "NASSER MUTHANA"` makes a card whose name and date of birth give a potential OFAC match, which moves the case to manual review.

The demo walkthrough is in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

## Configuration

Every setting is an environment variable, and they are all documented in [backend/.env.example](backend/.env.example). The most important ones:

| Variable                                             | Default                            | Purpose                                                                                                                                    |
| ---------------------------------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `DATABASE_BACKEND`                                 | `memory`                         | `memory` or `mongo`                                                                                                                    |
| `JWT_SECRET`, `ADMIN_PASSWORD`, `ID_HASH_SALT` | development values                 | **Must be changed.** The API refuses to start with `ENVIRONMENT=production` while these, or the demo API key, keep their defaults. |
| `API_KEYS`                                         | `demo-partner:sk_demo_change_me` | Comma-separated `label:key` pairs for partners                                                                                           |
| `REQUIRE_API_KEY`                                  | `false`                          | When true, anonymous submissions are refused                                                                                               |
| `CARD_DETECTOR` / `OCR_ENGINE` / `FACE_ENGINE` | `auto`                           | Picks the best installed engine, or pins one                                                                                               |
| `VERIFY_THRESHOLD` / `REJECT_THRESHOLD`          | `0.80` / `0.45`                | Decision-policy thresholds                                                                                                                 |
| `LIVENESS_ENGINE` / `LIVENESS_THRESHOLD`         | `auto` / `0.5`                 | The optional liveness check on or off; below the threshold the case goes to manual review                                                |
| `SCREENING_PROVIDER`                             | `auto`                         | Provider for the optional sanctions check: `auto` (local OFAC + UN list when built), `local`, `opensanctions` (needs `OPENSANCTIONS_API_KEY` and a commercial licence) or `none` |
| `SCREENING_MATCH_THRESHOLD`                      | `0.90`                         | Name similarity needed for a local-list match                                                                                             |

The frontend has a single setting, `VITE_API_BASE_URL` (default `/api/v1`). [docs/API.md](docs/API.md#5-connecting-the-frontend) explains how the frontend and backend connect in development and in production.

## AI models

| Task             | Default                                     | Optional upgrade                                                       |
| ---------------- | ------------------------------------------- | ---------------------------------------------------------------------- |
| Card detection   | OpenCV contours and perspective warp        | YOLO fine-tuned on ID cards (`scripts/train_yolo.py`)                |
| OCR              | RapidOCR (PaddleOCR models on ONNX Runtime) | PaddleOCR (`requirements-ml.txt`)                                    |
| Face detection   | YuNet (OpenCV Zoo, MIT)                     | none needed                                                            |
| Face recognition | SFace (OpenCV Zoo, Apache-2.0)              | ArcFace R50 (`download_models.py --arcface`; non-commercial licence) |
| Liveness check   | MiniFASNetV2-SE (facenox, Apache-2.0)       | a certified ISO/IEC 30107-3 PAD model or vendor SDK                    |
| Sanctions screening | OFAC SDN + UN Consolidated List (`download_watchlists.py`; free public data) | OpenSanctions API, adds PEPs (CC BY-NC data; commercial licence needed) |

Every component falls back gracefully. When a model is missing, its checks are marked *not evaluated*, and the submission goes to manual review instead of being rejected. The liveness and sanctions checks are optional: when their component is missing, the check is unavailable (`409 check_unavailable`) and the main verification is not affected. `GET /api/v1/health` reports which engines are loaded. [docs/MODELS.md](docs/MODELS.md) covers model details, thresholds and **licensing, which matters for commercial use**.

## Testing

```bash
cd backend && pytest                  # 166 tests: unit, agent pipeline, optional checks, document only, progress, HTTP API
cd backend && ruff check . && ruff format --check .
cd frontend && npm run typecheck && npm test && npm run build
```

The tests use deterministic fake vision components, so they run in about 10 seconds without downloading any model. The test strategy is in [docs/TDD.md](docs/TDD.md). [docs/TRACE.md](docs/TRACE.md) maps every requirement to its code and tests.

## Project structure

```
backend/
  app/
    agents/        LangGraph graphs (main + optional checks), 6 agents, decision policy
    api/           FastAPI routes and dependencies (auth, rate limit)
    core/          settings, errors, security, logging
    db/            repository protocol, MongoDB and in-memory implementations
    extraction/    date, MRZ, ID-format and layout-aware field extraction
    schemas/       Pydantic models (the API contract)
    screening/     sanctions watchlist matcher (OFAC + UN), OpenSanctions client
    services/      verification service (blocking and background runs, progress), DI container, model loading
    storage/       evidence-image storage
    vision/        card detection, OCR, face detection and recognition, liveness, image quality
  data/watchlists/ built sanctions list (generated, not committed)
  scripts/         model and watchlist download, specimen-card generator, YOLO training
  tests/           unit/ and integration/ tests plus deterministic fakes
frontend/
  src/
    api/           typed API client, mirrors backend schemas
    pages/admin/   login, dashboard, new verification, list, case page with optional checks
    components/    UI kit, charts
    hooks/         camera capture
docs/              specification, architecture, API, agents, models, TDD, traceability, business cases, demo
```

## Documentation

| Document                                                | What it covers                                                                                 |
| ------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| [docs/SPEC.md](docs/SPEC.md)                             | Functional and non-functional requirements and acceptance criteria                             |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)             | Components, data flow, data model and deployment                                               |
| [docs/API.md](docs/API.md)                               | Every endpoint, authentication, errors, and **how the frontend connects to the backend** |
| [docs/AGENTS.md](docs/AGENTS.md)                         | The LangGraph workflow, each agent's checks and the decision policy                            |
| [docs/MODELS.md](docs/MODELS.md)                         | Models, watchlist sources, thresholds, accuracy notes and licences                             |
| [docs/TDD.md](docs/TDD.md)                               | Test strategy, the fake components and the test catalogue                                      |
| [docs/TRACE.md](docs/TRACE.md)                           | Traceability: requirement → code → test                                                      |
| [docs/BUSINESS_USE_CASES.md](docs/BUSINESS_USE_CASES.md) | Industry use cases and integration patterns                                                    |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)               | Shot-by-shot script for the demo video                                                         |

## Security and privacy

- ID numbers are stored in readable form for reviewers. They are also stored as a keyed HMAC hash, which the system uses to detect duplicates.
- Face embeddings are stored for fraud checks and are never returned by the API.
- At most three evidence images are kept: the rectified document, the ID portrait and the face crop from the face image (when one was given).
- `DELETE /verifications/{id}` erases a record and its images.
- Anonymous API submitters see their own extracted data and a coarse face-match label, but never scores, thresholds or fraud flags, so attackers cannot tune a forgery against the API. That data is only in the response to the submission, or the finished progress view (both sent with `Cache-Control: no-store`); the public receipt lookup returns the status only.
- Liveness and watchlist-screening results are never shown to the applicant: not in the receipt, the submission details or the progress view (no tipping-off). The checks need an admin login or an API key, and reviewers see the results on the case page.
- The progress endpoint needs the per-submission token returned with the `202`; only its SHA-256 hash is stored.
- No personal data leaves the server by default. Only the optional OpenSanctions provider sends the name and date of birth to a third party.
- Comparisons are constant-time where it matters; images are served with `Cache-Control: no-store`; uploads are size-limited and validated.

## Known limitations

This is an MVP. Before relying on it in production, plan for the following:

- **Accuracy has not been benchmarked on real documents.** The thresholds come from the model authors' published calibrations, not from your population. Measure false-accept and false-reject rates on your own data (see [docs/MODELS.md](docs/MODELS.md)).
- **Liveness is optional, passive and not certified.** It only protects a case when it is run; the main verification accepts an uploaded face image. When run, it catches recaptures (a printed photo, or a phone or monitor screen held up to the camera) and a different person at the camera, but not a 3D mask, or a deepfake or static image injected through a virtual camera or sent directly to the API. Dark or blurred frames score lower and go to review. For regulated onboarding, add a certified presentation-attack-detection (PAD) model (ISO/IEC 30107-3) and injection-attack detection, or a vendor liveness SDK.
- **Screening covers sanctions only by default.** The free local lists are OFAC SDN and the UN Consolidated List. PEP screening needs the OpenSanctions API, which sends the name and date of birth to a third party and needs a commercial licence for business use. A match is a lead for a reviewer, not a finding.
- **Document authenticity** is checked through data consistency (MRZ check digits, formats, dates). There is no hologram, UV or font-forensics check.
- RapidOCR sometimes drops spaces in names or misses single characters. When an MRZ is present the system corrects this; otherwise prefer PaddleOCR.
- The rate limiter is per process. Use MongoDB, and a shared limiter such as Redis, when running several instances; the progress view also needs MongoDB with several workers.
- Background runs (`wait=false`) live in the API process: a restart during processing leaves that record in `processing`.
- The first verifications after a restart can take longer than the 5 s target while the models load. `WARMUP_MODELS=true` preloads OCR, card detection and the face detector, but not the face-recognition model, the liveness model or the watchlist.
- `LIVENESS_ENGINE=minifas` without the downloaded weights turns the liveness check off without an error; check `/health`.
- The optional checks can also be run on a rejected case (only processing, undecided and reviewed cases are refused).

## Roadmap

- Certified liveness: an ISO/IEC 30107-3 certified passive-liveness model and an injection-attack detection SDK, in place of the current uncertified model.
- Licensed PEP data, and scheduled re-screening of existing customers when the lists change.
- NFC chip reading (ePassport and eID) for cryptographic document authenticity.
- Webhooks for asynchronous partner callbacks, and a job queue for heavy traffic (background runs currently live in the API process).
- Per-tenant policies and thresholds, and role-based reviewer accounts.
- Bias and accuracy evaluation reports per demographic group.

## Licence

The source code in this repository belongs to the project owner. Third-party models have their own licences; see [docs/MODELS.md](docs/MODELS.md#licences).
