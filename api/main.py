"""FastAPI asynchronous entrypoint serving REST v1 endpoints and the observability Dashboard."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api.artifacts import (
    ArtifactAccessDeniedError,
    ArtifactNotFoundError,
    resolve_report_artifact_path,
)
from api.presets import list_presets
from api.runner import FactoryRunner, JobCoordinator, LangGraphFactoryRunner, QueuedJob
from api.schemas import (
    CreateReportRequest,
    CreateReportResponse,
    HealthResponse,
    PresetScenario,
    ReportDetailResponse,
    ReportListItem,
)
from api.store import ReportStore
from orchestrator.mcp_client import REPO_ROOT
from orchestrator.state import DEFAULT_TARGET_APP_URL, resolve_max_repro_attempts

DEFAULT_DASHBOARD_DIR = REPO_ROOT / "dashboard"
DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
)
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
    raw = os.environ.get("FACTORY_CORS_ORIGINS", "").strip()
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


def create_app(
    *,
    db_path: str | Path | None = None,
    runner: FactoryRunner | None = None,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
    dashboard_dir: Path | None = None,
    load_env: bool = False,
) -> FastAPI:
    """Create a configured FastAPI application with isolated SQLite store and JobCoordinator."""
    if load_env and "PYTEST_CURRENT_TEST" not in os.environ:
        load_dotenv(override=False)

    store = ReportStore(db_path=db_path)
    resolved_runner = runner or LangGraphFactoryRunner(checkpoint_db=store.db_path)
    coordinator = JobCoordinator(
        store=store,
        runner=resolved_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )
    resolved_dashboard_dir = (dashboard_dir or DEFAULT_DASHBOARD_DIR).resolve()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if load_env and "PYTEST_CURRENT_TEST" not in os.environ:
            load_dotenv(override=False)
        await store.initialize()
        await store.reconcile_orphaned_jobs()
        coordinator.start()
        application.state.store = store
        application.state.coordinator = coordinator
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
        allow_headers=["Content-Type", "Accept"],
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

    @application.post(
        "/api/v1/reports",
        response_model=CreateReportResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["reports"],
    )
    async def submit_report(payload: CreateReportRequest) -> CreateReportResponse:
        report_id = _generate_report_id()
        target_url = payload.target_url or _resolve_default_target_url()
        max_attempts = resolve_max_repro_attempts()

        created = await store.create_report(
            report_id=report_id,
            raw_report=payload.raw_report,
            target_url=target_url,
            max_attempts=max_attempts,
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
    ) -> list[ReportListItem]:
        return await store.list_reports(limit=limit)

    @application.get(
        "/api/v1/reports/{report_id}",
        response_model=ReportDetailResponse,
        tags=["reports"],
    )
    async def get_report_detail(report_id: str) -> ReportDetailResponse:
        detail = await store.get_report(report_id)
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
    async def get_report_artifact(report_id: str, artifact_name: str) -> FileResponse:
        record = await store.get_report_record(report_id)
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

    assets_dir = resolved_dashboard_dir / "assets"
    if assets_dir.is_dir():
        application.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="dashboard-assets",
        )

    @application.get("/", include_in_schema=False)
    async def serve_dashboard_index() -> FileResponse:
        index_path = resolved_dashboard_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Dashboard index.html não encontrado.",
            )
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    return application


def _create_default_app() -> FastAPI:
    running_under_pytest = "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules
    return create_app(load_env=not running_under_pytest)


app = _create_default_app()
