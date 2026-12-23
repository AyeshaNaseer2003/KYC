// TypeScript mirror of backend/app/schemas/*.py. Keep in sync with docs/API.md.

export type VerificationStatus = "processing" | "verified" | "rejected" | "manual_review" | "error";
export type RiskLevel = "low" | "medium" | "high";
export type Severity = "low" | "medium" | "high" | "critical";
export type StepResult = "passed" | "failed" | "review";
export type ImageKind = "document" | "document_face" | "selfie";

export interface ApiErrorBody {
  error: { code: string; message: string; details?: unknown };
}

// ---- auth ------------------------------------------------------------------
export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface MeResponse {
  username: string;
  role: string;
}

// ---- verification results ---------------------------------------------------
export interface CheckResult {
  code: string;
  label: string;
  passed: boolean | null; // null = could not be evaluated
  detail: string;
  score: number | null;
  weight: number;
}

export interface DocumentFields {
  full_name: string | null;
  id_number: string | null;
  date_of_birth: string | null;
  expiry_date: string | null;
  issue_date: string | null;
  nationality: string | null;
  sex: string | null;
  document_type: string | null;
}

export interface MrzInfo {
  format: "TD1" | "TD3";
  document_number: string;
  surname: string;
  given_names: string;
  nationality: string;
  birth_date: string | null;
  expiry_date: string | null;
  sex: string;
  checks: Record<string, boolean>;
  valid: boolean;
}

export interface DocumentResult {
  available: boolean;
  card_detected: boolean;
  card_detector: string;
  card_confidence: number;
  ocr_engine: string;
  ocr_lines: string[];
  ocr_mean_confidence: number | null;
  fields: DocumentFields;
  field_confidence: Record<string, number>;
  mrz: MrzInfo | null;
  face_found: boolean;
  checks: CheckResult[];
  score: number;
  passed: boolean;
}

export interface FaceMatchResult {
  available: boolean;
  model: string;
  document_face_found: boolean;
  selfie_face_found: boolean;
  /** False when the case was submitted without a face image (OCR only). */
  selfie_provided: boolean;
  similarity: number | null;
  threshold: number | null;
  matched: boolean | null;
  score: number;
  detail: string;
}

export interface LivenessResult {
  available: boolean;
  model: string;
  passed: boolean | null;
  /** Median probability, over the captured frames, that a live face was in front of the camera. */
  score: number | null;
  threshold: number | null;
  frames_evaluated: number;
  /** Whether the live face is the person in the verified selfie (null: not confirmed either way). */
  same_person: boolean | null;
  face_similarity: number | null;
  checked_at: string | null;
  detail: string;
}

export type WatchlistCategory = "sanctions" | "pep" | "watchlist";

export interface WatchlistMatch {
  list_name: string;
  category: WatchlistCategory;
  entry_id: string;
  listed_name: string;
  matched_name: string;
  score: number;
  birth_dates: string[];
  birth_date_match: boolean | null;
  programs: string[];
  url: string | null;
}

export interface ScreeningResult {
  status: "clear" | "potential_match" | "not_screened" | "error";
  provider: string;
  lists: string[];
  screened_name: string | null;
  matches: WatchlistMatch[];
  checked_at: string | null;
  detail: string;
}

export interface FraudFlag {
  code: string;
  severity: Severity;
  message: string;
  related_verification_ids: string[];
}

export interface FraudResult {
  flags: FraudFlag[];
  risk_score: number;
  risk_level: RiskLevel;
}

export interface ComponentScores {
  document: number;
  face_match: number;
  fraud_risk: number;
}

export interface DecisionResult {
  status: VerificationStatus;
  confidence: number;
  risk_level: RiskLevel;
  component_scores: ComponentScores;
  reasons: string[];
  summary: string;
  decided_by: "agent" | "reviewer";
}

export interface AgentTrace {
  agent: string;
  started_at: string;
  duration_ms: number;
  status: "ok" | "error";
  summary: string;
}

export interface ReviewInfo {
  reviewer: string;
  decision: VerificationStatus;
  notes: string;
  reviewed_at: string;
  previous_status: VerificationStatus;
}

export interface ClientInfo {
  ip: string | null;
  user_agent: string | null;
  channel: string;
  external_reference: string | null;
}

export interface VerificationDetail {
  id: string;
  status: VerificationStatus;
  created_at: string;
  updated_at: string;
  processing_ms: number | null;
  client: ClientInfo;
  document: DocumentResult | null;
  face_match: FaceMatchResult | null;
  liveness?: LivenessResult | null;
  screening?: ScreeningResult | null;
  fraud: FraudResult | null;
  decision: DecisionResult | null;
  trace: AgentTrace[];
  review: ReviewInfo | null;
  images: Partial<Record<ImageKind, string>>;
  error: string | null;
}

/** Coarse face-match result shown to end users instead of the similarity score. */
export type FaceMatchStrength = "strong" | "good" | "weak" | "no_match" | "not_compared" | "not_provided";

export interface CheckSummary {
  code: string;
  label: string;
  passed: boolean | null;
  detail: string;
}

/** The submitter's own data; only in the response to POST /verifications. */
export interface SubmissionDetails {
  fields: DocumentFields;
  ocr_text: string[];
  card_detected: boolean;
  checks: CheckSummary[];
  document_face_found: boolean;
  selfie_face_found: boolean;
  face_match: FaceMatchStrength;
  images: Partial<Record<"document" | "document_face" | "selfie", string>>; // JPEG data URLs
}

export interface VerificationReceipt {
  id: string;
  status: VerificationStatus;
  message: string;
  steps: { document: StepResult; face_match: StepResult } | null;
  created_at: string;
  processing_ms: number | null;
  details?: SubmissionDetails | null;
}

export interface VerificationListItem {
  id: string;
  status: VerificationStatus;
  created_at: string;
  full_name: string | null;
  id_number: string | null;
  confidence: number | null;
  risk_level: RiskLevel | null;
  flag_count: number;
  channel: string;
}

export interface VerificationPage {
  items: VerificationListItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface ListQuery {
  status?: VerificationStatus | "";
  q?: string;
  page?: number;
  page_size?: number;
}

// ---- stats & health ---------------------------------------------------------
export interface DailyCount {
  date: string;
  verified: number;
  rejected: number;
  manual_review: number;
  error: number;
}

export interface StatsResponse {
  total: number;
  by_status: Record<VerificationStatus, number>;
  pending_review: number;
  auto_decision_rate: number | null;
  average_confidence: number | null;
  average_processing_ms: number | null;
  daily: DailyCount[];
  top_flags: { code: string; count: number }[];
}

export interface ComponentHealth {
  name: string;
  available: boolean;
  detail: string;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  version: string;
  environment: string;
  database: string;
  components: Record<string, ComponentHealth>;
}

/** Live progress of one agent, as shown to the submitter. */
export interface ProgressStep {
  key: string;
  label: string;
  state: "pending" | "running" | "done";
  /** Liveness, screening and fraud steps only ever report "completed". */
  outcome: "passed" | "failed" | "review" | "completed" | "skipped" | null;
  note: string;
}

export interface VerificationProgress {
  id: string;
  status: VerificationStatus;
  percent: number;
  steps: ProgressStep[];
  /** Present once processing has finished. */
  result: VerificationReceipt | null;
}

/** 202 response to POST /verifications?wait=false. */
export interface SubmissionAccepted {
  id: string;
  status: VerificationStatus;
  created_at: string;
  progress_token: string;
  progress_url: string;
}
