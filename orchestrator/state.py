"""Typed Pydantic v2 contracts and LangGraph state definition (Phase 3)."""

from __future__ import annotations

import operator
import os
from typing import Annotated, ClassVar, Literal, TypedDict

from pydantic import BaseModel, Field, field_validator, model_validator

DEFAULT_MAX_REPRO_ATTEMPTS = 4
DEFAULT_TARGET_APP_URL = "http://127.0.0.1:3000"


class TriageResult(BaseModel):
    """Structured triage decision emitted by the Triage Agent."""

    is_duplicate: bool
    duplicate_of_id: str | None = None
    severity: Literal["low", "medium", "high", "critical"]
    target_route: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)

    @field_validator("target_route")
    @classmethod
    def _normalize_target_route(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return "/"
        if not cleaned.startswith("/"):
            return f"/{cleaned}"
        return cleaned

    @field_validator("hypothesis")
    @classmethod
    def _strip_hypothesis(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("hypothesis não pode ser vazia.")
        return cleaned

    @model_validator(mode="after")
    def _normalize_duplicate_fields(self) -> TriageResult:
        if self.duplicate_of_id is not None:
            cleaned = self.duplicate_of_id.strip()
            self.duplicate_of_id = cleaned or None
        return self


class ReproAttempt(BaseModel):
    """Structured summary of a single browser reproduction attempt."""

    attempt_number: int = Field(ge=1)
    reproduced: bool
    steps_executed: list[str] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    network_errors: list[str] = Field(default_factory=list)
    observed_behavior: str = ""
    final_url: str | None = None


class TestArtifact(BaseModel):
    """Generated scratch test code and sandbox execution result from Test Writer Agent."""

    __test__: ClassVar[bool] = False

    test_filename: str = Field(min_length=1)
    spec_path: str = Field(min_length=1)
    test_code: str = Field(min_length=1)
    target_url: str = Field(min_length=1)
    run_id: str | None = None
    exit_code: int
    timed_out: bool = False
    duration_seconds: float = Field(default=0.0, ge=0.0)
    stdout: str = ""
    stderr: str = ""
    artifacts_dir: str | None = None
    trace_path: str | None = None
    video_path: str | None = None
    screenshot_path: str | None = None


class QAVerdict(BaseModel):
    """Independent verdict emitted by the isolated QA Judge Agent."""

    decision: Literal["CONFIRMED", "RETRY", "ESCALATE"]
    reason: str = Field(min_length=1)
    feedback_for_retry: str | None = None

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason não pode ser vazio.")
        return cleaned

    @model_validator(mode="after")
    def _normalize_feedback(self) -> QAVerdict:
        if self.feedback_for_retry is not None:
            cleaned = self.feedback_for_retry.strip()
            self.feedback_for_retry = cleaned or None
        return self


class LLMCallMetadata(BaseModel):
    """Execution metadata and token usage for a single LLM invocation."""

    agent: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    fallback_used: bool = False


class FactoryState(TypedDict):
    """Shared typed LangGraph state for the AutoTriage & Repro Factory workflow."""

    report_id: str
    raw_report: str
    target_url: str
    max_attempts: int
    triage: TriageResult | None
    attempts: Annotated[list[ReproAttempt], operator.add]
    attempt_count: int  # Hard Limit: max 4 (MAX_REPRO_ATTEMPTS)
    test_artifact: TestArtifact | None
    generated_spec_path: str | None
    test_exit_code: int | None
    test_stdout: str | None
    test_stderr: str | None
    trace_path: str | None
    video_path: str | None
    screenshot_path: str | None
    qa_verdict: QAVerdict | None
    final_status: str
    published_report_json: str | None
    published_report_md: str | None
    input_tokens: Annotated[int, operator.add]
    output_tokens: Annotated[int, operator.add]
    total_tokens: Annotated[int, operator.add]
    llm_calls: Annotated[list[LLMCallMetadata], operator.add]


def resolve_max_repro_attempts(explicit: int | None = None) -> int:
    """Resolve the deterministic hard limit for reproduction attempts."""
    if explicit is not None:
        if explicit < 1:
            raise ValueError("max_attempts deve ser >= 1.")
        return explicit

    raw_env = os.environ.get("MAX_REPRO_ATTEMPTS", "").strip()
    if not raw_env:
        return DEFAULT_MAX_REPRO_ATTEMPTS
    try:
        parsed = int(raw_env)
    except ValueError:
        return DEFAULT_MAX_REPRO_ATTEMPTS
    return max(1, parsed)


def create_initial_state(
    report_id: str,
    raw_report: str,
    *,
    target_url: str | None = None,
    max_attempts: int | None = None,
) -> FactoryState:
    """Create a fully initialized FactoryState ready for LangGraph execution."""
    cleaned_report_id = report_id.strip()
    cleaned_raw_report = raw_report.strip()
    if not cleaned_report_id:
        raise ValueError("report_id não pode ser vazio.")
    if not cleaned_raw_report:
        raise ValueError("raw_report não pode ser vazio.")

    resolved_url = (
        target_url.strip()
        if isinstance(target_url, str) and target_url.strip()
        else os.environ.get("TARGET_APP_URL", DEFAULT_TARGET_APP_URL).strip()
        or DEFAULT_TARGET_APP_URL
    )
    resolved_max_attempts = resolve_max_repro_attempts(max_attempts)

    return FactoryState(
        report_id=cleaned_report_id,
        raw_report=cleaned_raw_report,
        target_url=resolved_url.rstrip("/"),
        max_attempts=resolved_max_attempts,
        triage=None,
        attempts=[],
        attempt_count=0,
        test_artifact=None,
        generated_spec_path=None,
        test_exit_code=None,
        test_stdout=None,
        test_stderr=None,
        trace_path=None,
        video_path=None,
        screenshot_path=None,
        qa_verdict=None,
        final_status="QUEUED",
        published_report_json=None,
        published_report_md=None,
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        llm_calls=[],
    )
