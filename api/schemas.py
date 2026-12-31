"""Typed Pydantic v2 schemas for the AutoTriage & Repro Factory REST API (Phase 5)."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from orchestrator.state import QAVerdict, ReproAttempt, TriageResult

DEFAULT_TENANT_ID = "default"

WorkspacePlan = Literal["Starter", "Pro", "Enterprise"]
IsolationModel = Literal["Pool", "Bridge", "Silo"]
ExecutionMode = Literal["cloud_demo", "live_sandbox"]

ReportStatus = Literal[
    "QUEUED",
    "TRIAGING",
    "REPRODUCING",
    "WRITING_TEST",
    "JUDGING",
    "DUPLICATE",
    "CONFIRMED",
    "NEEDS_HUMAN_TRIAGE",
    "FAILED",
]

ReportStage = Literal[
    "queued",
    "triage",
    "repro",
    "test_writer",
    "qa_judge",
    "verdict",
]

ArtifactKind = Literal[
    "report_md",
    "report_json",
    "test_spec",
    "screenshot",
    "trace",
    "video",
]

TERMINAL_REPORT_STATUSES: frozenset[str] = frozenset(
    {
        "DUPLICATE",
        "CONFIRMED",
        "NEEDS_HUMAN_TRIAGE",
        "FAILED",
    }
)


def normalize_terminal_status(raw_status: str) -> ReportStatus:
    """Normalize orchestrator final_status values into canonical API ReportStatus literals."""
    cleaned = raw_status.strip()
    upper = cleaned.upper().replace("-", "_")
    if upper == "DUPLICATE":
        return "DUPLICATE"
    if upper == "CONFIRMED":
        return "CONFIRMED"
    if upper == "NEEDS_HUMAN_TRIAGE":
        return "NEEDS_HUMAN_TRIAGE"
    if upper == "FAILED":
        return "FAILED"
    return "NEEDS_HUMAN_TRIAGE"


class CreateReportRequest(BaseModel):
    """Payload accepted by POST /api/v1/reports."""

    raw_report: str = Field(min_length=1, max_length=8000)
    target_url: str | None = None

    @field_validator("raw_report")
    @classmethod
    def _validate_raw_report(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("raw_report não pode ser vazio.")
        return cleaned

    @field_validator("target_url", mode="before")
    @classmethod
    def _normalize_empty_target_url(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            return cleaned
        return value

    @field_validator("target_url")
    @classmethod
    def _validate_target_url_scheme(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("target_url deve iniciar com http:// ou https:// e conter um host.")
        return value.rstrip("/")


class CreateReportResponse(BaseModel):
    """Immediate 202 Accepted payload returned when queueing a new report."""

    report_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    status: Literal["QUEUED"] = "QUEUED"
    target_url: str
    max_attempts: int = Field(ge=1)
    created_at: str


class HealthResponse(BaseModel):
    """Operational readiness and governance summary returned by GET /health."""

    status: Literal["ok"] = "ok"
    execution_mode: ExecutionMode = "live_sandbox"
    max_repro_attempts: int = Field(ge=1)
    target_app_url: str
    active_jobs: int = Field(ge=0)
    queued_jobs: int = Field(ge=0)


class PresetScenario(BaseModel):
    """Pre-configured canonical PDD scenario returned by GET /api/v1/presets."""

    id: str
    title: str
    short_description: str
    target_route: str
    raw_report: str
    expected_status: Literal["CONFIRMED", "DUPLICATE", "NEEDS_HUMAN_TRIAGE"]
    expected_behavior: str


class StageEvent(BaseModel):
    """Timestamped progress transition recorded during report execution."""

    status: ReportStatus
    stage: ReportStage
    message: str
    attempt: int = Field(default=0, ge=0)
    timestamp: str


class TokenUsageSummary(BaseModel):
    """Aggregated token consumption across all LLM calls of a report execution."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)


class ArtifactInfo(BaseModel):
    """Safe metadata descriptor for an execution artifact owned by a single report_id."""

    name: str
    kind: ArtifactKind
    media_type: str
    size_bytes: int = Field(ge=0)
    url: str


class ReportListItem(BaseModel):
    """Compact summary item returned by GET /api/v1/reports."""

    report_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    raw_report: str
    target_url: str
    status: ReportStatus
    current_stage: ReportStage
    is_terminal: bool
    severity: Literal["low", "medium", "high", "critical"] | None = None
    attempt_count: int = Field(default=0, ge=0)
    max_attempts: int = Field(ge=1)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    created_at: str
    updated_at: str


class ReportDetailResponse(BaseModel):
    """Full execution telemetry and evidence manifest returned by GET /api/v1/reports/{id}."""

    report_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    raw_report: str
    target_url: str
    status: ReportStatus
    current_stage: ReportStage
    is_terminal: bool
    stage_history: list[StageEvent] = Field(default_factory=list)
    triage: TriageResult | None = None
    attempts: list[ReproAttempt] = Field(default_factory=list)
    qa_verdict: QAVerdict | None = None
    attempt_count: int = Field(default=0, ge=0)
    max_attempts: int = Field(ge=1)
    token_usage: TokenUsageSummary = Field(default_factory=TokenUsageSummary)
    test_exit_code: int | None = None
    error: str | None = None
    artifacts: list[ArtifactInfo] = Field(default_factory=list)
    created_at: str
    updated_at: str


class WorkspaceSummary(BaseModel):
    """Multi-tenant workspace descriptor with live execution and token aggregates."""

    tenant_id: str
    name: str
    plan: WorkspacePlan
    isolation_model: IsolationModel
    description: str = ""
    runs_count: int = Field(default=0, ge=0)
    confirmed_count: int = Field(default=0, ge=0)
    duplicate_count: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    created_at: str


