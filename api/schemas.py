"""Typed Pydantic v2 schemas for the AutoTriage & Repro Factory REST API (Phase 5)."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from orchestrator.state import QAVerdict, ReproAttempt, TriageResult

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
    status: Literal["QUEUED"] = "QUEUED"
    target_url: str
    max_attempts: int = Field(ge=1)
    created_at: str


class HealthResponse(BaseModel):
    """Operational readiness and governance summary returned by GET /health."""

    status: Literal["ok"] = "ok"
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
