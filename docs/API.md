# KYC Sentinel: API reference and integration guide

- Base URL: `http://localhost:8000/api/v1` (configurable with `API_PREFIX`).
- Interactive docs: `http://localhost:8000/docs` (Swagger UI) and `/redoc`. FastAPI generates them from the same Pydantic models that define the responses.
- The source of truth for every response shape is [backend/app/schemas/](../backend/app/schemas/). The frontend mirrors these types in [frontend/src/api/types.ts](../frontend/src/api/types.ts).

## Contents

1. [Authentication](#1-authentication)
2. [Endpoint summary](#2-endpoint-summary)
3. [Endpoints](#3-endpoints)
4. [Errors](#4-errors)
5. [Connecting the frontend](#5-connecting-the-frontend)
6. [Integrating from your backend](#6-integrating-from-your-backend-partner-api)
7. [Versioning and compatibility](#7-versioning-and-compatibility)

---

## 1. Authentication

The API recognises three kinds of caller. The headers a request carries decide which one it is.

| Caller | How | Can do |
|---|---|---|
| **Anonymous** | No auth header | Submit verifications (receives a **receipt** with their own extracted data, but no scores), read a receipt |
| **API-key client** | `X-API-Key: <key>` | Everything anonymous callers can do, plus receive the **full result**, read any verification by id and download its images |
| **Admin** | `Authorization: Bearer <jwt>` | Everything: list and search, statistics, manual review, delete |

- **API keys** are configured with `API_KEYS=label:key,label2:key2`. The label is recorded as the channel (`api:<label>`) on every verification the key submits.
- **Admin JWTs** come from `POST /auth/login`. They are HS256-signed with `JWT_SECRET` and valid for `JWT_EXPIRES_MINUTES` (8 h by default).
- **Rate limiting:** `POST /verifications` allows `RATE_LIMIT_PER_MINUTE` requests per minute, per IP address for anonymous callers and per key for API-key clients.
- **`REQUIRE_API_KEY=true`** refuses anonymous submissions with `401 api_key_required`. Use it when only your backend should call the API.

> **Why anonymous callers get a receipt and not the full result.** If the end user could see scores, thresholds and fraud flags, an attacker could submit variations of a forgery until it just passes. The receipt gives the outcome and a per-step result. The response to the submission also carries `details`: what was read from the user's own ID, the document checks, and a coarse face-match strength instead of the similarity score.

## 2. Endpoint summary

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health` | none | Service, database and model status |
| `POST` | `/auth/login` | none | Exchange admin credentials for a JWT |
| `GET` | `/auth/me` | admin | Current admin identity |
| `POST` | `/verifications` | none / key / admin | Submit a document image and a selfie |
| `GET` | `/verifications` | admin | List, filter and search verifications |
| `GET` | `/verifications/{id}` | key / admin | Full result |
| `GET` | `/verifications/{id}/receipt` | none | End-user receipt (status only, no `details`) |
| `GET` | `/verifications/{id}/images/{kind}` | key / admin | Evidence image (JPEG) |
| `POST` | `/verifications/{id}/review` | admin | Record a manual decision |
| `DELETE` | `/verifications/{id}` | admin | Erase a record and its images |
| `GET` | `/stats?days=14` | admin | Dashboard statistics |

Every `{id}` is a lowercase UUID. A malformed id returns `422`; an unknown one returns `404`.

## 3. Endpoints

### `GET /health`

```json
{
  "status": "ok",
  "version": "1.0.0",
  "environment": "development",
  "database": "memory:up",
  "components": {
    "card_detector":    { "name": "opencv-contour", "available": true, "detail": "" },
    "ocr":              { "name": "rapidocr", "available": true, "detail": "" },
    "face_detector":    { "name": "yunet", "available": true, "detail": "" },
    "face_recognition": { "name": "sface", "available": true, "detail": "" }
  }
}
```

`status` is `degraded` when the database does not answer. Use this endpoint for load-balancer health checks, and to confirm which models are loaded.

### `POST /auth/login`

```http
POST /api/v1/auth/login
Content-Type: application/json

{ "username": "admin", "password": "admin123" }
```

```json
{ "access_token": "eyJhbGciOi...", "token_type": "bearer", "expires_in": 28800 }
```

Wrong credentials return `401 invalid_credentials`.

### `GET /auth/me`

Returns `{ "username": "admin", "role": "admin" }`. The frontend calls it at startup to check that a stored token is still valid.

### `POST /verifications`

`multipart/form-data` fields:

| Field | Type | Required | Notes |
|---|---|---|---|
| `document` | file | yes | Front of the ID card or passport photo page. JPEG, PNG or WebP; at most 8 MB; shortest side at least 120 px. |
| `selfie` | file | yes | A clear, front-facing photo of the person. Same formats and limits as `document`. If several faces are visible, the largest is used; if none is found, the submission goes to manual review. |
| `external_reference` | text, ≤ 100 chars | no | Your customer or application id; it is stored with the record. |

The request is synchronous: the response arrives when every agent has finished (typically 1–4 s on a CPU). The first request after a start can take longer while the models load; set `WARMUP_MODELS=true` to load them at startup instead.

**Response `201` for an anonymous caller (`VerificationReceipt`):**

```json
{
  "id": "8392d051-2f17-450a-abdf-d14f9163da78",
  "status": "manual_review",
  "message": "Your submission is being reviewed by our team. We will notify you shortly.",
  "steps": { "document": "passed", "face_match": "review" },
  "created_at": "2026-12-22T10:01:12.415Z",
  "processing_ms": 2512.4,
  "details": {
    "fields": {
      "full_name": "ALEX SAMPLE", "id_number": "12345-6789012-3",
      "date_of_birth": "1994-08-14", "issue_date": "2022-12-23", "expiry_date": "2032-12-20",
      "nationality": null, "sex": null, "document_type": "national_id"
    },
    "ocr_text": ["REPUBLIC OF DEMOLAND", "NATIONAL IDENTITY CARD", "Name", "ALEX SAMPLE", "..."],
    "card_detected": true,
    "checks": [
      { "code": "document_not_expired", "label": "Document is not expired", "passed": true, "detail": "valid until 2032-12-20" },
      { "code": "mrz_checksum", "label": "MRZ check digits are valid", "passed": null, "detail": "No MRZ on document" }
    ],
    "document_face_found": true,
    "selfie_face_found": true,
    "face_match": "weak",
    "images": {
      "document": "data:image/jpeg;base64,/9j/4AAQ...",
      "document_face": "data:image/jpeg;base64,/9j/4AAQ...",
      "selfie": "data:image/jpeg;base64,/9j/4AAQ..."
    }
  }
}
```

`status` is one of `verified`, `rejected`, `manual_review`, `error` or `processing`. Each value in `steps` is `passed`, `failed` or `review`.

`details` shows the user their own submission. It is `null` when the document could not be analysed.

- `face_match` is a coarse label: `strong`, `good`, `weak` (a reviewer will decide), `no_match`, or `not_compared` (no face found in one of the photos). The similarity score and threshold are never sent.
- When `mrz_checksum` or `mrz_consistency` fails, its `detail` is left empty, because it would say which field of a forged MRZ is wrong.
- `images` are downscaled JPEG data URLs, so a page can show them without authentication.
- `details` is returned **only** in this response, which is sent with `Cache-Control: no-store`. `GET /verifications/{id}/receipt` never includes it.

**Response `201` for an API-key or admin caller (`VerificationDetail`, abridged):**

```json
{
  "id": "8392d051-2f17-450a-abdf-d14f9163da78",
  "status": "verified",
  "created_at": "2026-12-22T10:01:12.415Z",
  "updated_at": "2026-12-22T10:01:14.927Z",
  "processing_ms": 2512.4,
  "client": { "ip": "203.0.113.7", "user_agent": "okhttp/4.12", "channel": "api:acme-bank", "external_reference": "CUST-1042" },
  "document": {
    "available": true,
    "card_detected": true, "card_detector": "opencv-contour", "card_confidence": 0.95,
    "ocr_engine": "rapidocr", "ocr_mean_confidence": 0.93,
    "fields": {
      "full_name": "ALEX SAMPLE", "id_number": "12345-6789012-3",
      "date_of_birth": "1994-08-14", "expiry_date": "2031-05-01", "issue_date": "2021-05-01",
      "nationality": "DEM", "sex": "M", "document_type": "ID"
    },
    "field_confidence": { "full_name": 0.97, "id_number": 0.99 },
    "mrz": { "format": "TD1", "document_number": "123456789", "valid": true, "checks": { "document_number": true, "birth_date": true, "expiry_date": true, "composite": true } },
    "face_found": true,
    "checks": [
      { "code": "document_not_expired", "label": "Document is not expired", "passed": true, "detail": "valid until 2031-05-01", "score": null, "weight": 3.0 },
      { "code": "mrz_checksum", "label": "MRZ check digits are valid", "passed": true, "detail": "...", "score": null, "weight": 2.0 }
    ],
    "score": 0.94, "passed": true
  },
  "face_match": { "available": true, "model": "sface", "document_face_found": true, "selfie_face_found": true,
                  "similarity": 0.767, "threshold": 0.363, "matched": true, "score": 1.0, "detail": "Faces match (similarity 0.767 >= 0.363)" },
  "fraud": { "flags": [], "risk_score": 0.0, "risk_level": "low" },
  "decision": {
    "status": "verified", "confidence": 0.98, "risk_level": "low",
    "component_scores": { "document": 0.94, "face_match": 1.0, "fraud_risk": 0.0 },
    "reasons": ["Document valid and the selfie matches the ID portrait"],
    "summary": "Verified automatically with 98% confidence. ...",
    "decided_by": "agent"
  },
  "trace": [
    { "agent": "document_agent", "started_at": "2026-12-22T10:01:12.42Z", "duration_ms": 1840.2, "status": "ok", "summary": "..." },
    { "agent": "face_match_agent", "...": "..." },
    { "agent": "fraud_agent", "...": "..." },
    { "agent": "decision_agent", "...": "..." }
  ],
  "review": null,
  "images": {
    "document": "/api/v1/verifications/8392d051-.../images/document",
    "document_face": "/api/v1/verifications/8392d051-.../images/document_face",
    "selfie": "/api/v1/verifications/8392d051-.../images/selfie"
  },
  "error": null
}
```

How to read the result:

- **`decision.status`** is the outcome to act on. `decision.reasons` lists every rule that fired, in plain language.
- **`decision.confidence`** (0–1) = 0.40·document + 0.45·face_match + 0.15·(1 − fraud_risk).
- **`checks[].passed`** can be `true`, `false` or `null`. `null` means *not evaluated*, for example when a model isn't installed or there was no MRZ to check. A `null` never counts as a failure.
- **`fraud.flags[]`** carry a `code` (for example `DUPLICATE_ID_DIFFERENT_FACE`), a `severity` (`low`, `medium`, `high` or `critical`) and `related_verification_ids` that point to the earlier submissions involved.
- The face embedding and the ID-number hash are **never** returned.

Errors this endpoint can return:

- `422 invalid_upload`: a corrupt or too-small image, or a file over the size limit.
- `422 validation_error`: a missing field, for example no `selfie`.
- `401 invalid_api_key`: an unknown API key.
- `401 api_key_required`: no key was sent while `REQUIRE_API_KEY=true`.
- `429 rate_limited`: too many requests.

### `GET /verifications` (admin)

| Query | Default | Notes |
|---|---|---|
| `status` | none | `verified`, `rejected`, `manual_review`, `error` or `processing` |
| `q` | none | Case-insensitive search on name, ID number or verification-id prefix |
| `page` | `1` | Starts at 1 |
| `page_size` | `20` | 1–100 |

```json
{
  "items": [
    { "id": "8392d051-...", "status": "manual_review", "created_at": "2026-12-22T10:01:12Z",
      "full_name": "ALEX SAMPLE", "id_number": "12345-6789012-3", "confidence": 0.61,
      "risk_level": "medium", "flag_count": 1, "channel": "web" }
  ],
  "total": 37, "page": 1, "page_size": 20
}
```

Newest first.

### `GET /verifications/{id}` (key or admin)

Returns the `VerificationDetail` shown above. Partners use it to poll for the result after a reviewer has decided a `manual_review` case.

### `GET /verifications/{id}/receipt` (public)

Returns the `VerificationReceipt` shown above, **without** `details`. A user's page can poll it to see when a review has finished. The unguessable UUID is the only capability it needs, and the receipt exposes nothing sensitive.

### `GET /verifications/{id}/images/{kind}` (key or admin)

`kind` is `document` (the rectified card), `document_face` (the ID portrait) or `selfie` (the face cropped from the selfie). The response is `image/jpeg` with `Cache-Control: private, no-store`. The URLs are listed in `VerificationDetail.images`.

### `POST /verifications/{id}/review` (admin)

```json
{ "decision": "verified", "notes": "Portrait matches; glare on MRZ caused the OCR miss." }
```

`decision` is `verified` or `rejected`; `notes` holds at most 2000 characters. The endpoint returns the updated `VerificationDetail`. In it, `review` contains `reviewer`, `decision`, `notes`, `reviewed_at` and `previous_status`, and `decision.decided_by` becomes `"reviewer"`. A record that is still `processing` returns `409 conflict`.

### `DELETE /verifications/{id}` (admin)

Returns `204 No Content`. It removes the record and its stored images. This is the right-to-erasure operation, and it cannot be undone.

### `GET /stats?days=14` (admin)

`days` can be 1–90.

```json
{
  "total": 37,
  "by_status": { "verified": 21, "rejected": 9, "manual_review": 7 },
  "pending_review": 7,
  "auto_decision_rate": 0.81,
  "average_confidence": 0.74,
  "average_processing_ms": 2210.5,
  "daily": [ { "date": "2026-12-21", "verified": 3, "rejected": 1, "manual_review": 2, "error": 0 } ],
  "top_flags": [ { "code": "STATIC_IMAGE_INJECTION", "count": 4 } ]
}
```

`auto_decision_rate` is the share of finished verifications that the agents decided without a human. The rate and the averages are `null` when there is no data.

## 4. Errors

Every error has the same shape:

```json
{ "error": { "code": "invalid_upload", "message": "'document' is too small (80x60); minimum side is 120px", "details": { "field": "document" } } }
```

| HTTP | `code` | When |
|---|---|---|
| 400 | `bad_request` | Generic client error |
| 401 | `unauthorized` | Admin or key authentication required but missing |
| 401 | `invalid_credentials` | Wrong username or password |
| 401 | `invalid_token` / `token_expired` | Bad or expired JWT. The frontend logs out on this. |
| 401 | `invalid_api_key` / `api_key_required` | Unknown key, or a key required by `REQUIRE_API_KEY` |
| 403 | `forbidden` | Authenticated, but not an admin (for example an API key calling `/stats`) |
| 404 | `not_found` | Unknown verification, image or route |
| 405 | `method_not_allowed` | Wrong HTTP method |
| 409 | `conflict` | Reviewing a record that is still processing |
| 422 | `invalid_upload` | Image or upload rules violated |
| 422 | `validation_error` | Request schema violated. `details` is a list of `{loc, msg}`. |
| 429 | `rate_limited` | `details.retry_after_seconds` says when to retry |

`401` responses carry `WWW-Authenticate: Bearer`.

## 5. Connecting the frontend

The React app talks to the API only through [frontend/src/api/client.ts](../frontend/src/api/client.ts). The rest of the UI imports `api.*` functions and the types from `types.ts`, and never calls `fetch` directly.

### 5.1 One setting: `VITE_API_BASE_URL`

```ts
// frontend/src/api/client.ts
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";
```

| Setup | `VITE_API_BASE_URL` | Backend `CORS_ORIGINS` | How requests flow |
|---|---|---|---|
| **Local development** (default) | `/api/v1` | not needed | Browser → Vite :5173 → proxy → FastAPI :8000 |
| **Production, single domain** | `/api/v1` | not needed | Browser → web server → `/api` proxied to uvicorn |
| **Separate API domain** | `https://kyc-api.example.com/api/v1` | `https://app.example.com` | Browser → API directly (CORS) |

**Development proxy** ([frontend/vite.config.ts](../frontend/vite.config.ts)). The browser only sees `localhost:5173`, so CORS never comes into play:

```ts
server: {
  proxy: { "/api": { target: process.env.VITE_PROXY_TARGET ?? "http://localhost:8000", changeOrigin: true } },
}
```

To use a backend on another port or host, run `VITE_PROXY_TARGET=http://192.168.1.20:8000 npm run dev`.

**Production on one domain.** A web server such as nginx, Caddy or IIS serves the built files from `frontend/dist/` and forwards `/api/` to uvicorn. Two settings matter: the upload size limit must allow a document and a selfie (2 × `MAX_UPLOAD_MB`, so about 20 MB), and unknown paths must fall back to `index.html` so client-side routes such as `/admin/verifications/...` work on reload. See [ARCHITECTURE.md §8](ARCHITECTURE.md#8-deployment).

**Separate domains.** Build with `VITE_API_BASE_URL=https://kyc-api.example.com/api/v1 npm run build`, and set `CORS_ORIGINS=https://app.example.com` on the backend. Credentials are sent in headers, not cookies, so `allow_credentials` stays off.

> The camera API (`getUserMedia`) only works on `https://` or `http://localhost`. To test on a phone, serve the frontend over HTTPS, for example with a tunnel or a reverse proxy that has a certificate.

### 5.2 The request wrapper

Every call goes through `request()`, which does four things:

1. Serialises objects as JSON, or passes `FormData` through untouched so the browser sets the multipart boundary.
2. Adds `Authorization: Bearer <token>` when `auth: true` and a token is stored.
3. Turns every non-2xx response into an `ApiError(status, code, message, details)`, read from the error envelope. A network failure becomes `ApiError(0, "network_error", ...)`.
4. Calls the registered `onUnauthorized` handler on a `401`. `AuthProvider` uses it to clear the token and redirect to the login page.

```ts
try {
  await api.reviewVerification(id, "verified", notes);
} catch (err) {
  if (err instanceof ApiError && err.code === "conflict") showMessage("Still processing - try again shortly");
}
```

### 5.3 Admin login and the JWT

```ts
const { access_token } = await api.login(username, password);
tokenStore.set(access_token);          // localStorage key "kyc.admin.token"
const me = await api.me();             // validates the token
```

[frontend/src/auth/AuthContext.tsx](../frontend/src/auth/AuthContext.tsx) checks a stored token at startup with `/auth/me`, and `RequireAuth` guards the `/admin/*` routes. Tokens are not refreshed: after `JWT_EXPIRES_MINUTES` the next call returns `401` and the user logs in again.

### 5.4 The verification flow (end user)

```ts
// 1. ID document: a File from <input type="file">, or a Blob from the rear camera
const document: Blob = documentFile;

// 2. Selfie: a File, or an un-mirrored JPEG Blob from the front camera (frontend/src/hooks/useCamera.ts)
const selfie: Blob = await camera.capture();

// 3. Submit as multipart
const receipt = await api.submitVerification({ document, selfie });
// receipt.status: "verified" | "rejected" | "manual_review" | ...
// receipt.details: fields, OCR text, checks, face-match strength and preview images
```

The result step of [frontend/src/pages/VerifyPage.tsx](../frontend/src/pages/VerifyPage.tsx) renders `receipt.details`: the straightened card with the extracted fields and the raw OCR text, the ID photo next to the selfie with a four-step strength meter (`MATCH_STRENGTH` in `lib/format.ts`), and the document checks.

Inside `submitVerification` the form is built like this. The field names must match the FastAPI parameters:

```ts
const form = new FormData();
form.append("document", document, "document.jpg");
form.append("selfie", selfie, "selfie.jpg");
if (externalReference) form.append("external_reference", externalReference);
```

The camera hook draws the `<video>` onto a canvas **without** flipping it. The selfie preview is mirrored with CSS only (`transform: scaleX(-1)`), which feels natural to the user; the uploaded image is the real, un-mirrored view. Face matching works either way.

### 5.5 Showing protected images

An `<img src>` cannot send an `Authorization` header, so evidence images are fetched as blobs and shown through object URLs. The `AuthImage` component in [frontend/src/components/ui.tsx](../frontend/src/components/ui.tsx) does this:

```ts
const blob = await api.getImage(detail.images.document);   // "/api/v1/verifications/{id}/images/document"
const url = URL.createObjectURL(blob);                      // <img src={url}>, revoked on unmount
```

### 5.6 Keeping the types in sync

[frontend/src/api/types.ts](../frontend/src/api/types.ts) mirrors [backend/app/schemas/](../backend/app/schemas/) field for field. When a schema changes, update both. To check against the live contract, compare with `http://localhost:8000/openapi.json`, or generate types from it with `npx openapi-typescript http://localhost:8000/openapi.json -o src/api/openapi.d.ts`.

## 6. Integrating from your backend (partner API)

The usual integration keeps the API key on your server:

```
Your app (browser or mobile) --photos--> Your backend --X-API-Key--> KYC Sentinel
                                              |
                                              +-- stores decision.status against your customer
```

1. Your client captures the document and the selfie and uploads them to your backend.
2. Your backend calls `POST /verifications` with the key and `external_reference=<your customer id>`.
3. Act on `decision.status`:
   - `verified`: continue onboarding.
   - `rejected`: stop, and show a generic message. Don't reveal the reasons; they help attackers.
   - `manual_review`: hold the account, and poll `GET /verifications/{id}` until `review` is set, for example every few minutes.

Turn on `REQUIRE_API_KEY=true` so that only your backend can submit.

**curl:**

```bash
API=http://localhost:8000/api/v1
KEY=sk_demo_change_me

curl -s -X POST $API/verifications -H "X-API-Key: $KEY" \
  -F document=@id_front.jpg \
  -F selfie=@selfie.jpg \
  -F external_reference=CUST-1042
```

**Python (httpx):**

```python
import httpx

API = "http://localhost:8000/api/v1"
headers = {"X-API-Key": "sk_demo_change_me"}

with httpx.Client(base_url=API, headers=headers, timeout=60) as client:
    with open("id_front.jpg", "rb") as doc, open("selfie.jpg", "rb") as selfie:
        result = client.post(
            "/verifications",
            files={"document": ("id.jpg", doc, "image/jpeg"), "selfie": ("selfie.jpg", selfie, "image/jpeg")},
            data={"external_reference": "CUST-1042"},
        ).raise_for_status().json()

    print(result["decision"]["status"], result["decision"]["confidence"])
    for reason in result["decision"]["reasons"]:
        print(" -", reason)
```

**Admin automation (Python):**

```python
token = httpx.post(f"{API}/auth/login", json={"username": "admin", "password": "..."}).json()["access_token"]
auth = {"Authorization": f"Bearer {token}"}
queue = httpx.get(f"{API}/verifications", params={"status": "manual_review"}, headers=auth).json()
```

## 7. Versioning and compatibility

- The API is versioned in the path (`/api/v1`). Within v1, fields are only ever **added**, so clients should ignore fields they don't know.
- New enum values, such as new fraud-flag codes or new check codes, can appear without a version change. Show unknown codes as-is; the frontend's `humanizeCode()` does this.
- A breaking change would be published as `/api/v2`, with v1 kept running in parallel during a migration window.
- **Pre-release change:** before the first release, liveness detection was removed. `POST /liveness/challenges` no longer exists, and `POST /verifications` takes a single `selfie` file instead of `selfie_frames` and `challenge_id`. Results no longer contain a `liveness` object or a `liveness` component score.
