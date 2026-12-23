// Typed HTTP client for the KYC Sentinel API. Every backend call goes through here.
// See docs/API.md -> "Connecting the frontend".

import type {
  HealthResponse,
  ListQuery,
  MeResponse,
  StatsResponse,
  SubmissionAccepted,
  TokenResponse,
  VerificationDetail,
  VerificationPage,
  VerificationProgress,
  VerificationReceipt,
} from "./types";

export const API_BASE_URL: string = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api/v1";
const TOKEN_KEY = "kyc.admin.token";

/** Error thrown for every non-2xx response, carrying the backend's error envelope. */
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export const tokenStore = {
  get: (): string | null => localStorage.getItem(TOKEN_KEY),
  set: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

/** Called when an authenticated request returns 401, so the UI can log out. */
let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler;
}

type RequestOptions = {
  method?: string;
  body?: BodyInit | object;
  auth?: boolean;
  signal?: AbortSignal;
  headers?: Record<string, string>;
};

async function request<T>(
  path: string,
  { method = "GET", body, auth = false, signal, headers: extraHeaders = {} }: RequestOptions = {},
): Promise<T> {
  const headers: Record<string, string> = { ...extraHeaders };
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body; // the browser sets the multipart boundary itself
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const token = tokenStore.get();
  if (auth && token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { method, headers, body: payload, signal });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "network_error", "Cannot reach the verification server. Is the backend running?");
  }
  if (response.status === 401 && auth) onUnauthorized();
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  const type = response.headers.get("content-type") ?? "";
  return (type.includes("application/json") ? response.json() : response.blob()) as Promise<T>;
}

async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json();
    if (body?.error) return new ApiError(response.status, body.error.code, body.error.message, body.error.details);
  } catch {
    /* not JSON */
  }
  return new ApiError(response.status, "http_error", `${response.status} ${response.statusText}`);
}

export function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export interface SubmitVerificationInput {
  document: Blob;
  /** Optional: without it only the document is checked; a face match can be added later. */
  selfie?: Blob | null;
  externalReference?: string;
}

export const api = {
  health: () => request<HealthResponse>("/health"),

  // ---- auth
  login: (username: string, password: string) =>
    request<TokenResponse>("/auth/login", { method: "POST", body: { username, password } }),
  me: () => request<MeResponse>("/auth/me", { auth: true }),

  // ---- new verification (console)
  /** Non-blocking submission as the signed-in user: returns at once; follow it with getProgress. */
  startVerification: ({ document, selfie, externalReference }: SubmitVerificationInput) => {
    const form = new FormData();
    form.append("document", document, "document.jpg");
    if (selfie) form.append("selfie", selfie, "selfie.jpg");
    if (externalReference) form.append("external_reference", externalReference);
    return request<SubmissionAccepted>("/verifications?wait=false", { method: "POST", body: form, auth: true });
  },
  getProgress: (id: string, token: string, signal?: AbortSignal) =>
    request<VerificationProgress>(`/verifications/${id}/progress`, { headers: { "X-Progress-Token": token }, signal }),
  getReceipt: (id: string) => request<VerificationReceipt>(`/verifications/${id}/receipt`),

  // ---- admin
  listVerifications: ({ status, q, page = 1, page_size = 20 }: ListQuery = {}, signal?: AbortSignal) =>
    request<VerificationPage>(`/verifications${buildQuery({ status, q, page, page_size })}`, { auth: true, signal }),
  getVerification: (id: string) => request<VerificationDetail>(`/verifications/${id}`, { auth: true }),
  /** Adds a face image to a case and compares it with the photo on the ID. */
  runFaceMatchCheck: (id: string, selfie: Blob) => {
    const form = new FormData();
    form.append("selfie", selfie, "selfie.jpg");
    return request<VerificationDetail>(`/verifications/${id}/checks/face_match`, { method: "POST", body: form, auth: true });
  },
  /** Optional check: frames captured live from the camera, scored for spoofing and identity. */
  runLivenessCheck: (id: string, frames: Blob[]) => {
    const form = new FormData();
    frames.forEach((frame, i) => form.append("frames", frame, `frame-${i}.jpg`));
    return request<VerificationDetail>(`/verifications/${id}/checks/liveness`, { method: "POST", body: form, auth: true });
  },
  /** Optional check: the extracted name and date of birth against the sanctions lists. */
  runScreeningCheck: (id: string) =>
    request<VerificationDetail>(`/verifications/${id}/checks/screening`, { method: "POST", auth: true }),
  reviewVerification: (id: string, decision: "verified" | "rejected", notes: string) =>
    request<VerificationDetail>(`/verifications/${id}/review`, { method: "POST", body: { decision, notes }, auth: true }),
  deleteVerification: (id: string) => request<void>(`/verifications/${id}`, { method: "DELETE", auth: true }),
  getStats: (days = 14) => request<StatsResponse>(`/stats${buildQuery({ days })}`, { auth: true }),

  /** Evidence images need the bearer token, so they are fetched as blobs (an <img src> cannot send headers). */
  getImage: (url: string) => {
    const path = url.startsWith(API_BASE_URL) ? url.slice(API_BASE_URL.length) : url.replace(/^\/api\/v1/, "");
    return request<Blob>(path, { auth: true });
  },
};
