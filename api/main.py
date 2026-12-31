"""FastAPI asynchronous entrypoint serving REST v1 endpoints and the React SaaS SPA."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from api.artifacts import (
    ArtifactAccessDeniedError,
    ArtifactNotFoundError,
    resolve_report_artifact_path,
)
from api.cloud_demo import (
    CloudDemoFactoryRunner,
    is_public_demo_mode,
    seed_cloud_demo_reports,
)
from api.presets import list_presets
from api.runner import FactoryRunner, JobCoordinator, LangGraphFactoryRunner, QueuedJob
from api.schemas import (
    DEFAULT_TENANT_ID,
    CreateReportRequest,
    CreateReportResponse,
    EvalsLatestResponse,
    ExecutionMode,
    GovernancePolicies,
    GovernanceSummaryResponse,
    HealthResponse,
    PresetScenario,
    ReportDetailResponse,
    ReportListItem,
    WorkspaceSummary,
)
from api.security import (
    SlidingWindowRateLimiter,
    SSRFBlockedError,
    extract_client_ip,
    resolve_cors_origins,
    resolve_rate_limit_per_minute,
    validate_target_url_ssrf,
)
from api.store import ReportStore
from orchestrator.mcp_client import REPO_ROOT
from orchestrator.state import DEFAULT_TARGET_APP_URL, resolve_max_repro_attempts

DEFAULT_FRONTEND_DIST_DIR = REPO_ROOT / "frontend" / "dist"
DEFAULT_EVALS_LATEST_PATH = REPO_ROOT / "evals" / "results" / "latest.json"
_RESERVED_API_PREFIXES: frozenset[str] = frozenset(
    {"api", "health", "docs", "redoc", "openapi.json", "assets"}
)
_SAFE_TENANT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_RAW_ARTIFACTS_TRAVERSAL_RE = re.compile(
    r"(?i)/api/v1/reports/[^/]+/artifacts/(?:.*(?:\.\.|%2e%2e|%2f|%5c|\\|%00).*)"
)


def _generate_report_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"REP-{timestamp}-{uuid4().hex[:6]}"


def _resolve_default_target_url() -> str:
    configured = os.environ.get("TARGET_APP_URL", "").strip()
    resolved = configured or DEFAULT_TARGET_APP_URL
    return resolved.rstrip("/")


def _resolve_cors_origins() -> list[str]:
    return resolve_cors_origins()


def resolve_tenant_id(
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> str:
    """Resolve optional X-Tenant-ID header with safe fallback to 'default'."""
    if x_tenant_id is None:
        return DEFAULT_TENANT_ID
    cleaned = x_tenant_id.strip().lower()
    if not cleaned:
        return DEFAULT_TENANT_ID
    if not _SAFE_TENANT_ID_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header X-Tenant-ID inválido. Use apenas letras, números, '-' ou '_'.",
        )
    return cleaned


def _resolve_governance_policies() -> GovernancePolicies:
    raw_strict = os.environ.get("LANGGRAPH_STRICT_MSGPACK", "true").strip().lower()
    strict_msgpack = raw_strict not in {"0", "false", "no", "off"}

    raw_timeout = os.environ.get("SANDBOX_TEST_TIMEOUT_SECONDS", "45").strip()
    try:
        sandbox_timeout = max(1, int(raw_timeout))
    except ValueError:
        sandbox_timeout = 45

    sandbox_network = (
        os.environ.get("SANDBOX_NETWORK_LABEL", "sandbox-net (internal: true)").strip()
        or "sandbox-net (internal: true)"
    )
    primary_provider = os.environ.get("LLM_PRIMARY_PROVIDER", "groq").strip() or "groq"
    fallback_provider = os.environ.get("LLM_FALLBACK_PROVIDER", "gemini").strip() or "gemini"

    return GovernancePolicies(
        max_repro_attempts=resolve_max_repro_attempts(),
        strict_msgpack=strict_msgpack,
        sandbox_network=sandbox_network,
        sandbox_timeout_seconds=sandbox_timeout,
        qa_judge_context_isolation=True,
        path_traversal_defense=True,
        llm_primary_provider=primary_provider,
        llm_fallback_provider=fallback_provider,
    )


def _load_evals_latest(evals_path: Path) -> EvalsLatestResponse:
    if not evals_path.is_file():
        return EvalsLatestResponse(available=False, mode="unavailable")
    try:
        raw_payload = json.loads(evals_path.read_text(encoding="utf-8"))
        if not isinstance(raw_payload, dict):
            return EvalsLatestResponse(available=False, mode="unavailable")
        return EvalsLatestResponse.model_validate({"available": True, **raw_payload})
    except (OSError, ValueError, ValidationError):
        return EvalsLatestResponse(available=False, mode="unavailable")


def create_app(
    *,
    db_path: str | Path | None = None,
    runner: FactoryRunner | None = None,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
    frontend_dist_dir: Path | None = None,
    evals_latest_path: Path | None = None,
    load_env: bool = False,
    public_demo_mode: bool | None = None,
    rate_limit_per_minute: int | None = None,
    allowed_target_hosts: Iterable[str] | None = None,
) -> FastAPI:
    """Create a configured FastAPI application with isolated SQLite store and JobCoordinator."""
    if load_env and "PYTEST_CURRENT_TEST" not in os.environ:
        load_dotenv(override=False)

    demo_mode = is_public_demo_mode(public_demo_mode)
    execution_mode: ExecutionMode = "cloud_demo" if demo_mode else "live_sandbox"

    store = ReportStore(db_path=db_path)
    resolved_runner: FactoryRunner
    if runner is not None:
        resolved_runner = runner
    elif demo_mode:
        resolved_runner = CloudDemoFactoryRunner(
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
    else:
        resolved_runner = LangGraphFactoryRunner(checkpoint_db=store.db_path)

    coordinator = JobCoordinator(
        store=store,
        runner=resolved_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )
    rate_limiter = SlidingWindowRateLimiter(
        max_requests=resolve_rate_limit_per_minute(rate_limit_per_minute),
    )
    resolved_frontend_dir = (frontend_dist_dir or DEFAULT_FRONTEND_DIST_DIR).resolve()
    resolved_evals_path = (evals_latest_path or DEFAULT_EVALS_LATEST_PATH).resolve()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if load_env and "PYTEST_CURRENT_TEST" not in os.environ:
            load_dotenv(override=False)
        await store.initialize()
        await store.reconcile_orphaned_jobs()
        if demo_mode:
            await seed_cloud_demo_reports(
                store,
                reports_dir=reports_dir,
                scratch_dir=scratch_dir,
                target_url=_resolve_default_target_url(),
            )
        coordinator.start()
        application.state.store = store
        application.state.coordinator = coordinator
        application.state.execution_mode = execution_mode
        application.state.rate_limiter = rate_limiter
        try:
            yield
        finally:
            await coordinator.shutdown()

    application = FastAPI(
        title="AutoTriage & Repro Factory API",
        description=(
            "API assíncrona e console de observabilidade para triagem e reprodução "
            "determinística de bugs com LangGraph, FastMCP e Playwright MCP."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=_resolve_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", "X-Tenant-ID"],
        expose_headers=["Retry-After"],
    )

    @application.middleware("http")
    async def block_raw_artifact_path_traversal(request: Request, call_next: Any) -> Any:
        raw_path_bytes = request.scope.get("raw_path")
        if isinstance(raw_path_bytes, (bytes, bytearray)):
            raw_path_str = raw_path_bytes.decode("latin-1", errors="ignore")
            if "/artifacts/" in raw_path_str and _RAW_ARTIFACTS_TRAVERSAL_RE.search(raw_path_str):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Acesso bloqueado: tentativa de path traversal."},
                )
        return await call_next(request)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def get_health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            execution_mode=execution_mode,
            max_repro_attempts=resolve_max_repro_attempts(),
            target_app_url=_resolve_default_target_url(),
            active_jobs=coordinator.active_jobs,
            queued_jobs=coordinator.queued_jobs,
        )

    @application.get(
        "/api/v1/presets",
        response_model=list[PresetScenario],
        tags=["presets"],
    )
    async def get_presets() -> list[PresetScenario]:
        return list_presets()

    @application.get(
        "/api/v1/workspaces",
        response_model=list[WorkspaceSummary],
        tags=["workspaces"],
    )
    async def get_workspaces() -> list[WorkspaceSummary]:
        return await store.list_workspaces()

    @application.get(
        "/api/v1/evals/latest",
        response_model=EvalsLatestResponse,
        tags=["evals"],
    )
    async def get_evals_latest() -> EvalsLatestResponse:
        return _load_evals_latest(resolved_evals_path)

    @application.get(
        "/api/v1/governance/summary",
        response_model=GovernanceSummaryResponse,
        tags=["governance"],
    )
    async def get_governance_summary(
        audit_limit: int = Query(default=20, ge=1, le=100),
    ) -> GovernanceSummaryResponse:
        return await store.get_governance_summary(
            policies=_resolve_governance_policies(),
            audit_limit=audit_limit,
        )

    @application.post(
        "/api/v1/reports",
        response_model=CreateReportResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["reports"],
    )
    async def submit_report(
        request: Request,
        payload: CreateReportRequest,
        tenant_id: str = Depends(resolve_tenant_id),
    ) -> CreateReportResponse:
        client_ip = extract_client_ip(request)
        allowed, retry_after = rate_limiter.check_and_record(client_ip)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "Limite de submissões por minuto excedido para este IP. "
                    "Aguarde alguns segundos antes de tentar novamente."
                ),
                headers={"Retry-After": str(retry_after)},
            )

        raw_target_url = payload.target_url or _resolve_default_target_url()
        try:
            target_url = validate_target_url_ssrf(
                raw_target_url,
                allowed_hosts=allowed_target_hosts,
            )
        except SSRFBlockedError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        report_id = _generate_report_id()
        max_attempts = resolve_max_repro_attempts()

        created = await store.create_report(
            report_id=report_id,
            raw_report=payload.raw_report,
            target_url=target_url,
            max_attempts=max_attempts,
            tenant_id=tenant_id,
        )
        coordinator.enqueue(
            QueuedJob(
                report_id=report_id,
                raw_report=payload.raw_report,
                target_url=target_url,
                max_attempts=max_attempts,
            )
        )
        return CreateReportResponse(
            report_id=created.report_id,
            tenant_id=created.tenant_id,
            status="QUEUED",
            target_url=created.target_url,
            max_attempts=created.max_attempts,
            created_at=created.created_at,
        )

    @application.get(
        "/api/v1/reports",
        response_model=list[ReportListItem],
        tags=["reports"],
    )
    async def get_reports(
        limit: int = Query(default=30, ge=1, le=100),
        tenant_id: str = Depends(resolve_tenant_id),
    ) -> list[ReportListItem]:
        return await store.list_reports(limit=limit, tenant_id=tenant_id)

    @application.get(
        "/api/v1/reports/{report_id}",
        response_model=ReportDetailResponse,
        tags=["reports"],
    )
    async def get_report_detail(
        report_id: str,
        tenant_id: str = Depends(resolve_tenant_id),
    ) -> ReportDetailResponse:
        detail = await store.get_report(report_id, tenant_id=tenant_id)
        if detail is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Relatório {report_id!r} não encontrado.",
            )
        return detail

    @application.get(
        "/api/v1/reports/{report_id}/artifacts/{artifact_name:path}",
        tags=["artifacts"],
    )
    async def get_report_artifact(
        report_id: str,
        artifact_name: str,
        tenant_id: str = Depends(resolve_tenant_id),
    ) -> FileResponse:
        record = await store.get_report_record(report_id, tenant_id=tenant_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Relatório {report_id!r} não encontrado.",
            )

        try:
            verified_path, media_type = resolve_report_artifact_path(
                report_id=report_id,
                artifact_name=artifact_name,
                artifact_map=record.artifact_map,
                reports_dir=reports_dir,
                scratch_dir=scratch_dir,
            )
        except ArtifactAccessDeniedError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except ArtifactNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

        disposition = "attachment" if verified_path.suffix.lower() in {".zip"} else "inline"
        return FileResponse(
            path=verified_path,
            media_type=media_type,
            filename=verified_path.name,
            content_disposition_type=disposition,
        )

    assets_dir = resolved_frontend_dir / "assets"
    if assets_dir.is_dir():
        application.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="frontend-assets",
        )

    def _serve_spa_index() -> FileResponse:
        index_path = resolved_frontend_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    "Build de produção do frontend (frontend/dist/index.html) não encontrado. "
                    "Execute 'npm run build' em frontend/."
                ),
            )
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    @application.get("/favicon.svg", include_in_schema=False)
    async def serve_favicon_svg() -> FileResponse:
        favicon_path = resolved_frontend_dir / "favicon.svg"
        if not favicon_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Favicon não encontrado.",
            )
        return FileResponse(favicon_path, media_type="image/svg+xml")

    @application.get("/", include_in_schema=False)
    async def serve_spa_root() -> Any:
        index_path = resolved_frontend_dir / "index.html"
        if not index_path.is_file() and demo_mode:
            return JSONResponse(
                content={
                    "service": "AutoTriage & Repro Factory API",
                    "status": "ok",
                    "execution_mode": execution_mode,
                    "health": "/health",
                    "docs": "/docs",
                }
            )
        return _serve_spa_index()

    @application.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa_fallback(full_path: str) -> FileResponse:
        trimmed = full_path.lstrip("/")
        first_segment = trimmed.split("/", 1)[0].lower() if trimmed else ""
        if (
            first_segment in _RESERVED_API_PREFIXES
            or ".." in trimmed
            or "\\" in trimmed
            or "\x00" in trimmed
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Recurso não encontrado.",
            )
        return _serve_spa_index()

    return application


def _create_default_app() -> FastAPI:
    running_under_pytest = "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules
    return create_app(load_env=not running_under_pytest)


app = _create_default_app()
