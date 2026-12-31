export const DEFAULT_TENANT_ID = "default";
export const TENANT_STORAGE_KEY = "autotriage-tenant-id";

const RAW_API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").trim();
export const API_BASE_URL = RAW_API_BASE_URL.replace(/\/+$/, "");

export function resolveApiUrl(pathOrUrl: string): string {
  if (/^https?:\/\//i.test(pathOrUrl)) {
    return pathOrUrl;
  }
  const normalizedPath = pathOrUrl.startsWith("/") ? pathOrUrl : `/${pathOrUrl}`;
  return API_BASE_URL ? `${API_BASE_URL}${normalizedPath}` : normalizedPath;
}

export function getStoredTenantId(): string {
  if (typeof window === "undefined") {
    return DEFAULT_TENANT_ID;
  }
  try {
    const raw = window.localStorage.getItem(TENANT_STORAGE_KEY);
    const cleaned = raw?.trim().toLowerCase();
    return cleaned || DEFAULT_TENANT_ID;
  } catch {
    return DEFAULT_TENANT_ID;
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export type ExecutionMode = "cloud_demo" | "live_sandbox";

export interface HealthResponse {
  status: "ok";
  execution_mode?: ExecutionMode;
  max_repro_attempts: number;
  target_app_url: string;
  active_jobs: number;
  queued_jobs: number;
}

export type WorkspacePlan = "Starter" | "Pro" | "Enterprise";
export type IsolationModel = "Pool" | "Bridge" | "Silo";

export interface WorkspaceSummary {
  tenant_id: string;
  name: string;
  plan: WorkspacePlan;
  isolation_model: IsolationModel;
  description: string;
  runs_count: number;
  confirmed_count: number;
  duplicate_count: number;
  total_tokens: number;
  created_at: string;
}

export type ReportStatus =
  | "QUEUED"
  | "TRIAGING"
  | "REPRODUCING"
  | "WRITING_TEST"
  | "JUDGING"
  | "DUPLICATE"
  | "CONFIRMED"
  | "NEEDS_HUMAN_TRIAGE"
  | "FAILED";

export type ReportStage =
  | "queued"
  | "triage"
  | "repro"
  | "test_writer"
  | "qa_judge"
  | "verdict";

export type ArtifactKind =
  | "report_md"
  | "report_json"
  | "test_spec"
  | "screenshot"
  | "trace"
  | "video";

export type SeverityLevel = "low" | "medium" | "high" | "critical";

export const TERMINAL_REPORT_STATUSES: ReadonlySet<ReportStatus> = new Set([
  "DUPLICATE",
  "CONFIRMED",
  "NEEDS_HUMAN_TRIAGE",
  "FAILED",
]);

export interface PresetScenario {
  id: string;
  title: string;
  short_description: string;
  target_route: string;
  raw_report: string;
  expected_status: "CONFIRMED" | "DUPLICATE" | "NEEDS_HUMAN_TRIAGE";
  expected_behavior: string;
}

export interface CreateReportRequest {
  raw_report: string;
  target_url?: string | null;
}

export interface CreateReportResponse {
  report_id: string;
  tenant_id: string;
  status: "QUEUED";
  target_url: string;
  max_attempts: number;
  created_at: string;
}

export interface TriageResult {
  is_duplicate: boolean;
  duplicate_of_id: string | null;
  severity: SeverityLevel;
  target_route: string;
  hypothesis: string;
}

export interface ReproAttempt {
  attempt_number: number;
  reproduced: boolean;
  steps_executed: string[];
  console_errors: string[];
  network_errors: string[];
  observed_behavior: string;
  final_url: string | null;
}

export interface QAVerdict {
  decision: "CONFIRMED" | "RETRY" | "ESCALATE";
  reason: string;
  feedback_for_retry: string | null;
}

export interface StageEvent {
  status: ReportStatus;
  stage: ReportStage;
  message: string;
  attempt: number;
  timestamp: string;
}

export interface TokenUsageSummary {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  llm_calls: number;
}

export interface ArtifactInfo {
  name: string;
  kind: ArtifactKind;
  media_type: string;
  size_bytes: number;
  url: string;
}

export interface ReportListItem {
  report_id: string;
  tenant_id: string;
  raw_report: string;
  target_url: string;
  status: ReportStatus;
  current_stage: ReportStage;
  is_terminal: boolean;
  severity: SeverityLevel | null;
  attempt_count: number;
  max_attempts: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  created_at: string;
  updated_at: string;
}

export interface ReportDetailResponse {
  report_id: string;
  tenant_id: string;
  raw_report: string;
  target_url: string;
  status: ReportStatus;
  current_stage: ReportStage;
  is_terminal: boolean;
  stage_history: StageEvent[];
  triage: TriageResult | null;
  attempts: ReproAttempt[];
  qa_verdict: QAVerdict | null;
  attempt_count: number;
  max_attempts: number;
  token_usage: TokenUsageSummary;
  test_exit_code: number | null;
  error: string | null;
  artifacts: ArtifactInfo[];
  created_at: string;
  updated_at: string;
}

export interface EvalCategorySummary {
  total: number;
  passed: number;
  accuracy: number;
  avg_attempts: number;
  avg_total_tokens: number;
  avg_latency_seconds: number;
}

export interface EvalMetricsSummary {
  total_scenarios: number;
  passed_scenarios: number;
  overall_accuracy: number;
  real_bug_total: number;
  real_bug_confirmed: number;
  real_bug_confirmation_rate: number;
  duplicate_total: number;
  duplicate_predicted: number;
  duplicate_true_positives: number;
  duplicate_precision: number;
  duplicate_early_exit_confirmed: number;
  duplicate_early_exit_rate: number;
  healthy_total: number;
  healthy_false_positives: number;
  healthy_false_positive_rate: number;
  vague_total: number;
  vague_safe_escalations: number;
  vague_safe_escalation_rate: number;
  failed_scenarios: number;
  avg_attempts: number;
  avg_input_tokens: number;
  avg_output_tokens: number;
  avg_total_tokens: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  avg_latency_seconds: number;
  total_duration_seconds: number;
  by_category: Record<string, EvalCategorySummary>;
}

export interface EvalScenarioItem {
  id: string;
  category: string;
  title: string;
  expected_status: string;
  actual_status: string;
  passed: boolean;
  attempt_count: number;
  max_attempts: number;
  browser_sessions_opened: number;
  early_exit: boolean;
  false_positive: boolean;
  expected_duplicate_of_id: string | null;
  duplicate_of_id: string | null;
  qa_decision: string | null;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  llm_calls: number;
  latency_seconds: number;
  error: string | null;
}

export interface EvalsLatestResponse {
  available: boolean;
  schema_version: string;
  generated_at: string | null;
  mode: "mock" | "live" | "unavailable";
  dataset_path: string;
  target_url: string;
  max_attempts: number;
  delay_seconds: number;
  metrics: EvalMetricsSummary;
  results: EvalScenarioItem[];
}

export interface VerdictDistribution {
  confirmed: number;
  duplicate: number;
  needs_human_triage: number;
  failed: number;
  in_progress: number;
}

export interface TenantConsumptionSummary {
  tenant_id: string;
  workspace_name: string;
  plan: WorkspacePlan;
  isolation_model: IsolationModel;
  runs_count: number;
  confirmed_count: number;
  early_exit_count: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}

export interface GovernancePolicies {
  max_repro_attempts: number;
  strict_msgpack: boolean;
  sandbox_network: string;
  sandbox_timeout_seconds: number;
  qa_judge_context_isolation: boolean;
  path_traversal_defense: boolean;
  llm_primary_provider: string;
  llm_fallback_provider: string;
}

export interface GovernanceAuditEvent {
  event_id: string;
  timestamp: string;
  tenant_id: string;
  report_id: string;
  action: string;
  status: ReportStatus;
  severity: SeverityLevel | null;
  attempt_count: number;
  total_tokens: number;
  summary: string;
}

export interface GovernanceSummaryResponse {
  generated_at: string;
  total_runs: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  early_exit_count: number;
  early_exit_rate: number;
  verdict_distribution: VerdictDistribution;
  tenant_consumption: TenantConsumptionSummary[];
  policies: GovernancePolicies;
  recent_audit_events: GovernanceAuditEvent[];
}

function buildHeaders(tenantId?: string, extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const resolvedTenant = (tenantId?.trim().toLowerCase() || getStoredTenantId()).trim();
  headers.set("X-Tenant-ID", resolvedTenant || DEFAULT_TENANT_ID);
  return headers;
}

async function throwApiError(response: Response, url: string): Promise<never> {
  let detail = `HTTP ${response.status} ao consultar ${url}`;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body?.detail === "string" && body.detail.trim()) {
      detail = body.detail.trim();
    }
  } catch {
    // Keep fallback HTTP status message when body is not JSON.
  }
  throw new ApiError(response.status, detail);
}

