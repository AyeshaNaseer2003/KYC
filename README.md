# KYC Sentinel: AI identity verification and fraud detection

KYC Sentinel checks that the person opening an account is the real owner of the ID card they hold up. A user uploads a photo of their ID card and a selfie. Four AI agents then do the following:

1. find the card, read it (OCR) and check that the document is valid,
2. detect the face on the card and the face in the selfie, and compare them,
3. look for fraud patterns across earlier submissions,
4. decide the outcome.

The result is a confidence score and one of three outcomes: **verified**, **rejected** or **manual review**. Each outcome comes with plain-language reasons. Reviewers work in an admin dashboard that shows the evidence, a per-agent trace and the full verification history. Partners integrate through a REST API with API keys.

```mermaid
flowchart LR
    U[User: ID photo + selfie] --> API[FastAPI]
    API --> G{{LangGraph}}
    G --> D[Document agent<br/>YOLO/OpenCV + OCR + MRZ]
    D --> F[Face-match agent<br/>YuNet + ArcFace/SFace]
    F --> X[Fraud agent<br/>cross-submission checks]
    X --> DEC[Decision agent<br/>policy + optional Claude summary]
    DEC --> DB[(MongoDB)]
    DB --> ADM[React admin dashboard]
```

|                     |                                                                                                                                     |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| **Backend**   | Python, FastAPI, LangGraph multi-agent graph, OpenCV, ONNX Runtime                                                                  |
| **AI models** | YOLO (optional) or OpenCV contours for card detection; PaddleOCR or RapidOCR; YuNet face detector; ArcFace or SFace face embeddings |
| **Frontend**  | React 19, TypeScript, Vite; in-browser camera capture                                                                               |
| **Storage**   | MongoDB, or an in-memory store for zero-setup demos; evidence images on disk                                                        |
| **Quality**   | 83 backend tests (unit, pipeline, API) and 7 frontend tests, ruff, strict TypeScript, CI                                            |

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

**End-user verification flow** (`/`)

- Consent, then a photo of the ID: either an upload or a capture from the rear camera.
- A selfie: either an upload or a capture from the front camera.
- The user gets a receipt with a per-step outcome. Fraud signals and scores are never shown to the user.

**AI pipeline** (LangGraph; four agents run in sequence)

- **Document agent:**
  - Finds the card and corrects its perspective.
  - Runs OCR and reads fields by layout (a label above its value, or to its left).
  - Parses MRZ lines (ICAO 9303 TD1/TD3) and verifies their check digits.
  - Checks the result against printed text and known ID number formats (PK CNIC, IN Aadhaar, AE Emirates ID).
  - Checks expiry, minimum age, date logic, the portrait and photocopy signs.
- **Face-match agent:** detects the face on the ID and in the selfie, aligns both with 5 landmarks, then compares their embeddings by cosine similarity using calibrated thresholds.
- **Fraud agent:** turns failed checks into typed flags with severities. Across submissions, it detects:
  - an ID number reused with a different face,
  - a face reused with a different ID number,
  - a resubmission after a rejection,
  - high submission velocity from one IP address.
- **Decision agent:** a deterministic, unit-tested policy sets the outcome. Optionally, Claude writes a narrative for reviewers from redacted data, but it never changes the outcome.

**Admin dashboard** (`/admin`)

- KPIs, outcomes per day (a chart with a table view), and the most frequent fraud flags.
- Verification history with status filters, search and pagination.
- A detail page showing the evidence images, every check, the fraud flags, the agent trace and the OCR text.
- Manual review (approve or reject with notes, kept as an audit trail) and erasure of a record with its images (right to erasure).

**Integration API**

- `X-API-Key` for partners, JWT for admins, and anonymous access for the hosted web flow.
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
python scripts/download_models.py # YuNet + SFace face models (about 40 MB)
uvicorn app.main:app --reload --port 8000
```

```bash
# 2. Frontend: http://localhost:5173 (proxies /api to the backend)
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 to verify an identity. Open http://localhost:5173/admin to review it; the development credentials are `admin` / `admin123`.

