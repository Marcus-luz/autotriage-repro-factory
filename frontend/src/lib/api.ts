export interface HealthResponse {
  status: "ok";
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

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: {
      Accept: "application/json",
      ...init?.headers,
    },
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} ao consultar ${url}`);
  }
  return (await response.json()) as T;
}

export function fetchLatestEvals(signal?: AbortSignal): Promise<EvalsLatestResponse> {
  return fetchJson<EvalsLatestResponse>("/api/v1/evals/latest", { signal });
}

export function fetchWorkspaces(signal?: AbortSignal): Promise<WorkspaceSummary[]> {
  return fetchJson<WorkspaceSummary[]>("/api/v1/workspaces", { signal });
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/health", { signal });
}