async function fetchJson<T>(
  url: string,
  options?: RequestInit & { tenantId?: string },
): Promise<T> {
  const { tenantId, headers: customHeaders, ...rest } = options ?? {};
  const headers = buildHeaders(tenantId, customHeaders);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  const resolvedUrl = resolveApiUrl(url);
  const response = await fetch(resolvedUrl, {
    ...rest,
    headers,
  });
  if (!response.ok) {
    return throwApiError(response, resolvedUrl);
  }
  return (await response.json()) as T;
}

export function fetchLatestEvals(signal?: AbortSignal): Promise<EvalsLatestResponse> {
  return fetchJson<EvalsLatestResponse>("/api/v1/evals/latest", { signal });
}

export function fetchGovernanceSummary(
  auditLimit = 50,
  signal?: AbortSignal,
): Promise<GovernanceSummaryResponse> {
  const clamped = Math.max(1, Math.min(100, Math.trunc(auditLimit)));
  return fetchJson<GovernanceSummaryResponse>(
    `/api/v1/governance/summary?audit_limit=${clamped}`,
    { signal },
  );
}

export function fetchWorkspaces(signal?: AbortSignal): Promise<WorkspaceSummary[]> {
  return fetchJson<WorkspaceSummary[]>("/api/v1/workspaces", { signal });
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/health", { signal });
}

