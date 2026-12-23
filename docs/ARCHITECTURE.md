# KYC Sentinel: architecture

## 1. System context

```mermaid
flowchart LR
    OP([Operator or reviewer<br/>browser + camera]) -- HTTPS --> FE[React console]
    PS([Partner backend]) -- X-API-Key --> API
    FE -- /api/v1 --> API[FastAPI service]
    API --> AG[[LangGraph agent graph]]
    AG --> MOD[(ONNX / YOLO / OCR models)]
    AG --> WL[(Watchlist file<br/>OFAC + UN)]
    AG -. optional .-> OS([OpenSanctions API])
    API --> DB[(MongoDB)]
    API --> FS[(Evidence storage<br/>local disk)]
```

The API and the agents run in the same Python process. The agent graph is an in-process library call, not a separate service. This keeps latency low (no image is passed over a network) and keeps deployment to a single container. Section 8 covers scaling.

## 2. Layers

```
backend/app
├── api/          HTTP only: routing, auth dependencies, response shaping
├── services/     use cases: VerificationService, DI container, model loading
├── agents/       LangGraph graphs (main + optional checks), 6 agents, pure decision policy
├── vision/       image algorithms: card detection, OCR adapters, faces, liveness (liveness.py), quality
├── extraction/   text algorithms: dates, MRZ, ID formats, layout-aware field extraction
├── screening/    watchlist screening: local OFAC + UN matcher, OpenSanctions client, name and date normalisation
├── db/           repository protocol + MongoDB + in-memory implementations
├── storage/      evidence-image storage
├── schemas/      Pydantic models = the API contract and the agent output format
└── core/         settings, errors, security, rate limiting, logging
```

Dependency rules:

- `api` → `services` → `agents` → `vision`, `extraction` and `screening`. Every layer may use `schemas` and `core`.
- `vision`, `extraction` and `screening` are plain functions and classes, independent of FastAPI and LangGraph. They are unit-tested in isolation.
- Agents receive their collaborators (a detector, OCR, a face toolkit, a liveness detector, a screening provider, a repository) through their constructors. Tests replace them with deterministic fakes; see [TDD.md](TDD.md).
- `services/container.py` is the single composition root. `build_container(settings, repository=, components=)` wires everything, and tests override any part of it.

## 3. Request flow: `POST /verifications`

A submission carries the document and, optionally, a selfie. Without a selfie the face-match agent still embeds the ID portrait, marks the comparison as skipped, and the decision policy sends the case to manual review; a selfie can be added later with the face-match check (§3.1). A submission can be processed in two ways, chosen by the `wait` query parameter. Both run the same pipeline.

