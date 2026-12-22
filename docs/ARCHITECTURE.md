# KYC Sentinel: architecture

## 1. System context

```mermaid
flowchart LR
    EU([End user<br/>browser + camera]) -- HTTPS --> FE[React SPA]
    RV([Reviewer]) -- HTTPS --> FE
    PS([Partner backend]) -- X-API-Key --> API
    FE -- /api/v1 --> API[FastAPI service]
    API --> AG[[LangGraph agent graph]]
    AG --> MOD[(ONNX / YOLO / OCR models)]
    API --> DB[(MongoDB)]
    API --> FS[(Evidence storage<br/>local disk)]
    AG -. optional, redacted .-> CL[Claude API]
```

The API and the agents run in the same Python process. The agent graph is an in-process library call, not a separate service. This keeps latency low (no image is passed over a network) and keeps deployment to a single container. Section 8 covers scaling.

## 2. Layers

```
backend/app
├── api/          HTTP only: routing, auth dependencies, response shaping
├── services/     use cases: VerificationService, DI container, model loading
├── agents/       LangGraph graph, 4 agents, pure decision policy, LLM narrator
├── vision/       image algorithms: card detection, OCR adapters, faces, quality
├── extraction/   text algorithms: dates, MRZ, ID formats, layout-aware field extraction
├── db/           repository protocol + MongoDB + in-memory implementations
├── storage/      evidence-image storage
├── schemas/      Pydantic models = the API contract and the agent output format
└── core/         settings, errors, security, rate limiting, logging
```

Dependency rules:

- `api` → `services` → `agents` → `vision` and `extraction`. Every layer may use `schemas` and `core`.
- `vision` and `extraction` are plain functions and classes, independent of FastAPI and LangGraph. They are unit-tested in isolation.
- Agents receive their collaborators (a detector, OCR, a face toolkit, a repository) through their constructors. Tests replace them with deterministic fakes; see [TDD.md](TDD.md).
- `services/container.py` is the single composition root. `build_container(settings, repository=, components=, narrator=)` wires everything, and tests override any part of it.

## 3. Request flow: `POST /verifications`

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Route + deps
    participant S as VerificationService
    participant DB as Repository
    participant G as LangGraph
    participant FS as FileStorage

    C->>R: multipart (document, selfie)
    R->>R: resolve principal (JWT / API key / anonymous), rate limit
    R->>S: submit(Submission)
    S->>S: validate size, decode images (worker thread)
    S->>DB: insert {status: processing}
    S->>G: ainvoke(state)
    Note over G: document, face match, fraud, decision
    G-->>S: final state (results, crops, embeddings, trace)
    S->>FS: save 3 JPEGs (document, portrait, selfie)
    S->>DB: update with results, hashed ID, embedding
    S-->>R: record
    R-->>C: 201 receipt (anonymous) or full detail (key or admin)
```

CPU-heavy work runs off the event loop, so the server keeps answering other requests during a verification. Image decoding and saving use `asyncio.to_thread`. The vision agents are synchronous, and LangGraph's `ainvoke` runs synchronous nodes in its thread pool.

If the graph raises, which is unexpected because every agent contains its own errors, the record is marked `error` with the message. A record is never left in the `processing` state.

## 4. Agent graph

```mermaid
flowchart TD
    S((START)) --> DOC[document_agent]
    DOC --> FM[face_match_agent]
    FM --> FR[fraud_agent]
    FR --> DEC[decision_agent]
    DEC --> E((END))
