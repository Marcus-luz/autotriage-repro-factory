"""Async SQLite persistence store with strict per-operation connection isolation."""

from __future__ import annotations

import json
import os
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import aiosqlite

from api.schemas import (
    DEFAULT_TENANT_ID,
    TERMINAL_REPORT_STATUSES,
    ArtifactInfo,
    GovernanceAuditEvent,
    GovernancePolicies,
    GovernanceSummaryResponse,
    IsolationModel,
    ReportDetailResponse,
    ReportListItem,
    ReportStage,
    ReportStatus,
    StageEvent,
    TenantConsumptionSummary,
    TokenUsageSummary,
    VerdictDistribution,
    WorkspacePlan,
    WorkspaceSummary,
)
from orchestrator.mcp_client import REPO_ROOT
from orchestrator.state import QAVerdict, ReproAttempt, TriageResult

DEFAULT_FACTORY_DB_REL = "data/factory.db"

SEED_WORKSPACES: tuple[tuple[str, str, WorkspacePlan, IsolationModel, str], ...] = (
    (
        "default",
        "Acme E-commerce",
        "Pro",
        "Pool",
        "Workspace principal de demonstração para o fluxo de e-commerce e triagem automatizada.",
    ),
    (
        "fintech-sandbox",
        "PampaPay Fintech",
        "Enterprise",
        "Bridge",
        "Ambiente regulado com isolamento Bridge e telemetria dedicada de auditoria.",
    ),
    (
        "demo-qa",
        "Demo QA Lab",
        "Starter",
        "Pool",
        "Laboratório aberto de QA para validação rápida em Free Tier LLM.",
    ),
)