class EvalCategorySummary(BaseModel):
    """Per-category accuracy and efficiency breakdown from evals/results/latest.json."""

    total: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    accuracy: float = Field(default=0.0, ge=0.0, le=1.0)
    avg_attempts: float = Field(default=0.0, ge=0.0)
    avg_total_tokens: float = Field(default=0.0, ge=0.0)
    avg_latency_seconds: float = Field(default=0.0, ge=0.0)


class EvalMetricsSummary(BaseModel):
    """Aggregated benchmark metrics returned by GET /api/v1/evals/latest."""

    total_scenarios: int = Field(default=0, ge=0)
    passed_scenarios: int = Field(default=0, ge=0)
    overall_accuracy: float = Field(default=0.0, ge=0.0, le=1.0)
    real_bug_total: int = Field(default=0, ge=0)
    real_bug_confirmed: int = Field(default=0, ge=0)
    real_bug_confirmation_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    duplicate_total: int = Field(default=0, ge=0)
    duplicate_predicted: int = Field(default=0, ge=0)
    duplicate_true_positives: int = Field(default=0, ge=0)
    duplicate_precision: float = Field(default=0.0, ge=0.0, le=1.0)
    duplicate_early_exit_confirmed: int = Field(default=0, ge=0)
    duplicate_early_exit_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    healthy_total: int = Field(default=0, ge=0)
    healthy_false_positives: int = Field(default=0, ge=0)
    healthy_false_positive_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    vague_total: int = Field(default=0, ge=0)
    vague_safe_escalations: int = Field(default=0, ge=0)
    vague_safe_escalation_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    failed_scenarios: int = Field(default=0, ge=0)
    avg_attempts: float = Field(default=0.0, ge=0.0)
    avg_input_tokens: float = Field(default=0.0, ge=0.0)
    avg_output_tokens: float = Field(default=0.0, ge=0.0)
    avg_total_tokens: float = Field(default=0.0, ge=0.0)
    total_input_tokens: int = Field(default=0, ge=0)
    total_output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    avg_latency_seconds: float = Field(default=0.0, ge=0.0)
    total_duration_seconds: float = Field(default=0.0, ge=0.0)
    by_category: dict[str, EvalCategorySummary] = Field(default_factory=dict)


class EvalScenarioItem(BaseModel):
    """Single scenario execution entry from evals/results/latest.json."""

    id: str
    category: str
    title: str
    expected_status: str
    actual_status: str
    passed: bool
    attempt_count: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=4, ge=1)
    browser_sessions_opened: int = Field(default=0, ge=0)
    early_exit: bool = False
    false_positive: bool = False
    expected_duplicate_of_id: str | None = None
    duplicate_of_id: str | None = None
    qa_decision: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    latency_seconds: float = Field(default=0.0, ge=0.0)
    error: str | None = None


class EvalsLatestResponse(BaseModel):
    """Typed payload returned by GET /api/v1/evals/latest with safe missing-file fallback."""

    available: bool
    schema_version: str = "1.0"
    generated_at: str | None = None
    mode: Literal["mock", "live", "unavailable"] = "unavailable"
    dataset_path: str = "evals/dataset.json"
    target_url: str = ""
    max_attempts: int = Field(default=4, ge=1)
    delay_seconds: float = Field(default=0.0, ge=0.0)
    metrics: EvalMetricsSummary = Field(default_factory=EvalMetricsSummary)
    results: list[EvalScenarioItem] = Field(default_factory=list)


class VerdictDistribution(BaseModel):
    """Counts of executions grouped by terminal verdict and active work."""

    confirmed: int = Field(default=0, ge=0)
    duplicate: int = Field(default=0, ge=0)
    needs_human_triage: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    in_progress: int = Field(default=0, ge=0)


class TenantConsumptionSummary(BaseModel):
    """Token and run consumption metrics attributed to a single tenant."""

    tenant_id: str
    workspace_name: str
    plan: WorkspacePlan
    isolation_model: IsolationModel
    runs_count: int = Field(default=0, ge=0)
    confirmed_count: int = Field(default=0, ge=0)
    early_exit_count: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class GovernancePolicies(BaseModel):
    """Active platform guardrails and AI workload governance settings."""

    max_repro_attempts: int = Field(ge=1)
    strict_msgpack: bool = True
    sandbox_network: str = "sandbox-net (internal: true)"
    sandbox_timeout_seconds: int = Field(default=45, ge=1)
    qa_judge_context_isolation: bool = True
    path_traversal_defense: bool = True
    llm_primary_provider: str = "groq"
    llm_fallback_provider: str = "gemini"


class GovernanceAuditEvent(BaseModel):
    """Control Plane audit log item derived from report execution telemetry."""

    event_id: str
    timestamp: str
    tenant_id: str
    report_id: str
    action: str
    status: ReportStatus
    severity: Literal["low", "medium", "high", "critical"] | None = None
    attempt_count: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    summary: str


class GovernanceSummaryResponse(BaseModel):
    """Aggregated SaaS Control Plane payload returned by GET /api/v1/governance/summary."""

    generated_at: str
    total_runs: int = Field(default=0, ge=0)
    total_input_tokens: int = Field(default=0, ge=0)
    total_output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    early_exit_count: int = Field(default=0, ge=0)
    early_exit_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    verdict_distribution: VerdictDistribution = Field(default_factory=VerdictDistribution)
    tenant_consumption: list[TenantConsumptionSummary] = Field(default_factory=list)
    policies: GovernancePolicies
    recent_audit_events: list[GovernanceAuditEvent] = Field(default_factory=list)