export async function warmupBackend(signal?: AbortSignal): Promise<void> {
  try {
    await fetch(resolveApiUrl("/health"), {
      method: "GET",
      signal,
      headers: { Accept: "application/json" },
    });
  } catch {
    // Silent background wakeup for cloud free-tier instances (e.g. Render cold start).
  }
}

export function fetchPresets(tenantId?: string, signal?: AbortSignal): Promise<PresetScenario[]> {
  return fetchJson<PresetScenario[]>("/api/v1/presets", { tenantId, signal });
}

export function listReports(
  tenantId: string,
  limit = 50,
  signal?: AbortSignal,
): Promise<ReportListItem[]> {
  const clamped = Math.max(1, Math.min(100, Math.trunc(limit)));
  return fetchJson<ReportListItem[]>(`/api/v1/reports?limit=${clamped}`, {
    tenantId,
    signal,
  });
}

export function createReport(
  payload: CreateReportRequest,
  tenantId: string,
  signal?: AbortSignal,
): Promise<CreateReportResponse> {
  return fetchJson<CreateReportResponse>("/api/v1/reports", {
    method: "POST",
    tenantId,
    signal,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

export function getReportDetail(
  reportId: string,
  tenantId: string,
  signal?: AbortSignal,
): Promise<ReportDetailResponse> {
  return fetchJson<ReportDetailResponse>(`/api/v1/reports/${encodeURIComponent(reportId)}`, {
    tenantId,
    signal,
  });
}

export async function fetchArtifactBlob(
  url: string,
  tenantId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const resolvedUrl = resolveApiUrl(url);
  const response = await fetch(resolvedUrl, {
    signal,
    headers: buildHeaders(tenantId),
  });
  if (!response.ok) {
    return throwApiError(response, resolvedUrl);
  }
  return response.blob();
}

export async function fetchArtifactText(
  url: string,
  tenantId: string,
  signal?: AbortSignal,
): Promise<string> {
  const resolvedUrl = resolveApiUrl(url);
  const response = await fetch(resolvedUrl, {
    signal,
    headers: buildHeaders(tenantId),
  });
  if (!response.ok) {
    return throwApiError(response, resolvedUrl);
  }
  return response.text();
}

export async function downloadArtifactFile(
  url: string,
  filename: string,
  tenantId: string,
): Promise<void> {
  const blob = await fetchArtifactBlob(url, tenantId);
  const objectUrl = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.setTimeout(() => {
      URL.revokeObjectURL(objectUrl);
    }, 1000);
  }
}