_SECRET_ENV_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)
_SECRET_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgsk_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|authorization)\s*([:=])\s*([^\s,;\"']+)"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}\b"),
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def sanitize_error_message(error: BaseException | str, *, max_length: int = 280) -> str:
    """Produce a concise, single-line error message stripped of secrets and credentials."""
    raw = str(error) if not isinstance(error, str) else error
    cleaned = " ".join(raw.split()).strip()
    if not cleaned:
        cleaned = (
            type(error).__name__ if isinstance(error, BaseException) else "Erro interno de execução"
        )

    for env_key in _SECRET_ENV_KEYS:
        secret_val = os.environ.get(env_key, "").strip()
        if len(secret_val) >= 6 and secret_val in cleaned:
            cleaned = cleaned.replace(secret_val, "[REDACTED]")

    cleaned = _SECRET_TOKEN_PATTERNS[0].sub("gsk_[REDACTED]", cleaned)
    cleaned = _SECRET_TOKEN_PATTERNS[1].sub("AIza[REDACTED]", cleaned)
    cleaned = _SECRET_TOKEN_PATTERNS[2].sub(r"\1\2[REDACTED]", cleaned)
    cleaned = _SECRET_TOKEN_PATTERNS[3].sub("Bearer [REDACTED]", cleaned)

    if len(cleaned) > max_length:
        return f"{cleaned[: max_length - 3].rstrip()}..."
    return cleaned


def resolve_factory_db_path(explicit_db: str | Path | None = None) -> Path:
    """Resolve SQLite database path from explicit argument, FACTORY_DB_PATH, or DATABASE_URL."""
    candidate: Path | None = None

    if explicit_db is not None and str(explicit_db).strip():
        candidate = Path(str(explicit_db).strip())
    else:
        factory_env = os.environ.get("FACTORY_DB_PATH", "").strip()
        if factory_env:
            candidate = Path(factory_env)
        else:
            db_url = os.environ.get("DATABASE_URL", "").strip()
            if db_url.startswith("sqlite:///"):
                raw_path = db_url.removeprefix("sqlite:///").strip()
                if raw_path and raw_path != ":memory:":
                    candidate = Path(raw_path)

    if candidate is None:
        candidate = REPO_ROOT / DEFAULT_FACTORY_DB_REL
    elif not candidate.is_absolute():
        candidate = REPO_ROOT / candidate

    resolved = candidate.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


@dataclass(frozen=True)
class StoredReportRecord:
    """Internal representation combining public report detail with owned artifact path map."""

    detail: ReportDetailResponse
    artifact_map: dict[str, str]


class ReportStore:
    """Async SQLite repository opening and closing an isolated connection per operation."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = resolve_factory_db_path(db_path)

    @property
    def db_path(self) -> Path:
        return self._db_path

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(str(self._db_path), timeout=15.0) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA busy_timeout=5000;")
            await conn.execute("PRAGMA foreign_keys=ON;")
            yield conn

    async def initialize(self) -> None:
        """Create workspaces/api_reports schemas, migrate tenant_id safely, and seed workspaces."""
        seed_timestamp = utc_now_iso()
        async with self._connect() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    tenant_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    plan TEXT NOT NULL,
                    isolation_model TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            for tenant_id, name, plan, isolation_model, description in SEED_WORKSPACES:
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO workspaces (
                        tenant_id,
                        name,
                        plan,
                        isolation_model,
                        description,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (tenant_id, name, plan, isolation_model, description, seed_timestamp),
                )

            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_reports (
                    report_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    raw_report TEXT NOT NULL,
                    target_url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_stage TEXT NOT NULL,
                    severity TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    llm_calls_count INTEGER NOT NULL DEFAULT 0,
                    test_exit_code INTEGER,
                    triage_json TEXT,
                    attempts_json TEXT NOT NULL DEFAULT '[]',
                    qa_verdict_json TEXT,
                    stage_history_json TEXT NOT NULL DEFAULT '[]',
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    artifact_map_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

            # Safe idempotent migration for pre-existing SQLite databases lacking tenant_id.
            async with conn.execute("PRAGMA table_info(api_reports);") as cursor:
                column_rows = await cursor.fetchall()
            existing_columns = {str(col["name"]) for col in column_rows}
            if "tenant_id" not in existing_columns:
                await conn.execute(
                    "ALTER TABLE api_reports ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default';"
                )

            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_api_reports_created_at
                ON api_reports (created_at DESC);
                """
            )
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_api_reports_tenant_created_at
                ON api_reports (tenant_id, created_at DESC);
                """
            )
            await conn.commit()

    async def count_reports(self) -> int:
        """Return total number of persisted report executions across all workspaces."""
        async with (
            self._connect() as conn,
            conn.execute("SELECT COUNT(*) AS cnt FROM api_reports;") as cursor,
        ):
            row = await cursor.fetchone()
        return int(row["cnt"] or 0) if row is not None else 0

    async def insert_seeded_report(
        self,
        *,
        report_id: str,
        tenant_id: str,
        raw_report: str,
        target_url: str,
        status: ReportStatus,
        current_stage: ReportStage,
        attempt_count: int,
        max_attempts: int,
        triage: TriageResult | None,
        attempts: list[ReproAttempt],
        qa_verdict: QAVerdict | None,
        stage_history: list[StageEvent],
        input_tokens: int,
        output_tokens: int,
        total_tokens: int,
        llm_calls_count: int,
        test_exit_code: int | None,
        artifacts: list[ArtifactInfo],
        artifact_map: Mapping[str, str],
        created_at: str,
        updated_at: str,
    ) -> bool:
        """Idempotently insert a pre-completed demo report record (no-op if report_id exists)."""
        resolved_tenant = tenant_id.strip() or DEFAULT_TENANT_ID
        async with self._connect() as conn:
            cursor = await conn.execute(
                """
                INSERT OR IGNORE INTO api_reports (
                    report_id,
                    tenant_id,
                    raw_report,
                    target_url,
                    status,
                    current_stage,
                    severity,
                    attempt_count,
                    max_attempts,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    llm_calls_count,
                    test_exit_code,
                    triage_json,
                    attempts_json,
                    qa_verdict_json,
                    stage_history_json,
                    artifacts_json,
                    artifact_map_json,
                    error,
                    created_at,
                    updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, NULL, ?, ?
                );
                """,
                (
                    report_id,
                    resolved_tenant,
                    raw_report,
                    target_url,
                    status,
                    current_stage,
                    triage.severity if triage is not None else None,
                    attempt_count,
                    max_attempts,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    llm_calls_count,
                    test_exit_code,
                    triage.model_dump_json() if triage is not None else None,
                    _dumps_models(attempts),
                    qa_verdict.model_dump_json() if qa_verdict is not None else None,
                    _dumps_models(stage_history),
                    _dumps_models(artifacts),
                    json.dumps(dict(artifact_map), ensure_ascii=False),
                    created_at,
                    updated_at,
                ),
            )
            await conn.commit()
            return int(cursor.rowcount or 0) > 0

    async def reconcile_orphaned_jobs(
        self,
        *,
        reason: str = "Execução órfã interrompida em reinicialização anterior da API.",
    ) -> int:
        """Mark any pre-existing non-terminal jobs as FAILED cleanly on startup/shutdown."""
        safe_reason = sanitize_error_message(reason)
        now_iso = utc_now_iso()
        placeholders = ", ".join("?" for _ in TERMINAL_REPORT_STATUSES)
        terminal_params = tuple(sorted(TERMINAL_REPORT_STATUSES))

        async with self._connect() as conn:
            async with conn.execute(
                f"""
                SELECT report_id, attempt_count, stage_history_json
                FROM api_reports
                WHERE status NOT IN ({placeholders});
                """,
                terminal_params,
            ) as cursor:
                rows = await cursor.fetchall()

            if not rows:
                return 0

            for row in rows:
                history = _loads_stage_history(row["stage_history_json"])
                history.append(
                    StageEvent(
                        status="FAILED",
                        stage="verdict",
                        message=safe_reason,
                        attempt=int(row["attempt_count"] or 0),
                        timestamp=now_iso,
                    )
                )
                await conn.execute(
                    """
                    UPDATE api_reports
                    SET status = 'FAILED',
                        current_stage = 'verdict',
                        error = ?,
                        stage_history_json = ?,
                        updated_at = ?
                    WHERE report_id = ?;
                    """,
                    (
                        safe_reason,
                        _dumps_models(history),
                        now_iso,
                        str(row["report_id"]),
                    ),
                )
            await conn.commit()
            return len(rows)

    async def create_report(
        self,
        *,
        report_id: str,
        raw_report: str,
        target_url: str,
        max_attempts: int,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> ReportDetailResponse:
        """Insert a new QUEUED report execution record scoped to tenant_id."""
        now_iso = utc_now_iso()
        resolved_tenant = tenant_id.strip() or DEFAULT_TENANT_ID
        initial_event = StageEvent(
            status="QUEUED",
            stage="queued",
            message="Relato recebido e aguardando slot no executor da fábrica.",
            attempt=0,
            timestamp=now_iso,
        )
        history_json = _dumps_models([initial_event])

        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO api_reports (
                    report_id,
                    tenant_id,
                    raw_report,
                    target_url,
                    status,
                    current_stage,
                    severity,
                    attempt_count,
                    max_attempts,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    llm_calls_count,
                    test_exit_code,
                    triage_json,
                    attempts_json,
                    qa_verdict_json,
                    stage_history_json,
                    artifacts_json,
                    artifact_map_json,
                    error,
                    created_at,
                    updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, NULL, 0, ?, 0, 0, 0, 0, NULL,
                    NULL, '[]', NULL, ?, '[]', '{}', NULL, ?, ?
                );
                """,
                (
                    report_id,
                    resolved_tenant,
                    raw_report,
                    target_url,
                    "QUEUED",
                    "queued",
                    max_attempts,
                    history_json,
                    now_iso,
                    now_iso,
                ),
            )
            await conn.commit()

        created = await self.get_report(report_id, tenant_id=resolved_tenant)
        if created is None:  # pragma: no cover - defensive invariant
            raise RuntimeError(f"Falha ao ler relatório recém-criado: {report_id}")
        return created

    async def update_progress(
        self,
        report_id: str,
        *,
        status: ReportStatus,
        stage: ReportStage,
        message: str,
        attempt_count: int | None = None,
        triage: TriageResult | None = None,
        attempts: list[ReproAttempt] | None = None,
        qa_verdict: QAVerdict | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        llm_calls_count: int | None = None,
        test_exit_code: int | None = None,
        artifacts: list[ArtifactInfo] | None = None,
        artifact_map: Mapping[str, str] | None = None,
    ) -> None:
        """Persist a live stage transition in its own short-lived SQLite transaction."""
        now_iso = utc_now_iso()

        async with (
            self._connect() as conn,
            conn.execute(
                "SELECT * FROM api_reports WHERE report_id = ?;",
                (report_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if row is None:
                return

            next_attempt = (
                int(attempt_count) if attempt_count is not None else int(row["attempt_count"] or 0)
            )
            history = _loads_stage_history(row["stage_history_json"])
            history.append(
                StageEvent(
                    status=status,
                    stage=stage,
                    message=message,
                    attempt=next_attempt,
                    timestamp=now_iso,
                )
            )

            next_triage_json = (
                triage.model_dump_json() if triage is not None else row["triage_json"]
            )
            next_severity = triage.severity if triage is not None else row["severity"]
            next_attempts_json = (
                _dumps_models(attempts) if attempts is not None else row["attempts_json"]
            )
            next_verdict_json = (
                qa_verdict.model_dump_json() if qa_verdict is not None else row["qa_verdict_json"]
            )
            next_in_tokens = (
                int(input_tokens) if input_tokens is not None else int(row["input_tokens"] or 0)
            )
            next_out_tokens = (
                int(output_tokens) if output_tokens is not None else int(row["output_tokens"] or 0)
            )
            next_total_tokens = (
                int(total_tokens) if total_tokens is not None else int(row["total_tokens"] or 0)
            )
            next_llm_calls = (
                int(llm_calls_count)
                if llm_calls_count is not None
                else int(row["llm_calls_count"] or 0)
            )
            next_exit_code = (
                int(test_exit_code) if test_exit_code is not None else row["test_exit_code"]
            )
            next_artifacts_json = (
                _dumps_models(artifacts) if artifacts is not None else row["artifacts_json"]
            )
            next_artifact_map_json = (
                json.dumps(dict(artifact_map), ensure_ascii=False)
                if artifact_map is not None
                else row["artifact_map_json"]
            )

            await conn.execute(
                """
                UPDATE api_reports
                SET status = ?,
                    current_stage = ?,
                    severity = ?,
                    attempt_count = ?,
                    input_tokens = ?,
                    output_tokens = ?,
                    total_tokens = ?,
                    llm_calls_count = ?,
                    test_exit_code = ?,
                    triage_json = ?,
                    attempts_json = ?,
                    qa_verdict_json = ?,
                    stage_history_json = ?,
                    artifacts_json = ?,
                    artifact_map_json = ?,
                    updated_at = ?
                WHERE report_id = ?;
                """,
                (
                    status,
                    stage,
                    next_severity,
                    next_attempt,
                    next_in_tokens,
                    next_out_tokens,
                    next_total_tokens,
                    next_llm_calls,
                    next_exit_code,
                    next_triage_json,
                    next_attempts_json,
                    next_verdict_json,
                    _dumps_models(history),
                    next_artifacts_json,
                    next_artifact_map_json,
                    now_iso,
                    report_id,
                ),
            )
            await conn.commit()

    async def complete_report(
        self,
        report_id: str,
        *,
        final_status: ReportStatus,
        message: str,
        state: Mapping[str, Any],
        artifacts: list[ArtifactInfo],
        artifact_map: Mapping[str, str],
    ) -> None:
        """Persist final state, verdict, token counts, and verified artifacts atomically."""
        now_iso = utc_now_iso()
        triage = _coerce_triage(state.get("triage"))
        attempts = _coerce_attempts(state.get("attempts"))
        qa_verdict = _coerce_verdict(state.get("qa_verdict"))
        attempt_count = int(state.get("attempt_count", len(attempts)) or 0)
        input_tokens = int(state.get("input_tokens", 0) or 0)
        output_tokens = int(state.get("output_tokens", 0) or 0)
        total_tokens = int(state.get("total_tokens", 0) or 0)
        llm_calls_raw = state.get("llm_calls")
        llm_calls_count = len(llm_calls_raw) if isinstance(llm_calls_raw, list) else 0
        test_exit_code = state.get("test_exit_code")

        async with self._connect() as conn:
            async with conn.execute(
                "SELECT stage_history_json FROM api_reports WHERE report_id = ?;",
                (report_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return

            history = _loads_stage_history(row["stage_history_json"])
            history.append(
                StageEvent(
                    status=final_status,
                    stage="verdict",
                    message=message,
                    attempt=attempt_count,
                    timestamp=now_iso,
                )
            )

            await conn.execute(
                """
                UPDATE api_reports
                SET status = ?,
                    current_stage = 'verdict',
                    severity = ?,
                    attempt_count = ?,
                    input_tokens = ?,
                    output_tokens = ?,
                    total_tokens = ?,
                    llm_calls_count = ?,
                    test_exit_code = ?,
                    triage_json = ?,
                    attempts_json = ?,
                    qa_verdict_json = ?,
                    stage_history_json = ?,
                    artifacts_json = ?,
                    artifact_map_json = ?,
                    error = NULL,
                    updated_at = ?
                WHERE report_id = ?;
                """,
                (
                    final_status,
                    triage.severity if triage is not None else None,
                    attempt_count,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    llm_calls_count,
                    int(test_exit_code) if test_exit_code is not None else None,
                    triage.model_dump_json() if triage is not None else None,
                    _dumps_models(attempts),
                    qa_verdict.model_dump_json() if qa_verdict is not None else None,
                    _dumps_models(history),
                    _dumps_models(artifacts),
                    json.dumps(dict(artifact_map), ensure_ascii=False),
                    now_iso,
                    report_id,
                ),
            )
            await conn.commit()

    async def fail_report(self, report_id: str, error: BaseException | str) -> None:
        """Transition a report to FAILED with a sanitized single-line error message."""
        safe_error = sanitize_error_message(error)
        now_iso = utc_now_iso()

        async with self._connect() as conn:
            async with conn.execute(
                "SELECT attempt_count, stage_history_json FROM api_reports WHERE report_id = ?;",
                (report_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return

            attempt_count = int(row["attempt_count"] or 0)
            history = _loads_stage_history(row["stage_history_json"])
            history.append(
                StageEvent(
                    status="FAILED",
                    stage="verdict",
                    message=f"Falha na execução: {safe_error}",
                    attempt=attempt_count,
                    timestamp=now_iso,
                )
            )

            await conn.execute(
                """
                UPDATE api_reports
                SET status = 'FAILED',
                    current_stage = 'verdict',
                    error = ?,
                    stage_history_json = ?,
                    updated_at = ?
                WHERE report_id = ?;
                """,
                (
                    safe_error,
                    _dumps_models(history),
                    now_iso,
                    report_id,
                ),
            )
            await conn.commit()

    async def get_report(
        self,
        report_id: str,
        *,
        tenant_id: str | None = None,
    ) -> ReportDetailResponse | None:
        """Fetch full execution detail by report_id (optionally scoped to tenant_id)."""
        record = await self.get_report_record(report_id, tenant_id=tenant_id)
        return record.detail if record is not None else None

    async def get_report_record(
        self,
        report_id: str,
        *,
        tenant_id: str | None = None,
    ) -> StoredReportRecord | None:
        """Fetch full detail plus internal artifact path map, enforcing tenant_id when set."""
        if tenant_id is not None:
            query = "SELECT * FROM api_reports WHERE report_id = ? AND tenant_id = ?;"
            params: tuple[str, ...] = (report_id, tenant_id)
        else:
            query = "SELECT * FROM api_reports WHERE report_id = ?;"
            params = (report_id,)

        async with (
            self._connect() as conn,
            conn.execute(query, params) as cursor,
        ):
            row = await cursor.fetchone()

        if row is None:
            return None
        return _row_to_stored_record(row)

    async def list_reports(
        self,
        *,
        limit: int = 30,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[ReportListItem]:
        """List recent report executions scoped to tenant_id ordered newest first."""
        clamped_limit = max(1, min(200, int(limit)))
        async with (
            self._connect() as conn,
            conn.execute(
                """
                SELECT
                    report_id,
                    tenant_id,
                    raw_report,
                    target_url,
                    status,
                    current_stage,
                    severity,
                    attempt_count,
                    max_attempts,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    created_at,
                    updated_at
                FROM api_reports
                WHERE tenant_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?;
                """,
                (tenant_id, clamped_limit),
            ) as cursor,
        ):
            rows = await cursor.fetchall()

        return [_row_to_list_item(row) for row in rows]

    async def list_workspaces(self) -> list[WorkspaceSummary]:
        """Return seeded SaaS workspaces with live execution counts and token totals."""
        async with (
            self._connect() as conn,
            conn.execute(
                """
                SELECT
                    w.tenant_id,
                    w.name,
                    w.plan,
                    w.isolation_model,
                    w.description,
                    w.created_at,
                    COUNT(r.report_id) AS runs_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'CONFIRMED' THEN 1 ELSE 0 END),
                        0
                    ) AS confirmed_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'DUPLICATE' THEN 1 ELSE 0 END),
                        0
                    ) AS duplicate_count,
                    COALESCE(SUM(r.total_tokens), 0) AS total_tokens
                FROM workspaces w
                LEFT JOIN api_reports r ON r.tenant_id = w.tenant_id
                GROUP BY
                    w.tenant_id,
                    w.name,
                    w.plan,
                    w.isolation_model,
                    w.description,
                    w.created_at
                ORDER BY
                    CASE w.tenant_id
                        WHEN 'default' THEN 0
                        WHEN 'fintech-sandbox' THEN 1
                        WHEN 'demo-qa' THEN 2
                        ELSE 3
                    END,
                    w.created_at ASC;
                """
            ) as cursor,
        ):
            rows = await cursor.fetchall()

        return [
            WorkspaceSummary(
                tenant_id=str(row["tenant_id"]),
                name=str(row["name"]),
                plan=cast(WorkspacePlan, str(row["plan"])),
                isolation_model=cast(IsolationModel, str(row["isolation_model"])),
                description=str(row["description"] or ""),
                runs_count=int(row["runs_count"] or 0),
                confirmed_count=int(row["confirmed_count"] or 0),
                duplicate_count=int(row["duplicate_count"] or 0),
                total_tokens=int(row["total_tokens"] or 0),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]

    async def get_governance_summary(
        self,
        *,
        policies: GovernancePolicies,
        audit_limit: int = 20,
    ) -> GovernanceSummaryResponse:
        """Compute Control Plane governance metrics across all workspaces and executions."""
        clamped_audit_limit = max(1, min(100, int(audit_limit)))

        async with self._connect() as conn:
            async with conn.execute(
                """
                SELECT
                    COUNT(*) AS total_runs,
                    COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS total_output_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(
                        SUM(CASE WHEN status = 'CONFIRMED' THEN 1 ELSE 0 END),
                        0
                    ) AS confirmed_count,
                    COALESCE(
                        SUM(CASE WHEN status = 'DUPLICATE' THEN 1 ELSE 0 END),
                        0
                    ) AS duplicate_count,
                    COALESCE(
                        SUM(CASE WHEN status = 'NEEDS_HUMAN_TRIAGE' THEN 1 ELSE 0 END),
                        0
                    ) AS needs_human_triage_count,
                    COALESCE(
                        SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END),
                        0
                    ) AS failed_count
                FROM api_reports;
                """
            ) as cursor:
                totals_row = await cursor.fetchone()

            async with conn.execute(
                """
                SELECT
                    w.tenant_id,
                    w.name AS workspace_name,
                    w.plan,
                    w.isolation_model,
                    COUNT(r.report_id) AS runs_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'CONFIRMED' THEN 1 ELSE 0 END),
                        0
                    ) AS confirmed_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'DUPLICATE' THEN 1 ELSE 0 END),
                        0
                    ) AS early_exit_count,
                    COALESCE(SUM(r.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(r.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(r.total_tokens), 0) AS total_tokens
                FROM workspaces w
                LEFT JOIN api_reports r ON r.tenant_id = w.tenant_id
                GROUP BY w.tenant_id, w.name, w.plan, w.isolation_model
                ORDER BY
                    CASE w.tenant_id
                        WHEN 'default' THEN 0
                        WHEN 'fintech-sandbox' THEN 1
                        WHEN 'demo-qa' THEN 2
                        ELSE 3
                    END,
                    w.tenant_id ASC;
                """
            ) as cursor:
                ws_consumption_rows = await cursor.fetchall()

            # Include any ad-hoc tenant_ids that exist in api_reports but not in workspaces.
            async with conn.execute(
                """
                SELECT
                    r.tenant_id,
                    COUNT(r.report_id) AS runs_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'CONFIRMED' THEN 1 ELSE 0 END),
                        0
                    ) AS confirmed_count,
                    COALESCE(
                        SUM(CASE WHEN r.status = 'DUPLICATE' THEN 1 ELSE 0 END),
                        0
                    ) AS early_exit_count,
                    COALESCE(SUM(r.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(r.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(r.total_tokens), 0) AS total_tokens
                FROM api_reports r
                LEFT JOIN workspaces w ON w.tenant_id = r.tenant_id
                WHERE w.tenant_id IS NULL
                GROUP BY r.tenant_id
                ORDER BY r.tenant_id ASC;
                """
            ) as cursor:
                extra_tenant_rows = await cursor.fetchall()

            async with conn.execute(
                """
                SELECT
                    report_id,
                    tenant_id,
                    raw_report,
                    status,
                    severity,
                    attempt_count,
                    total_tokens,
                    stage_history_json,
                    updated_at,
                    created_at
                FROM api_reports
                ORDER BY updated_at DESC, created_at DESC, rowid DESC
                LIMIT ?;
                """,
                (clamped_audit_limit,),
            ) as cursor:
                audit_rows = await cursor.fetchall()

        total_runs = int(totals_row["total_runs"] or 0) if totals_row else 0
        total_input_tokens = int(totals_row["total_input_tokens"] or 0) if totals_row else 0
        total_output_tokens = int(totals_row["total_output_tokens"] or 0) if totals_row else 0
        total_tokens = int(totals_row["total_tokens"] or 0) if totals_row else 0
        confirmed_count = int(totals_row["confirmed_count"] or 0) if totals_row else 0
        duplicate_count = int(totals_row["duplicate_count"] or 0) if totals_row else 0
        needs_human_count = int(totals_row["needs_human_triage_count"] or 0) if totals_row else 0
        failed_count = int(totals_row["failed_count"] or 0) if totals_row else 0
        in_progress_count = max(
            0,
            total_runs - (confirmed_count + duplicate_count + needs_human_count + failed_count),
        )
        early_exit_rate = round(duplicate_count / total_runs, 4) if total_runs > 0 else 0.0

        tenant_consumption: list[TenantConsumptionSummary] = [
            TenantConsumptionSummary(
                tenant_id=str(row["tenant_id"]),
                workspace_name=str(row["workspace_name"]),
                plan=cast(WorkspacePlan, str(row["plan"])),
                isolation_model=cast(IsolationModel, str(row["isolation_model"])),
                runs_count=int(row["runs_count"] or 0),
                confirmed_count=int(row["confirmed_count"] or 0),
                early_exit_count=int(row["early_exit_count"] or 0),
                input_tokens=int(row["input_tokens"] or 0),
                output_tokens=int(row["output_tokens"] or 0),
                total_tokens=int(row["total_tokens"] or 0),
            )
            for row in ws_consumption_rows
        ]
        for row in extra_tenant_rows:
            tenant_slug = str(row["tenant_id"])
            tenant_consumption.append(
                TenantConsumptionSummary(
                    tenant_id=tenant_slug,
                    workspace_name=tenant_slug,
                    plan="Starter",
                    isolation_model="Pool",
                    runs_count=int(row["runs_count"] or 0),
                    confirmed_count=int(row["confirmed_count"] or 0),
                    early_exit_count=int(row["early_exit_count"] or 0),
                    input_tokens=int(row["input_tokens"] or 0),
                    output_tokens=int(row["output_tokens"] or 0),
                    total_tokens=int(row["total_tokens"] or 0),
                )
            )

        audit_events: list[GovernanceAuditEvent] = []
        for idx, row in enumerate(audit_rows, start=1):
            report_status = cast(ReportStatus, str(row["status"]))
            history = _loads_stage_history(row["stage_history_json"])
            summary_text = (
                history[-1].message if history else str(row["raw_report"] or "").strip()[:140]
            )
            audit_events.append(
                GovernanceAuditEvent(
                    event_id=f"AUD-{row['report_id']}-{idx}",
                    timestamp=str(row["updated_at"] or row["created_at"]),
                    tenant_id=str(row["tenant_id"] or DEFAULT_TENANT_ID),
                    report_id=str(row["report_id"]),
                    action=_status_to_audit_action(report_status),
                    status=report_status,
                    severity=row["severity"],
                    attempt_count=int(row["attempt_count"] or 0),
                    total_tokens=int(row["total_tokens"] or 0),
                    summary=summary_text,
                )
            )

        return GovernanceSummaryResponse(
            generated_at=utc_now_iso(),
            total_runs=total_runs,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            total_tokens=total_tokens,
            early_exit_count=duplicate_count,
            early_exit_rate=early_exit_rate,
            verdict_distribution=VerdictDistribution(
                confirmed=confirmed_count,
                duplicate=duplicate_count,
                needs_human_triage=needs_human_count,
                failed=failed_count,
                in_progress=in_progress_count,
            ),
            tenant_consumption=tenant_consumption,
            policies=policies,
            recent_audit_events=audit_events,
        )


def _dumps_models(items: list[Any]) -> str:
    return json.dumps([item.model_dump() for item in items], ensure_ascii=False)


def _loads_stage_history(raw_json: str | None) -> list[StageEvent]:
    if not raw_json:
        return []
    parsed = json.loads(raw_json)
    if not isinstance(parsed, list):
        return []
    return [StageEvent.model_validate(item) for item in parsed]


def _coerce_triage(value: Any) -> TriageResult | None:
    if value is None:
        return None
    if isinstance(value, TriageResult):
        return value
    if isinstance(value, Mapping):
        return TriageResult.model_validate(dict(value))
    return None


def _coerce_attempts(value: Any) -> list[ReproAttempt]:
    if not isinstance(value, list):
        return []
    result: list[ReproAttempt] = []
    for item in value:
        if isinstance(item, ReproAttempt):
            result.append(item)
        elif isinstance(item, Mapping):
            result.append(ReproAttempt.model_validate(dict(item)))
    return result


def _coerce_verdict(value: Any) -> QAVerdict | None:
    if value is None:
        return None
    if isinstance(value, QAVerdict):
        return value
    if isinstance(value, Mapping):
        return QAVerdict.model_validate(dict(value))
    return None


def _status_to_audit_action(report_status: ReportStatus) -> str:
    return {
        "CONFIRMED": "REPORT_CONFIRMED",
        "DUPLICATE": "EARLY_EXIT_DUPLICATE",
        "NEEDS_HUMAN_TRIAGE": "HARD_LIMIT_ESCALATION",
        "FAILED": "REPORT_FAILED",
    }.get(report_status, "REPORT_IN_PROGRESS")


def _row_to_list_item(row: aiosqlite.Row) -> ReportListItem:
    status = cast(ReportStatus, str(row["status"]))
    stage = cast(ReportStage, str(row["current_stage"]))
    row_keys = set(row.keys())
    tenant_id = (
        str(row["tenant_id"] or DEFAULT_TENANT_ID) if "tenant_id" in row_keys else DEFAULT_TENANT_ID
    )
    return ReportListItem(
        report_id=str(row["report_id"]),
        tenant_id=tenant_id,
        raw_report=str(row["raw_report"]),
        target_url=str(row["target_url"]),
        status=status,
        current_stage=stage,
        is_terminal=status in TERMINAL_REPORT_STATUSES,
        severity=row["severity"],
        attempt_count=int(row["attempt_count"] or 0),
        max_attempts=int(row["max_attempts"]),
        input_tokens=int(row["input_tokens"] or 0),
        output_tokens=int(row["output_tokens"] or 0),
        total_tokens=int(row["total_tokens"] or 0),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_stored_record(row: aiosqlite.Row) -> StoredReportRecord:
    status = cast(ReportStatus, str(row["status"]))
    stage = cast(ReportStage, str(row["current_stage"]))
    row_keys = set(row.keys())
    tenant_id = (
        str(row["tenant_id"] or DEFAULT_TENANT_ID) if "tenant_id" in row_keys else DEFAULT_TENANT_ID
    )
    triage = TriageResult.model_validate_json(row["triage_json"]) if row["triage_json"] else None
    attempts = [
        ReproAttempt.model_validate(item) for item in json.loads(row["attempts_json"] or "[]")
    ]
    qa_verdict = (
        QAVerdict.model_validate_json(row["qa_verdict_json"]) if row["qa_verdict_json"] else None
    )
    stage_history = _loads_stage_history(row["stage_history_json"])
    artifacts = [
        ArtifactInfo.model_validate(item) for item in json.loads(row["artifacts_json"] or "[]")
    ]
    raw_map = json.loads(row["artifact_map_json"] or "{}")
    artifact_map = {str(k): str(v) for k, v in raw_map.items()} if isinstance(raw_map, dict) else {}

    detail = ReportDetailResponse(
        report_id=str(row["report_id"]),
        tenant_id=tenant_id,
        raw_report=str(row["raw_report"]),
        target_url=str(row["target_url"]),
        status=status,
        current_stage=stage,
        is_terminal=status in TERMINAL_REPORT_STATUSES,
        stage_history=stage_history,
        triage=triage,
        attempts=attempts,
        qa_verdict=qa_verdict,
        attempt_count=int(row["attempt_count"] or 0),
        max_attempts=int(row["max_attempts"]),
        token_usage=TokenUsageSummary(
            input_tokens=int(row["input_tokens"] or 0),
            output_tokens=int(row["output_tokens"] or 0),
            total_tokens=int(row["total_tokens"] or 0),
            llm_calls=int(row["llm_calls_count"] or 0),
        ),
        test_exit_code=int(row["test_exit_code"]) if row["test_exit_code"] is not None else None,
        error=str(row["error"]) if row["error"] is not None else None,
        artifacts=artifacts,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )
    return StoredReportRecord(detail=detail, artifact_map=artifact_map)