```

- The graph is linear: each agent needs the previous one's output (the face match needs the ID portrait the document agent found; the fraud agent needs both results; the decision needs everything).
- The graph state is a `TypedDict` (`agents/state.py`). The `trace` key uses an `operator.add` reducer, so every agent appends its entry without overwriting the others.
- Agent internals, checks and the decision policy are covered in [AGENTS.md](AGENTS.md).

## 5. Pluggable AI components

`services/components.py` builds a `VisionComponents` bundle at startup. Each component is chosen by configuration (`auto` picks the best one installed) and loads its model lazily on first use, under a lock.

| Slot | Implementations (preference order for `auto`) | Interface |
|---|---|---|
| Card detector | `YoloCardDetector` (if `ultralytics` and `models/id_card_yolo.pt` exist) → `ContourCardDetector` | `detect(image) -> CardDetection` |
| OCR | `PaddleOcrEngine` → `RapidOcrEngine` → `NullOcrEngine` | `read(image) -> list[OcrLine]` |
| Face detector | `YuNetFaceDetector` → `HaarFaceDetector` | `detect(image) -> list[DetectedFace]` |
| Face embedder | `ArcFaceEmbedder` (if `w600k_r50.onnx` exists) → `SFaceEmbedder` | `embed(image, face) -> np.ndarray`, plus thresholds |

`GET /health` reports each slot's chosen implementation and whether it is available. When a component is missing, the checks that depend on it return `passed: null` (not evaluated). The decision policy then routes the submission to manual review rather than rejecting the user.

## 6. Data model

### MongoDB collection `verifications`

One document per submission. `_id` is a UUID4 string.

| Field | Type | Notes |
|---|---|---|
| `_id` | string | UUID, also the public id |
| `status` | string | `processing`, `verified`, `rejected`, `manual_review` or `error` |
| `created_at`, `updated_at` | datetime (UTC) | |
| `processing_ms` | number | Time spent in the agent pipeline |
| `client` | object | `ip`, `user_agent`, `channel` (`web` or `api:<label>`), `external_reference` |
| `document`, `face_match`, `fraud`, `decision` | objects | Agent outputs. See [the schemas](../backend/app/schemas/verification.py). |
| `trace` | array | `{agent, started_at, duration_ms, status, summary}` |
| `review` | object or null | `{reviewer, decision, notes, reviewed_at, previous_status}` |
| `images` | object | kind → storage key (internal; the API exposes URLs instead) |
| `id_number_hash` | string or null | HMAC-SHA256 of the normalised ID number. **Never returned.** |
| `face_embedding` | number[] or null | Selfie embedding, used to detect face reuse. **Never returned.** |
| `search_text` | string | Lower-cased name and ID number, for admin search. **Never returned.** |
| `error` | string or null | Set when the pipeline failed |

Indexes:

- `(status, created_at desc)` for the filtered history,
- `created_at desc`,
- `id_number_hash` (sparse) for duplicate-ID lookup,
- `(client.ip, created_at desc)` for the velocity check.

### The in-memory repository

`db/memory.py` implements the same `VerificationRepository` protocol with dicts and an `asyncio.Lock`. It is the default for demos and tests. It is single-process only, and its data is lost on restart.

### Evidence storage

`storage/files.py` writes `STORAGE_DIR/<verification-id>/<kind>.jpg`. Only three images are kept: the rectified document, the ID portrait and the selfie face crop. Ids are validated against a strict pattern before any path is built, which rules out path traversal. To move evidence to object storage (S3 or GCS), implement the same `save`, `load` and `delete` methods.

## 7. Security architecture

| Concern | Mechanism | Location |
|---|---|---|
| Caller identity | `get_principal`: Bearer JWT (HS256), `X-API-Key`, or anonymous | `api/deps.py`, `core/security.py` |
| Authorisation | `AdminDep`, `TrustedDep` (key or admin), `SubmitterDep` (rate-limited, optional key requirement) | `api/deps.py` |
| Credential comparison | `hmac.compare_digest` for the admin password and API keys | `core/security.py` |
| Abuse | Sliding-window rate limiter per IP address or key; per-IP velocity flag in the fraud agent | `core/rate_limit.py`, `agents/fraud_agent.py` |
| Information leakage | Anonymous callers get a receipt only; embeddings and hashes are stripped from every response | `services/verification_service.py` |
| Secret hygiene | Startup refuses `ENVIRONMENT=production` with default secrets | `main.py`, `core/config.py` |
| Upload safety | Size limits, image decode validation, dimension caps, content-type check | `services/verification_service.py`, `vision/image_io.py` |
| LLM data exposure | `redacted_payload()` sends only scores, check codes and labels, and flag codes. No PII, no images. | `agents/decision_agent.py` |

## 8. Deployment

### Single server

```
          :443 (HTTPS)
 browser ─────────────► web server (nginx, Caddy or IIS)
                          ├── /       static files from frontend/dist (fallback → index.html)
                          └── /api/ ─► uvicorn on 127.0.0.1:8000 (FastAPI + agents)
                                          ├── MongoDB
                                          └── STORAGE_DIR (evidence images)
```

Steps:

1. **Backend:** create the virtual environment, `pip install -r requirements.txt`, `python scripts/download_models.py`, and set production values in `backend/.env`: `ENVIRONMENT=production`, new secrets, `DATABASE_BACKEND=mongo`, `MONGO_URI`. Run the API with
   `uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2 --proxy-headers`,
   under a process manager such as systemd, NSSM on Windows, or supervisord, so it restarts on failure.
2. **Frontend:** `npm ci && npm run build`. Copy `frontend/dist/` to the web server.
3. **Web server:** serve `dist/` with a fallback to `index.html`; proxy `/api/` to `http://127.0.0.1:8000`; allow request bodies of about 20 MB (2 × `MAX_UPLOAD_MB` plus form overhead); set a read timeout of about 120 s, because the first request loads the models; and terminate HTTPS, which the browser camera requires.

Keep uvicorn bound to `127.0.0.1`, so the web server is its only client. `--proxy-headers` then takes the client IP from `X-Forwarded-For`, which uvicorn trusts from `127.0.0.1` by default. This lets the rate limiter and the velocity check see real client addresses.

### Scaling out

- **Stateless API replicas:** move records to MongoDB (already supported), evidence to object storage, and the rate limiter to Redis. After that, any replica can serve any request.
- **Throughput:** one verification takes about 1–3 CPU-seconds. Run `uvicorn --workers N` (one model copy per worker), or move the graph behind a job queue (Celery, Arq) with webhooks if requests must not stay open.
- **GPU:** `onnxruntime-gpu` and `paddlepaddle-gpu` are drop-in replacements. The agent code does not change.

## 9. Frontend architecture

```
src/
├── api/client.ts      only place that calls fetch; ApiError; token store
├── api/types.ts       mirrors backend schemas
├── auth/AuthContext   token state, /auth/me check, RequireAuth guard, auto-logout on 401
├── hooks/useCamera    getUserMedia lifecycle, un-mirrored JPEG capture, race-safe start/stop
├── pages/VerifyPage   wizard: consent → document → selfie → result
├── pages/admin/*      Login, Dashboard (KPIs + charts), Verifications (table), Detail (evidence + review)
├── components/ui      Badge/StatusBadge (icon + colour + text), Card, ScoreBar, CheckList, AuthImage ...
└── components/charts  SVG charts with tooltips and table views; no chart library
```

- Routing: `react-router-dom` v7. `/` is the public verify flow and `/admin/*` is guarded.
- No global state library. Server state is fetched per page, and auth lives in a single context.
- Styling: one CSS file with design tokens. Light and dark themes follow `prefers-color-scheme`. The status colours are reserved for good, warning, serious and critical states, and are always paired with an icon and text.