- **`wait=true` (default, for API integrations):** the request blocks until every agent has finished and returns `201` with the result.
- **`wait=false` (used by the console's New verification page, which sends the document alone):** the request returns `202` at once with a progress token, the pipeline runs in a background task, and the client polls `GET /verifications/{id}/progress` to watch each agent finish.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Route + deps
    participant S as VerificationService
    participant DB as Repository
    participant G as LangGraph
    participant FS as FileStorage

    C->>R: multipart (document, optional selfie), ?wait=false
    R->>R: resolve principal (JWT / API key / anonymous), rate limit
    R->>S: start(Submission)
    S->>S: validate size, decode images (worker thread)
    S->>DB: insert {status: processing, progress: [], progress_token_hash}
    S-->>R: record + progress token
    R-->>C: 202 {id, status, progress_token, progress_url}
    par background task
        S->>G: astream(state, stream_mode=[updates, values])
        loop each agent that finishes
            G-->>S: update (one agent's result)
            S->>DB: append submitter-safe progress entry
        end
        S->>FS: save up to 3 JPEGs (document, portrait, selfie)
        S->>DB: update with results, hashed ID, embeddings
    and client polls about every 350 ms
        C->>R: GET /verifications/{id}/progress (X-Progress-Token)
        R->>S: progress(id, token)
        S->>DB: get record, compare token hash
        S-->>C: steps (pending, running, done), percent; the receipt with details once finished
    end
```

With `wait=true` the route calls `submit()` instead, which runs the same `_run()` coroutine inline and returns `201` with the receipt and the submitter's own details (anonymous) or the full detail (key or admin).

**Progress entries are submitter-safe.** `progress_entry()` stores, per finished agent, only an outcome and a short note. The progress view has four steps, one per main-graph agent. The document and face-match steps report an outcome at the same level of detail as the final receipt (the face step is `skipped` without a selfie); the fraud step only ever reports `completed`; the decision step reports the outcome and the receipt message. Liveness and screening are not part of it. The progress token is a random secret returned once in the `202` response; only its SHA-256 hash is stored, and a wrong token looks the same as an unknown id (`404`).

CPU-heavy work runs off the event loop, so the server keeps answering other requests, including progress polls, during a verification. Image decoding and saving use `asyncio.to_thread`. The vision agents are synchronous, and LangGraph runs synchronous nodes in its thread pool. The local watchlist search in the screening check runs in a worker thread too.

If the graph raises, which is unexpected because every agent contains its own errors, the record is marked `error` with the message, so a finished run never leaves a record in the `processing` state. Background tasks live in the API process: if the process stops while a `wait=false` submission is running, that record stays `processing`.

### 3.1 Optional checks: `POST /verifications/{id}/checks/{face_match|liveness|screening}`

```mermaid
sequenceDiagram
    autonumber
    participant C as Console or API-key client
    participant R as Route + deps
    participant S as VerificationService
    participant DB as Repository
    participant G as Check graph

    C->>R: POST .../checks/face_match (selfie), .../checks/liveness (1-5 frames) or .../checks/screening
    R->>R: TrustedDep: admin JWT or API key
    R->>S: run_check(id, name, frames or selfie)
    S->>S: check available? finished, decided, not reviewed? (else 409)
    S->>DB: get record and stored face and portrait embeddings
    S->>S: rebuild state: document, face_match, embeddings, earlier liveness or screening
    S->>G: ainvoke(state): check agent, then fraud, then decision
    G-->>S: check result, new flags, new decision, trace
    S->>DB: update check result, fraud, decision, status; append trace (face_match: also the selfie image and face embedding)
    S-->>C: 200 VerificationDetail
```

`run_check()` never runs OCR again: the stored document result is put back into the state. Liveness and screening leave the stored face match as it is; the face-match check compares a new selfie with the stored ID-portrait embedding (`portrait_embedding`), replaces the face match, stores the selfie image and makes the selfie's embedding the case's `face_embedding`. It is refused with `409` when the ID photo has no face. A check can be re-run; its result replaces the previous one, and its trace entries are appended. Every check is refused with `409` while the case is processing, when it has no decision, or once it has been reviewed (run checks before the manual review), and with `409 check_unavailable` when their component is unavailable.

## 4. Agent graph

```mermaid
flowchart TD
    S((START)) --> DOC[document_agent]
    DOC --> FM[face_match_agent]
    FM --> FR[fraud_agent]
    FR --> DEC[decision_agent]
    DEC --> E((END))
    S1((START)) --> FM1[face_match_agent] --> FR1[fraud_agent] --> DEC1[decision_agent] --> E1((END))
    S2((START)) --> LV[liveness_agent] --> FR2[fraud_agent] --> DEC2[decision_agent] --> E2((END))
    S3((START)) --> SC[screening_agent] --> FR3[fraud_agent] --> DEC3[decision_agent] --> E3((END))
```

- `build_verification_graph()` builds the main graph, which runs on every submission. It is linear: the face match needs the ID portrait the document agent found, the fraud agent needs both results, and the decision needs everything. A linear order also gives the progress view a clear sequence of steps.
- `build_check_graph(check_name, check_agent, agents)` builds one small graph per optional check: the check agent, then the same fraud and decision agents, which re-evaluate the case with the new evidence.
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
| Liveness detector | `MiniFasLivenessDetector` (if `face_antispoof_minifasnet_v2se.onnx` exists) → none | `live_probability(image, face) -> float` |

The screening provider is built separately, by `build_screening_provider()` in `screening/__init__.py`, from `SCREENING_PROVIDER`:

| Slot | Implementations | Interface |
|---|---|---|
| Screening provider | `LocalWatchlistProvider` (OFAC + UN file built by `scripts/download_watchlists.py`), `OpenSanctionsProvider` (hosted API), or none | `async screen(name, birth_date) -> list[WatchlistMatch]`, `health()` |

`GET /health` reports each slot's chosen implementation and whether it is available, including `liveness` and `watchlist_screening`. When a main-pipeline component is missing, the checks that depend on it return `passed: null` (not evaluated). The decision policy then routes the submission to manual review rather than rejecting the user. A missing liveness model or screening provider only makes that optional check unavailable (`409 check_unavailable`), and so does a missing face model for the face-match check; the console reads `/health` and disables the check's card with the reason.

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
| `document`, `face_match`, `fraud`, `decision` | objects | Agent outputs. See [the schemas](../backend/app/schemas/verification.py). `fraud` and `decision` are replaced when an optional check runs. |
| `liveness`, `screening` | objects or null | Optional check results, with `checked_at`; null until the check has run |
| `trace` | array | `{agent, started_at, duration_ms, status, summary}`; optional checks append their entries |
| `progress` | array | `{agent, outcome, note}` per finished agent, for the submitter's progress view. **Never returned** except through the progress endpoint. |
| `progress_token_hash` | string | SHA-256 of the progress token. **Never returned.** |
| `review` | object or null | `{reviewer, decision, notes, reviewed_at, previous_status}` |
| `images` | object | kind → storage key (internal; the API exposes URLs instead) |
| `id_number_hash` | string or null | HMAC-SHA256 of the normalised ID number. **Never returned.** |
| `face_embedding` | number[] or null | Selfie embedding (or the ID portrait's when there is no selfie face), used to detect face reuse and by the liveness check's identity comparison. **Never returned.** |
| `portrait_embedding` | number[] or null | ID-portrait embedding, used by the face-match check to compare a selfie added later. **Never returned.** |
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

`storage/files.py` writes `STORAGE_DIR/<verification-id>/<kind>.jpg`. At most three images are kept: the rectified document, the ID portrait and the selfie face crop (when a selfie was given, at submission or by the face-match check). Ids are validated against a strict pattern before any path is built, which rules out path traversal. To move evidence to object storage (S3 or GCS), implement the same `save`, `load` and `delete` methods.

## 7. Security architecture

| Concern | Mechanism | Location |
|---|---|---|
| Caller identity | `get_principal`: Bearer JWT (HS256), `X-API-Key`, or anonymous | `api/deps.py`, `core/security.py` |
| Authorisation | `AdminDep`, `TrustedDep` (key or admin), `SubmitterDep` (rate-limited, optional key requirement) | `api/deps.py` |
| Credential comparison | `hmac.compare_digest` for the admin password and API keys | `core/security.py` |
| Abuse | Sliding-window rate limiter per IP address or key; per-IP velocity flag in the fraud agent | `core/rate_limit.py`, `agents/fraud_agent.py` |
| Information leakage | Anonymous callers get a receipt and their own extracted data, with a coarse face-match label instead of scores; no thresholds, fraud flags, liveness or screening results (no tipping-off); the optional checks need an admin JWT or an API key; embeddings and hashes are stripped from every response | `services/verification_service.py` |
| Progress access | A random progress token per submission, stored as a SHA-256 hash and compared in constant time; a wrong token returns the same `404` as an unknown id; `Cache-Control: no-store` | `services/verification_service.py`, `api/routes/verifications.py` |
| Third-party data transfer | None by default. Only `SCREENING_PROVIDER=opensanctions` sends the name and date of birth (never an image) to OpenSanctions over HTTPS | `screening/opensanctions.py` |
| Secret hygiene | Startup refuses `ENVIRONMENT=production` with default secrets | `main.py`, `core/config.py` |
| Upload safety | Size limits, image decode validation, dimension caps, content-type check | `services/verification_service.py`, `vision/image_io.py` |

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

1. **Backend:** create the virtual environment, `pip install -r requirements.txt`, `python scripts/download_models.py`, `python scripts/download_watchlists.py`, and set production values in `backend/.env`: `ENVIRONMENT=production`, new secrets, `DATABASE_BACKEND=mongo`, `MONGO_URI`. Run the API with
   `uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2 --proxy-headers`,
   under a process manager such as systemd, NSSM on Windows, or supervisord, so it restarts on failure.
   Schedule `download_watchlists.py` to run daily (cron or Task Scheduler), followed by a restart of the API, because the watchlist is loaded once per process.
2. **Frontend:** `npm ci && npm run build`. Copy `frontend/dist/` to the web server.
3. **Web server:** serve `dist/` with a fallback to `index.html`; proxy `/api/` to `http://127.0.0.1:8000`; allow request bodies of about 20 MB (2 × `MAX_UPLOAD_MB` plus form overhead); set a read timeout of about 120 s, because the first request loads the models; and terminate HTTPS, which the browser camera requires.

Keep uvicorn bound to `127.0.0.1`, so the web server is its only client. `--proxy-headers` then takes the client IP from `X-Forwarded-For`, which uvicorn trusts from `127.0.0.1` by default. This lets the rate limiter and the velocity check see real client addresses.

### Scaling out

- **Stateless API replicas:** move records to MongoDB (already supported), evidence to object storage, and the rate limiter to Redis. After that, any replica can serve any request.
- **Throughput:** one verification takes about 1–3 CPU-seconds. Run `uvicorn --workers N` (one model copy per worker). `wait=false` already keeps the upload request short; for heavy traffic, or so that a restart cannot strand a running submission, move the graph behind a job queue (Celery, Arq) with webhooks.
- **Several workers and progress polls:** a `wait=false` submission runs in the worker that accepted it, but a progress poll can reach any worker, which reads the record from the repository. Use MongoDB whenever there is more than one worker; the in-memory repository is per process.
- **GPU:** `onnxruntime-gpu` and `paddlepaddle-gpu` are drop-in replacements. The agent code does not change.

## 9. Frontend architecture

```
src/
├── api/client.ts      only place that calls fetch; ApiError; token store
├── api/types.ts       mirrors backend schemas
├── auth/AuthContext   token state, /auth/me check, RequireAuth guard, auto-logout on 401
├── hooks/useCamera    getUserMedia lifecycle, un-mirrored JPEG capture, race-safe start/stop
├── pages/admin/*      Login, Dashboard (KPIs + charts + pipeline components), New verification (document → OCR result → face image),
│                      Verifications (table), Detail (evidence, review) with OptionalChecks (face-match, liveness and sanctions cards)
├── components/ui      Badge/StatusBadge (icon + colour + text), Card, ScoreBar, CheckList, AuthImage ...
└── components/charts  SVG charts with tooltips and table views; no chart library
```

- Routing: `react-router-dom` v7. The app is a single console: every `/admin/*` route except `/admin/login` is guarded by `RequireAuth`, and `/` and unknown paths redirect to `/admin`. There is no public applicant page; an operator runs verifications from the sidebar's **New verification** button (`/admin/new`).
- No global state library. Server state is fetched per page, and auth lives in a single context.
- The New verification page is OCR first. **Read document** submits the document alone with `wait=false` and the admin token, then polls the progress endpoint every 350 ms, so the operator is never left waiting on a blank screen: the document and fraud steps are shown, finished steps show their result, the running step has its own animated bar, pending steps are greyed out, and an overall bar shows the percentage. The OCR result panel then shows the extracted fields and checks next to the face-image step (upload, paste or camera): **Run face match** calls the face-match check and opens the case page; **Skip face match** opens it directly. `/admin/verifications/:id/face-match` reuses the page to add a face image later.
- The case page's **Optional checks** section has a Liveness card and a Sanctions card, plus a Face match card ("Add face image") when the face match was skipped. The Liveness and Sanctions cards each have their own button, a progress bar while they run, the result, and **Run again**. A card is disabled, with the reason, when `/health` reports its component unavailable, or when the case is processing or already reviewed. The Liveness card captures 3 frames, 250 ms apart, from the live camera; it has no upload option.
- Styling: one CSS file with design tokens. Light and dark themes follow `prefers-color-scheme`. The status colours are reserved for good, warning, serious and critical states, and are always paired with an icon and text.