By default `DATABASE_BACKEND=memory`, so MongoDB is not needed for a demo, but data is lost when the server restarts. To use MongoDB, set `DATABASE_BACKEND=mongo` and `MONGO_URI`.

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
```

Upload `specimen.jpg` in the verify flow, then take or upload a selfie of the person whose photo is on the card. In the admin dashboard you can see how each agent scored the submission.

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
| `LLM_ENABLED`                                      | `false`                          | Turns on Claude summaries for reviewers (see below)                                                                                        |

The frontend has a single setting, `VITE_API_BASE_URL` (default `/api/v1`). [docs/API.md](docs/API.md#5-connecting-the-frontend) explains how the frontend and backend connect in development and in production.

**Optional Claude summaries for reviewers:** set `LLM_ENABLED=true` and authenticate with `ant auth login` or `ANTHROPIC_API_KEY`. Claude only receives redacted scores, check results and flags: no names, ID numbers or images. The decision itself is always made by the deterministic policy.

## AI models

| Task             | Default                                     | Optional upgrade                                                       |
| ---------------- | ------------------------------------------- | ---------------------------------------------------------------------- |
| Card detection   | OpenCV contours and perspective warp        | YOLO fine-tuned on ID cards (`scripts/train_yolo.py`)                |
| OCR              | RapidOCR (PaddleOCR models on ONNX Runtime) | PaddleOCR (`requirements-ml.txt`)                                    |
| Face detection   | YuNet (OpenCV Zoo, MIT)                     | none needed                                                            |
| Face recognition | SFace (OpenCV Zoo, Apache-2.0)              | ArcFace R50 (`download_models.py --arcface`; non-commercial licence) |

Every component falls back gracefully. When a model is missing, its checks are marked *not evaluated*, and the submission goes to manual review instead of being rejected. `GET /api/v1/health` reports which engines are loaded. [docs/MODELS.md](docs/MODELS.md) covers model details, thresholds and **licensing, which matters for commercial use**.

## Testing

```bash
cd backend && pytest                  # 83 tests: unit, agent pipeline, HTTP API
cd backend && ruff check . && ruff format --check .
cd frontend && npm run typecheck && npm test && npm run build
```

The tests use deterministic fake vision components, so they run in about 10 seconds without downloading any model. The test strategy is in [docs/TDD.md](docs/TDD.md). [docs/TRACE.md](docs/TRACE.md) maps every requirement to its code and tests.

## Project structure

```
backend/
  app/
    agents/        LangGraph graph + the 4 agents, decision policy, LLM narrator
    api/           FastAPI routes and dependencies (auth, rate limit)
    core/          settings, errors, security, logging
    db/            repository protocol, MongoDB and in-memory implementations
    extraction/    date, MRZ, ID-format and layout-aware field extraction
    schemas/       Pydantic models (the API contract)
    services/      verification service, DI container, model loading
    storage/       evidence-image storage
    vision/        card detection, OCR, face detection and recognition, image quality
  scripts/         model download, specimen-card generator, YOLO training
  tests/           unit/ and integration/ tests plus deterministic fakes
frontend/
  src/
    api/           typed API client, mirrors backend schemas
    pages/         verify wizard, admin login, dashboard, list, detail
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
| [docs/MODELS.md](docs/MODELS.md)                         | Models, thresholds, accuracy notes and licences                                                |
| [docs/TDD.md](docs/TDD.md)                               | Test strategy, the fake components and the test catalogue                                      |
| [docs/TRACE.md](docs/TRACE.md)                           | Traceability: requirement → code → test                                                      |
| [docs/BUSINESS_USE_CASES.md](docs/BUSINESS_USE_CASES.md) | Industry use cases and integration patterns                                                    |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)               | Shot-by-shot script for the demo video                                                         |

## Security and privacy

- ID numbers are stored in readable form for reviewers. They are also stored as a keyed HMAC hash, which the system uses to detect duplicates.
- Face embeddings are stored for fraud checks and are never returned by the API.
- Only three evidence images are kept: the rectified document, the ID portrait and the selfie face crop.
- `DELETE /verifications/{id}` erases a record and its images.
- Anonymous users only receive a receipt, so attackers cannot learn the thresholds from the API's responses.
- Comparisons are constant-time where it matters; images are served with `Cache-Control: no-store`; uploads are size-limited and validated.

## Known limitations

This is an MVP. Before relying on it in production, plan for the following:

- **Accuracy has not been benchmarked on real documents.** The thresholds come from the model authors' published calibrations, not from your population. Measure false-accept and false-reject rates on your own data (see [docs/MODELS.md](docs/MODELS.md)).
- **There is no liveness detection.** The system checks that the selfie shows the same person as the ID card, but not that the selfie was taken of a live person. A printed photo, a photo of a screen or a deepfake image of the card holder can pass the face match. For regulated onboarding, add a certified presentation-attack-detection (PAD) model (ISO 30107-3) or a vendor liveness SDK before the face-match step.
- **Document authenticity** is checked through data consistency (MRZ check digits, formats, dates). There is no hologram, UV or font-forensics check.
- RapidOCR sometimes drops spaces in names or misses single characters. When an MRZ is present the system corrects this; otherwise prefer PaddleOCR.
- The rate limiter is per process. Use MongoDB, and a shared limiter such as Redis, when running several instances.

## Roadmap

- Liveness detection: a certified passive-liveness model and an injection-attack detection SDK.
- NFC chip reading (ePassport and eID) for cryptographic document authenticity.
- Webhooks for asynchronous partner callbacks, and a job queue for heavy traffic.
- Per-tenant policies and thresholds, and role-based reviewer accounts.
- Bias and accuracy evaluation reports per demographic group.

## Licence

The source code in this repository belongs to the project owner. Third-party models have their own licences; see [docs/MODELS.md](docs/MODELS.md#licences).
