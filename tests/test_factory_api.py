"""Automated unit and Playwright E2E tests for FastAPI backend and React SaaS SPA."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi import FastAPI
from langchain_core.messages import BaseMessage
from playwright.sync_api import ConsoleMessage, Page, Response, expect
from pydantic import BaseModel, ValidationError

from api.artifacts import (
    ArtifactAccessDeniedError,
    ArtifactNotFoundError,
    resolve_report_artifact_path,
    validate_artifact_name,
)
from api.main import create_app
from api.runner import LangGraphFactoryRunner, ProgressReporter, QueuedJob
from api.schemas import CreateReportRequest
from api.store import ReportStore
from orchestrator.agents.repro import ReproStepDecision
from orchestrator.agents.test_writer import GeneratedTestSpec
from orchestrator.graph import FactoryDependencies, build_factory_graph, open_checkpoint_saver
from orchestrator.llm_factory import StructuredInvocationResult
from orchestrator.mcp_client import BrowserMCPSession, FastMCPTriageClient
from orchestrator.state import (
    FactoryState,
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TriageResult,
    create_initial_state,
)
from tests.conftest import SERVER_HOST, _find_free_port, _terminate_process, _wait_for_http_200

REPO_ROOT = Path(__file__).resolve().parent.parent

# Valid 1x1 transparent PNG so browser <img> loads cleanly with zero decode/network errors.
_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _write_demo_artifacts(
    *,
    report_id: str,
    reports_dir: Path,
    scratch_dir: Path,
    suffix_tag: str = "a1",
) -> dict[str, str]:
    """Create deterministic sandbox and report files strictly inside allowed directories."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    safe_slug = "".join(ch if ch.isalnum() else "_" for ch in report_id.lower()).strip("_")
    spec_path = scratch_dir / f"test_repro_{safe_slug}_{suffix_tag}.py"
    spec_path.write_text(
        "def test_bug2_percent_search_returns_500(page):\n"
        "    page.goto('http://127.0.0.1:3000/products')\n"
        "    assert page.locator('[role=alert]').count() == 0\n",
        encoding="utf-8",
    )

    run_dir = scratch_dir / "artifacts" / f"run_{safe_slug}_{suffix_tag}"
    run_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = run_dir / f"failure_{safe_slug}.png"
    screenshot_path.write_bytes(_ONE_PIXEL_PNG)
    trace_path = run_dir / "trace.zip"
    trace_path.write_bytes(b"PK\x03\x04fake-playwright-trace")
    video_path = run_dir / f"video_{safe_slug}.webm"
    video_path.write_bytes(b"\x1a\x45\xdf\xa3fake-webm-video")

    md_path = reports_dir / f"{report_id}.md"
    md_path.write_text(
        f"# Triage Report: {report_id}\n\n"
        "- **Status:** `CONFIRMED`\n"
        "- **Summary:** Bug HTTP 500 na busca por `%` reproduzido com sucesso.\n",
        encoding="utf-8",
    )
    json_path = reports_dir / f"{report_id}.json"
    json_path.write_text(
        json.dumps(
            {
                "report_id": report_id,
                "status": "CONFIRMED",
                "summary": "Bug HTTP 500 confirmado.",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "spec_path": str(spec_path),
        "screenshot_path": str(screenshot_path),
        "trace_path": str(trace_path),
        "video_path": str(video_path),
        "md_path": str(md_path),
        "json_path": str(json_path),
    }


async def _poll_until_terminal(
    client: httpx.AsyncClient,
    report_id: str,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = await client.get(f"/api/v1/reports/{report_id}")
        assert resp.status_code == 200
        last_payload = resp.json()
        if last_payload["is_terminal"]:
            return last_payload
        await asyncio.sleep(0.02)
    raise TimeoutError(f"Report {report_id} did not reach terminal state: {last_payload}")


# ---------------------------------------------------------------------------
# 1. Request schema normalization, /health, /api/v1/presets, and Docker Compose
# ---------------------------------------------------------------------------


def test_create_report_request_normalizes_blank_target_url_and_validates_scheme() -> None:
    req_empty = CreateReportRequest(raw_report="  Bug na busca  ", target_url="")
    assert req_empty.raw_report == "Bug na busca"
    assert req_empty.target_url is None

    req_spaces = CreateReportRequest(raw_report="Bug no carrinho", target_url="   \t  ")
    assert req_spaces.target_url is None

    req_valid = CreateReportRequest(
        raw_report="Bug no perfil",
        target_url="http://127.0.0.1:3000/",
    )
    assert req_valid.target_url == "http://127.0.0.1:3000"

    with pytest.raises(ValidationError):
        CreateReportRequest(raw_report="   ")

    with pytest.raises(ValidationError):
        CreateReportRequest(raw_report="Bug", target_url="ftp://127.0.0.1:3000")


def test_health_and_presets_endpoints_and_spa_routing(tmp_path: Path) -> None:
    frontend_dist = REPO_ROOT / "frontend" / "dist"
    assert (frontend_dist / "index.html").is_file(), (
        "frontend/dist/index.html ausente. Execute 'npm run build' em frontend/."
    )
    assets_dir = frontend_dist / "assets"
    built_js = sorted(p.name for p in assets_dir.glob("*.js"))
    built_css = sorted(p.name for p in assets_dir.glob("*.css"))
    assert built_js and built_css

    app = create_app(
        db_path=tmp_path / "factory_api.db",
        reports_dir=tmp_path / "reports",
        scratch_dir=tmp_path / "scratch",
    )

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            health_resp = await client.get("/health")
            assert health_resp.status_code == 200
            health = health_resp.json()
            assert health["status"] == "ok"
            assert health["max_repro_attempts"] == 4
            assert health["active_jobs"] == 0
            assert health["queued_jobs"] == 0
            assert health["target_app_url"].startswith("http")

            presets_resp = await client.get("/api/v1/presets")
            assert presets_resp.status_code == 200
            presets = presets_resp.json()
            assert len(presets) == 5
            expected_statuses = [item["expected_status"] for item in presets]
            assert expected_statuses == [
                "CONFIRMED",
                "CONFIRMED",
                "CONFIRMED",
                "DUPLICATE",
                "NEEDS_HUMAN_TRIAGE",
            ]
            for preset in presets:
                assert preset["title"]
                assert preset["short_description"]
                assert preset["raw_report"]
                assert preset["expected_behavior"]
                assert preset["target_route"].startswith("/")

            # Root and client-side SPA routes must serve frontend/dist/index.html.
            for spa_route in (
                "/",
                "/app",
                "/app/new",
                "/app/runs/REP-DEMO-01",
                "/app/evals",
                "/app/governance",
            ):
                spa_resp = await client.get(spa_route)
                assert spa_resp.status_code == 200, f"SPA route failed: {spa_route}"
                assert "text/html" in spa_resp.headers["content-type"]
                assert '<div id="root"></div>' in spa_resp.text
                assert 'href="/favicon.svg"' in spa_resp.text

            # Vector favicon must be served directly with image/svg+xml.
            favicon_resp = await client.get("/favicon.svg")
            assert favicon_resp.status_code == 200
            assert "image/svg+xml" in favicon_resp.headers["content-type"]
            assert "<svg" in favicon_resp.text

            # Built Vite assets must be served from /assets/*.
            js_resp = await client.get(f"/assets/{built_js[0]}")
            css_resp = await client.get(f"/assets/{built_css[0]}")
            assert js_resp.status_code == 200
            assert css_resp.status_code == 200

            # SPA fallback MUST NEVER hijack /api/*, /assets/*, /docs, /redoc, or /openapi.json.
            for missing_api in (
                "/api/v1/does-not-exist",
                "/api/unknown",
                "/health/invalid",
                "/assets/nonexistent-bundle.js",
            ):
                missing_resp = await client.get(missing_api)
                assert missing_resp.status_code == 404, (
                    f"Expected 404 for {missing_api}, got {missing_resp.status_code}"
                )
                assert '<div id="root"></div>' not in missing_resp.text
                if missing_api.startswith("/api/"):
                    assert "application/json" in missing_resp.headers["content-type"]

            docs_resp = await client.get("/docs")
            assert docs_resp.status_code == 200
            assert "swagger-ui" in docs_resp.text.lower()

            openapi_resp = await client.get("/openapi.json")
            assert openapi_resp.status_code == 200
            assert "openapi" in openapi_resp.json()

    asyncio.run(_exercise())


def test_docker_compose_defines_factory_api_with_healthcheck_and_sandbox_isolation() -> None:
    compose_data = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    api_service = compose_data["services"]["factory-api"]

    assert api_service["init"] is True
    assert api_service["ipc"] == "host"
    assert api_service["ports"] == ["8000:8000"]
    assert api_service["networks"] == ["sandbox-net", "egress-net"]
    assert "healthcheck" in api_service
    hc_cmd = " ".join(api_service["healthcheck"]["test"])
    assert "http://127.0.0.1:8000/health" in hc_cmd


# ---------------------------------------------------------------------------
# 2. Full async lifecycle across CONFIRMED, DUPLICATE, NEEDS_HUMAN_TRIAGE, FAILED
# ---------------------------------------------------------------------------


def test_post_reports_202_and_all_four_terminal_status_lifecycles_plus_ordering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    scratch_dir = tmp_path / "scratch"
    db_path = tmp_path / "lifecycle_api.db"
    monkeypatch.setenv("GROQ_API_KEY", "supersecret_env_key_99999")

    async def _simulated_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        await reporter.report_stage(
            status="TRIAGING",
            stage="triage",
            message="Triando relato...",
            state=state,
        )

        lowered = job.raw_report.lower()
        if "explode" in lowered:
            raise RuntimeError(
                "Upstream error with GROQ_API_KEY=supersecret_env_key_99999 "
                "and token gsk_liveSecretToken123456789"
            )

        if "duplicado" in lowered:
            state["triage"] = TriageResult(
                is_duplicate=True,
                duplicate_of_id="ISSUE-001",
                severity="high",
                target_route="/checkout",
                hypothesis="Duplicata direta da ISSUE-001.",
            )
            state["final_status"] = "DUPLICATE"
            state["input_tokens"] = 80
            state["output_tokens"] = 20
            state["total_tokens"] = 100
            return state

        state["triage"] = TriageResult(
            is_duplicate=False,
            severity="high" if "500" in lowered else "medium",
            target_route="/products" if "500" in lowered else "/checkout",
            hypothesis="Hipótese estruturada de teste.",
        )
        await reporter.report_stage(
            status="REPRODUCING",
            stage="repro",
            message="Navegando na target-app...",
            state=state,
        )

        if "pix" in lowered:
            state["attempt_count"] = 4
            state["attempts"] = [
                ReproAttempt(
                    attempt_number=idx,
                    reproduced=False,
                    steps_executed=["goto /checkout", "click Pagar com Pix"],
                    observed_behavior="Fluxo Pix funcionou normalmente.",
                )
                for idx in range(1, 5)
            ]
            await reporter.report_stage(
                status="WRITING_TEST",
                stage="test_writer",
                message="Executando verificação no sandbox...",
                state=state,
            )
            await reporter.report_stage(
                status="JUDGING",
                stage="qa_judge",
                message="QA Judge avaliando evidências...",
                state=state,
            )
            state["qa_verdict"] = QAVerdict(
                decision="ESCALATE",
                reason="Fluxo Pix saudável após 4/4 tentativas.",
            )
            state["final_status"] = "needs-human-triage"
            state["input_tokens"] = 400
            state["output_tokens"] = 120
            state["total_tokens"] = 520
            return state

        paths = _write_demo_artifacts(
            report_id=job.report_id,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
        state["attempt_count"] = 1
        state["attempts"] = [
            ReproAttempt(
                attempt_number=1,
                reproduced=True,
                steps_executed=["goto /products", "fill %", "click Buscar"],
                console_errors=["Erro HTTP 500 ao buscar produtos"],
                network_errors=["GET /api/products?q=%25 -> 500"],
                observed_behavior="Alerta HTTP 500 renderizado.",
            )
        ]
        await reporter.report_stage(
            status="WRITING_TEST",
            stage="test_writer",
            message="Gerando spec em e2e/.scratch/...",
            state=state,
        )
        state["generated_spec_path"] = paths["spec_path"]
        state["screenshot_path"] = paths["screenshot_path"]
        state["trace_path"] = paths["trace_path"]
        state["video_path"] = paths["video_path"]
        state["published_report_md"] = paths["md_path"]
        state["published_report_json"] = paths["json_path"]
        state["test_exit_code"] = 1

        await reporter.report_stage(
            status="JUDGING",
            stage="qa_judge",
            message="Auditando spec e saída do sandbox...",
            state=state,
        )
        state["qa_verdict"] = QAVerdict(
            decision="CONFIRMED",
            reason="Teste falhou determinísticamente pelo HTTP 500 reportado.",
        )
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 210
        state["output_tokens"] = 90
        state["total_tokens"] = 300
        return state

    app = create_app(
        db_path=db_path,
        runner=_simulated_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1) CONFIRMED
            r_conf = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Busca com % gera HTTP 500", "target_url": "   "},
            )
            assert r_conf.status_code == 202
            body_conf = r_conf.json()
            assert body_conf["status"] == "QUEUED"
            det_conf = await _poll_until_terminal(client, body_conf["report_id"])
            assert det_conf["status"] == "CONFIRMED"
            assert [ev["status"] for ev in det_conf["stage_history"]] == [
                "QUEUED",
                "TRIAGING",
                "REPRODUCING",
                "WRITING_TEST",
                "JUDGING",
                "CONFIRMED",
            ]
            assert det_conf["attempt_count"] == 1
            assert det_conf["token_usage"]["total_tokens"] == 300
            assert len(det_conf["artifacts"]) == 6

            # 2) DUPLICATE
            r_dup = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Relato duplicado sobre cupom DESC10"},
            )
            assert r_dup.status_code == 202
            det_dup = await _poll_until_terminal(client, r_dup.json()["report_id"])
            assert det_dup["status"] == "DUPLICATE"
            assert det_dup["triage"]["duplicate_of_id"] == "ISSUE-001"
            assert [ev["status"] for ev in det_dup["stage_history"]] == [
                "QUEUED",
                "TRIAGING",
                "DUPLICATE",
            ]

            # 3) NEEDS_HUMAN_TRIAGE
            r_esc = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Botão de Pix sumiu do checkout"},
            )
            assert r_esc.status_code == 202
            det_esc = await _poll_until_terminal(client, r_esc.json()["report_id"])
            assert det_esc["status"] == "NEEDS_HUMAN_TRIAGE"
            assert det_esc["attempt_count"] == 4

            # 4) FAILED (with secret redaction check)
            r_fail = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Cenário que explode com erro interno"},
            )
            assert r_fail.status_code == 202
            det_fail = await _poll_until_terminal(client, r_fail.json()["report_id"])
            assert det_fail["status"] == "FAILED"
            assert det_fail["error"] is not None
            assert "supersecret_env_key_99999" not in det_fail["error"]
            assert "gsk_liveSecretToken123456789" not in det_fail["error"]
            assert "[REDACTED]" in det_fail["error"]

            # List ordering (newest first) + 404 on unknown ID
            listing_resp = await client.get("/api/v1/reports")
            assert listing_resp.status_code == 200
            listed_ids = [item["report_id"] for item in listing_resp.json()]
            assert listed_ids == [
                r_fail.json()["report_id"],
                r_esc.json()["report_id"],
                r_dup.json()["report_id"],
                r_conf.json()["report_id"],
            ]

            missing_resp = await client.get("/api/v1/reports/REP-NONEXISTENT-999")
            assert missing_resp.status_code == 404

    asyncio.run(_exercise())


# ---------------------------------------------------------------------------
# 3. LangGraphFactoryRunner strict report_id / thread_id / data/reports alignment
# ---------------------------------------------------------------------------


class _FakeGraphLLM:
    async def invoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
        *,
        agent_name: str,
    ) -> StructuredInvocationResult[Any]:
        parsed: BaseModel
        if agent_name == "triage":
            parsed = TriageResult(
                is_duplicate=False,
                severity="high",
                target_route="/products",
                hypothesis="Busca com % causa erro 500.",
            )
        elif agent_name == "repro":
            parsed = ReproStepDecision(
                action="finish",
                reasoning="HTTP 500 observado.",
                reproduced=True,
                observed_behavior="HTTP 500 na vitrine.",
            )
        elif agent_name == "test_writer":
            parsed = GeneratedTestSpec(
                test_code="def test_repro(page):\n    assert False\n",
                expected_failure_assertion="Sem HTTP 500.",
            )
        elif agent_name == "qa_judge":
            parsed = QAVerdict(
                decision="CONFIRMED",
                reason="Bug reproduzido no sandbox.",
            )
        else:
            raise AssertionError(f"Agente inesperado: {agent_name}")

        assert isinstance(parsed, schema)
        return StructuredInvocationResult(
            parsed=parsed,
            metadata=LLMCallMetadata(
                agent=agent_name,
                provider="fake-groq",
                model="fake-llama",
                input_tokens=30,
                output_tokens=15,
                total_tokens=45,
            ),
        )


class _FakeBrowserSession:
    async def list_tools(self) -> list[str]:
        return ["browser_navigate", "browser_snapshot"]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        return "heading 'Catálogo de Produtos'"


class _FakeBrowserClient:
    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        yield _FakeBrowserSession()


class _FakeSandboxTriageClient(FastMCPTriageClient):
    def __init__(self, scratch_dir: Path) -> None:
        super().__init__()
        self._scratch_dir = scratch_dir

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]:
        run_dir = self._scratch_dir / "artifacts" / "run_aligned_1"
        run_dir.mkdir(parents=True, exist_ok=True)
        trace_file = run_dir / "trace.zip"
        trace_file.write_bytes(b"zip-bytes")
        return {
            "run_id": "run_aligned_1",
            "test_filename": test_filename,
            "target_url": target_url or "http://127.0.0.1:3000",
            "exit_code": 1,
            "timed_out": False,
            "duration_seconds": 0.2,
            "stdout": "FAILED test_repro - AssertionError",
            "stderr": "",
            "artifacts_dir": str(run_dir),
            "trace_path": str(trace_file),
            "video_path": None,
            "screenshot_path": None,
        }


def test_langgraph_runner_aligns_report_id_across_api_checkpoint_and_published_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    scratch_dir = tmp_path / "scratch"
    db_path = tmp_path / "aligned_factory.db"

    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))

    deps = FactoryDependencies(
        llm_client=_FakeGraphLLM(),
        triage_client=_FakeSandboxTriageClient(scratch_dir),
        browser_client=_FakeBrowserClient(),
        max_nav_steps=2,
    )
    runner = LangGraphFactoryRunner(
        deps_factory=lambda: deps,
        checkpoint_db=db_path,
    )
    app = create_app(
        db_path=db_path,
        runner=runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )

    async def _exercise() -> str:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            post_resp = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Busca por % retorna HTTP 500 em /products"},
            )
            assert post_resp.status_code == 202
            created_id = post_resp.json()["report_id"]

            detail = await _poll_until_terminal(client, created_id)
            assert detail["status"] == "CONFIRMED"
            assert [ev["status"] for ev in detail["stage_history"]] == [
                "QUEUED",
                "TRIAGING",
                "REPRODUCING",
                "WRITING_TEST",
                "JUDGING",
                "CONFIRMED",
            ]
            return str(created_id)

    report_id = asyncio.run(_exercise())

    # 1) Published files in data/reports/ use the exact same report_id
    assert (reports_dir / f"{report_id}.json").is_file()
    assert (reports_dir / f"{report_id}.md").is_file()
    published_payload = json.loads((reports_dir / f"{report_id}.json").read_text(encoding="utf-8"))
    assert published_payload["report_id"] == report_id

    # 2) LangGraph SQLite checkpointer persisted state under thread_id == report_id
    async def _load_checkpoint_state() -> dict[str, Any]:
        async with open_checkpoint_saver(db_path) as saver:
            graph = build_factory_graph(deps, checkpointer=saver)
            snap = await graph.aget_state({"configurable": {"thread_id": report_id}})
            return dict(snap.values)

    checkpoint_values = asyncio.run(_load_checkpoint_state())
    assert checkpoint_values["report_id"] == report_id
    assert checkpoint_values["final_status"] == "CONFIRMED"


# ---------------------------------------------------------------------------
# 4. Artifact endpoint & direct resolver security (path traversal + cross-report)
# ---------------------------------------------------------------------------


def test_artifact_security_blocks_traversal_url_encoded_symlinks_and_cross_report_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    scratch_dir = tmp_path / "scratch"
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True)
    secret_env = tmp_path / ".env"
    secret_env.write_text("GROQ_API_KEY=DO_NOT_LEAK", encoding="utf-8")
    outside_secret = outside_dir / "outside_secret.txt"
    outside_secret.write_text("OUTSIDE_SECRET", encoding="utf-8")
    (scratch_dir).mkdir(parents=True, exist_ok=True)
    (scratch_dir / ".gitkeep").write_text("", encoding="utf-8")

    async def _artifact_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        paths = _write_demo_artifacts(
            report_id=job.report_id,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
        state["generated_spec_path"] = paths["spec_path"]
        state["screenshot_path"] = paths["screenshot_path"]
        state["trace_path"] = paths["trace_path"]
        state["video_path"] = paths["video_path"]
        state["published_report_md"] = paths["md_path"]
        state["published_report_json"] = paths["json_path"]
        state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="OK")
        state["final_status"] = "CONFIRMED"
        return state

    app = create_app(
        db_path=tmp_path / "artifacts_sec.db",
        runner=_artifact_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )

    async def _exercise() -> tuple[dict[str, Any], dict[str, Any]]:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            r_a = await client.post("/api/v1/reports", json={"raw_report": "Relato A"})
            r_b = await client.post("/api/v1/reports", json={"raw_report": "Relato B"})
            det_a = await _poll_until_terminal(client, r_a.json()["report_id"])
            det_b = await _poll_until_terminal(client, r_b.json()["report_id"])
            id_a = det_a["report_id"]

            # Legitimate downloads owned by report A must succeed (200 OK).
            for art in det_a["artifacts"]:
                ok_resp = await client.get(art["url"])
                assert ok_resp.status_code == 200
                assert len(ok_resp.content) == art["size_bytes"]

            # Cross-report artifact access (requesting report B's spec via report A) -> 403.
            spec_b_name = next(a["name"] for a in det_b["artifacts"] if a["kind"] == "test_spec")
            cross_resp = await client.get(f"/api/v1/reports/{id_a}/artifacts/{spec_b_name}")
            assert cross_resp.status_code == 403

            # HTTP path traversal, URL-encoded payloads, dotfiles, and absolute-like paths -> 403.
            malicious_http_suffixes = [
                "%2e%2e%2f.env",
                "%2e%2e/%2e%2e/.env",
                "..%2foutside%2foutside_secret.txt",
                "%252e%252e%252f.env",
                ".env",
                ".gitkeep",
                "%2e%2e",
                "C:/Windows/win.ini",
                "/etc/passwd",
                "subdir/test_repro.py",
            ]
            for payload in malicious_http_suffixes:
                bad_resp = await client.get(f"/api/v1/reports/{id_a}/artifacts/{payload}")
                assert bad_resp.status_code == 403, (
                    f"Expected HTTP 403 for payload {payload!r}, got {bad_resp.status_code}"
                )
                assert "DO_NOT_LEAK" not in bad_resp.text
                assert "OUTSIDE_SECRET" not in bad_resp.text

            # Clean filename that doesn't exist anywhere -> 404, unknown report -> 404.
            clean_missing = await client.get(f"/api/v1/reports/{id_a}/artifacts/nonexistent.zip")
            assert clean_missing.status_code == 404
            unknown_rep = await client.get("/api/v1/reports/REP-UNKNOWN/artifacts/trace.zip")
            assert unknown_rep.status_code == 404

            return det_a, det_b

    det_a, det_b = asyncio.run(_exercise())

    # Direct resolver tests (confirming defense-in-depth without HTTP router normalization).
    spec_a_name = next(a["name"] for a in det_a["artifacts"] if a["kind"] == "test_spec")
    spec_b_name = next(a["name"] for a in det_b["artifacts"] if a["kind"] == "test_spec")
    valid_map = {spec_a_name: str(scratch_dir / spec_a_name)}

    resolved_file, media_type = resolve_report_artifact_path(
        report_id=det_a["report_id"],
        artifact_name=spec_a_name,
        artifact_map=valid_map,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )
    assert resolved_file.name == spec_a_name
    assert "python" in media_type

    for bad_name in [
        "..",
        "../.env",
        "..\\.env",
        "%2e%2e%2f.env",
        "%252e%252e%252f.env",
        ".env",
        ".gitkeep",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "nested/file.py",
    ]:
        with pytest.raises(ArtifactAccessDeniedError):
            validate_artifact_name(bad_name)
        with pytest.raises(ArtifactAccessDeniedError):
            resolve_report_artifact_path(
                report_id=det_a["report_id"],
                artifact_name=bad_name,
                artifact_map=valid_map,
                reports_dir=reports_dir,
                scratch_dir=scratch_dir,
            )

    # Cross-report artifact in direct resolver -> ArtifactAccessDeniedError.
    with pytest.raises(ArtifactAccessDeniedError):
        resolve_report_artifact_path(
            report_id=det_a["report_id"],
            artifact_name=spec_b_name,
            artifact_map=valid_map,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )

    # Tampered artifact_map pointing outside sandbox -> ArtifactAccessDeniedError.
    with pytest.raises(ArtifactAccessDeniedError):
        resolve_report_artifact_path(
            report_id=det_a["report_id"],
            artifact_name="outside_secret.txt",
            artifact_map={"outside_secret.txt": str(outside_secret)},
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )

    # Symlink inside scratch_dir -> ArtifactAccessDeniedError.
    symlink_candidate = scratch_dir / "test_symlink_art.py"
    try:
        symlink_candidate.symlink_to(outside_secret)
    except OSError:
        symlink_candidate.write_text("placeholder", encoding="utf-8")
        real_is_symlink = Path.is_symlink

        def _fake_is_symlink(self: Path) -> bool:
            if self.name == "test_symlink_art.py":
                return True
            return real_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", _fake_is_symlink)

    with pytest.raises(ArtifactAccessDeniedError):
        resolve_report_artifact_path(
            report_id=det_a["report_id"],
            artifact_name="test_symlink_art.py",
            artifact_map={"test_symlink_art.py": str(symlink_candidate)},
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )

    with pytest.raises(ArtifactNotFoundError):
        resolve_report_artifact_path(
            report_id=det_a["report_id"],
            artifact_name="missing_clean_file.txt",
            artifact_map=valid_map,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )


# ---------------------------------------------------------------------------
# 5. Semaphore(1) concurrency serialization, orphan reconciliation & shutdown
# ---------------------------------------------------------------------------


def test_semaphore_serializes_concurrent_submissions_and_reconciles_orphans(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "concurrency.db"
    store = ReportStore(db_path=db_path)

    # Seed an orphaned in-progress job from a "previous crash" before starting the app.
    async def _seed_orphan() -> None:
        await store.initialize()
        await store.create_report(
            report_id="REP-ORPHAN-01",
            raw_report="Execução antiga interrompida",
            target_url="http://127.0.0.1:3000",
            max_attempts=4,
        )
        await store.update_progress(
            "REP-ORPHAN-01",
            status="REPRODUCING",
            stage="repro",
            message="Navegando antes do crash...",
        )

    asyncio.run(_seed_orphan())

    async def _exercise_concurrency_and_shutdown() -> None:
        first_entered = asyncio.Event()
        release_first = asyncio.Event()
        active_runners = 0
        max_observed_concurrency = 0
        execution_order: list[str] = []

        async def _gated_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
            nonlocal active_runners, max_observed_concurrency
            active_runners += 1
            max_observed_concurrency = max(max_observed_concurrency, active_runners)
            execution_order.append(job.report_id)
            try:
                state = create_initial_state(
                    report_id=job.report_id,
                    raw_report=job.raw_report,
                    target_url=job.target_url,
                    max_attempts=job.max_attempts,
                )
                await reporter.report_stage(
                    status="REPRODUCING",
                    stage="repro",
                    message="Executando sob semáforo...",
                    state=state,
                )
                if len(execution_order) == 1:
                    first_entered.set()
                    await release_first.wait()
                state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="Serializado OK")
                state["final_status"] = "CONFIRMED"
                return state
            finally:
                active_runners -= 1

        app = create_app(
            db_path=db_path,
            runner=_gated_runner,
            reports_dir=tmp_path / "reports",
            scratch_dir=tmp_path / "scratch",
        )

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # Orphaned job must have been reconciled to FAILED on startup.
            orphan_resp = await client.get("/api/v1/reports/REP-ORPHAN-01")
            assert orphan_resp.status_code == 200
            assert orphan_resp.json()["status"] == "FAILED"
            assert orphan_resp.json()["error"]

            # Submit two jobs back-to-back while job 1 holds the semaphore.
            r1 = await client.post("/api/v1/reports", json={"raw_report": "Job concorrente 1"})
            r2 = await client.post("/api/v1/reports", json={"raw_report": "Job concorrente 2"})
            id1 = r1.json()["report_id"]
            id2 = r2.json()["report_id"]

            await asyncio.wait_for(first_entered.wait(), timeout=2.0)

            # While job 1 is inside _gated_runner, job 2 MUST remain QUEUED.
            health = (await client.get("/health")).json()
            assert health["active_jobs"] == 1
            assert health["queued_jobs"] == 1

            status_1 = (await client.get(f"/api/v1/reports/{id1}")).json()["status"]
            status_2 = (await client.get(f"/api/v1/reports/{id2}")).json()["status"]
            assert status_1 == "REPRODUCING"
            assert status_2 == "QUEUED"
            assert max_observed_concurrency == 1

            # Release job 1 and verify both complete sequentially with max concurrency == 1.
            release_first.set()
            det1 = await _poll_until_terminal(client, id1)
            det2 = await _poll_until_terminal(client, id2)
            assert det1["status"] == "CONFIRMED"
            assert det2["status"] == "CONFIRMED"
            assert max_observed_concurrency == 1
            assert execution_order == [id1, id2]

        # Also verify clean lifespan cancellation when shutting down with an active task.
        never_finishes = asyncio.Event()
        entered_hang = asyncio.Event()

        async def _hanging_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
            state = create_initial_state(
                report_id=job.report_id,
                raw_report=job.raw_report,
                target_url=job.target_url,
            )
            await reporter.report_stage(
                status="REPRODUCING",
                stage="repro",
                message="Aguardando...",
                state=state,
            )
            entered_hang.set()
            await never_finishes.wait()
            return state

        app_hang = create_app(db_path=db_path, runner=_hanging_runner)
        async with (
            app_hang.router.lifespan_context(app_hang),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_hang),
                base_url="http://testserver",
            ) as client,
        ):
            r_hang = await client.post("/api/v1/reports", json={"raw_report": "Job longo"})
            hang_id = r_hang.json()["report_id"]
            await asyncio.wait_for(entered_hang.wait(), timeout=2.0)

        reconciled = await store.get_report(hang_id)
        assert reconciled is not None
        assert reconciled.status == "FAILED"

    asyncio.run(_exercise_concurrency_and_shutdown())


# ---------------------------------------------------------------------------
# 6. Playwright E2E Dashboard UI test (simulated runner, zero external LLM)
# ---------------------------------------------------------------------------


def create_e2e_test_app() -> FastAPI:
    """ASGI factory invoked by uvicorn subprocess during the Dashboard E2E test."""
    reports_dir = Path(os.environ["TRIAGE_REPORTS_DIR"]).resolve()
    scratch_dir = Path(os.environ["E2E_SCRATCH_DIR"]).resolve()
    db_path = Path(os.environ["FACTORY_DB_PATH"]).resolve()

    async def _e2e_simulated_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        await reporter.report_stage(
            status="TRIAGING",
            stage="triage",
            message="Consultando backlog FastMCP...",
            state=state,
        )
        await asyncio.sleep(0.05)

        state["triage"] = TriageResult(
            is_duplicate=False,
            severity="high",
            target_route="/products",
            hypothesis="Caractere '%' na query dispara erro HTTP 500.",
        )
        await reporter.report_stage(
            status="REPRODUCING",
            stage="repro",
            message="Navegando em /products via Accessibility Snapshots...",
            state=state,
        )
        await asyncio.sleep(0.05)

        paths = _write_demo_artifacts(
            report_id=job.report_id,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
        state["attempt_count"] = 1
        state["attempts"] = [
            ReproAttempt(
                attempt_number=1,
                reproduced=True,
                steps_executed=["navigate /products", "fill %", "click Buscar"],
                console_errors=["Erro HTTP 500 ao buscar produtos"],
                network_errors=["GET /api/products?q=%25 -> 500"],
                observed_behavior="Alerta HTTP 500 exibido na tela.",
            )
        ]
        state["generated_spec_path"] = paths["spec_path"]
        state["screenshot_path"] = paths["screenshot_path"]
        state["trace_path"] = paths["trace_path"]
        state["video_path"] = paths["video_path"]
        state["published_report_md"] = paths["md_path"]
        state["published_report_json"] = paths["json_path"]
        state["test_exit_code"] = 1

        await reporter.report_stage(
            status="JUDGING",
            stage="qa_judge",
            message="QA Judge validando evidências isoladas...",
            state=state,
        )
        await asyncio.sleep(0.05)

        state["qa_verdict"] = QAVerdict(
            decision="CONFIRMED",
            reason="Falha HTTP 500 confirmada com spec reproduzível no sandbox.",
        )
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 340
        state["output_tokens"] = 110
        state["total_tokens"] = 450
        return state

    return create_app(
        db_path=db_path,
        runner=_e2e_simulated_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )


@pytest.fixture()
def live_factory_api_url(tmp_path: Path) -> Iterator[str]:
    """Run the FastAPI + Dashboard app on a free localhost port with simulated runner."""
    port = _find_free_port()
    base_url = f"http://{SERVER_HOST}:{port}"
    log_path = tmp_path / "factory_api_e2e.log"

    env = os.environ.copy()
    env["FACTORY_DB_PATH"] = str(tmp_path / "e2e_factory.db")
    env["TRIAGE_REPORTS_DIR"] = str(tmp_path / "reports")
    env["E2E_SCRATCH_DIR"] = str(tmp_path / "scratch")
    env["TARGET_APP_URL"] = "http://127.0.0.1:3000"

    proc: subprocess.Popen[bytes] | None = None
    with log_path.open("wb") as log_handle:
        try:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "tests.test_factory_api:create_e2e_test_app",
                    "--factory",
                    "--host",
                    SERVER_HOST,
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            _wait_for_http_200(
                f"{base_url}/health",
                proc,
                label=f"factory-api E2E server (port {port})",
                log_path=log_path,
            )
            yield base_url
        finally:
            _terminate_process(proc)


@pytest.mark.e2e
def test_dashboard_e2e_preset_submission_polling_and_evidence_rendering(
    page: Page,
    live_factory_api_url: str,
) -> None:
    console_errors: list[str] = []
    recharts_warnings: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    def _on_console(msg: ConsoleMessage) -> None:
        if msg.type == "error":
            console_errors.append(msg.text)
        elif msg.type == "warning" and "width(" in msg.text and "height(" in msg.text:
            recharts_warnings.append(msg.text)

    def _on_pageerror(err: Exception) -> None:
        page_errors.append(str(err))

    def _on_response(resp: Response) -> None:
        if resp.status >= 400:
            http_errors.append(f"{resp.status} {resp.url}")

    page.on("console", _on_console)
    page.on("pageerror", _on_pageerror)
    page.on("response", _on_response)

    # 1. Landing Page (/) served by FastAPI from frontend/dist/
    page.goto(f"{live_factory_api_url}/", wait_until="networkidle")
    expect(
        page.get_by_role("heading", name=re.compile(r"Transforme relatos vagos de bugs"))
    ).to_be_visible()
    expect(page.get_by_text("API LIVE", exact=False)).to_be_visible()

    # 2. Navigate directly via Hero shortcut to /app/new?preset=bug2 with Preset 2 pre-selected
    page.get_by_role("link", name="Explorar Demo Interativa").click()
    expect(page).to_have_url(re.compile(r"/app/new\?preset=bug2$"))
    expect(page.get_by_test_id("execution-mode-banner")).to_contain_text(
        "Live Sandbox (Chromium + LLM)"
    )
    expect(page.locator('[data-testid^="preset-card-"]')).to_have_count(5)

    preset2_btn = page.get_by_test_id("preset-card-bug2-search-percent-500")
    expect(preset2_btn).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Relato de Bug")).to_have_value(re.compile(r"%"))

    # Also verify Application Plane Overview (/app) remains accessible via sidebar navigation
    page.get_by_role("navigation").get_by_role("link", name="Overview").click()
    expect(page).to_have_url(re.compile(r"/app$"))
    expect(page.get_by_role("heading", name="Acme E-commerce")).to_be_visible()

    # 3. Navigate back to New Investigation (/app/new) and select Preset 2
    page.get_by_role("link", name="Nova Investigação").first.click()
    expect(page).to_have_url(re.compile(r"/app/new$"))
    expect(page.locator('[data-testid^="preset-card-"]')).to_have_count(5)

    preset2_btn = page.get_by_test_id("preset-card-bug2-search-percent-500")
    preset2_btn.click()
    expect(preset2_btn).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Relato de Bug")).to_have_value(re.compile(r"%"))

    # Submit and follow automatic redirect to Investigation Room (/app/runs/:id)
    page.get_by_test_id("submit-investigation-btn").click()
    expect(page).to_have_url(re.compile(r"/app/runs/REP-"))
    created_report_id = page.url.rstrip("/").split("/")[-1]

    # 4. Wait for polling to reach terminal CONFIRMED verdict
    expect(page.get_by_text("Veredito: Bug Confirmado com Prova Reproduzível")).to_be_visible(
        timeout=15000
    )
    expect(page.get_by_test_id("decision-hard-limit")).to_have_text("1 / 4")

    for step_key in ("triage", "repro", "test_writer", "qa_judge", "verdict"):
        expect(page.get_by_test_id(f"stepper-stage-{step_key}")).to_have_attribute(
            "data-stage-state",
            "completed",
        )

    # Verify Code (.py), Visual Evidence (blob screenshot + download buttons), Markdown, Audit
    page.get_by_role("tab", name="Código de Teste (.py)").click()
    expect(page.get_by_test_id("spec-code-viewer")).to_contain_text(
        "def test_bug2_percent_search_returns_500"
    )

    page.get_by_role("tab", name="Evidências Visuais").click()
    screenshot_img = page.get_by_test_id("evidence-screenshot-img")
    expect(screenshot_img).to_be_visible(timeout=10000)
    expect(screenshot_img).to_have_attribute("src", re.compile(r"^blob:"))
    page.wait_for_function(
        "() => { const img = document.querySelector('[data-testid=\"evidence-screenshot-img\"]');"
        " return Boolean(img && img.complete && img.naturalWidth > 0); }"
    )
    expect(page.get_by_role("button", name=re.compile(r"trace\.zip"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile(r"Manifesto JSON"))).to_be_visible()

    page.get_by_role("tab", name="Relatório (.md)").click()
    expect(page.get_by_test_id("markdown-report-viewer")).to_contain_text("Triage Report")

    page.get_by_role("tab", name=re.compile(r"Trilha de Auditoria")).click()
    expect(page.get_by_text("Trilha Cronológica de Execução")).to_be_visible()

    # 5. Control Plane: Benchmarks (/app/evals)
    page.get_by_role("link", name="Benchmarks").click()
    expect(page).to_have_url(re.compile(r"/app/evals$"))
    expect(page.get_by_role("heading", name="Benchmarks e Qualidade")).to_be_visible()
    expect(page.get_by_test_id("eval-kpi-accuracy")).to_have_text("100%")
    expect(page.get_by_test_id("eval-kpi-false-positives")).to_have_text("0%")
    expect(page.locator('[data-testid="evals-accuracy-chart"] svg').first).to_be_visible()
    expect(page.locator('[data-testid="evals-efficiency-chart"] svg').first).to_be_visible()
    expect(page.locator('[data-testid^="eval-scenario-row-"]')).to_have_count(14)

    page.get_by_test_id("eval-filter-cat-duplicate").click()
    expect(page.locator('[data-testid^="eval-scenario-row-"]')).to_have_count(3)

    # 6. Control Plane: Governança (/app/governance) + deep-route reload check
    page.get_by_role("navigation").get_by_role("link", name="Governança").click()
    expect(page).to_have_url(re.compile(r"/app/governance$"))
    expect(page.get_by_role("heading", name="Governança e Controle Global")).to_be_visible()
    expect(page.get_by_test_id("gov-kpi-free-tier-cost")).to_have_text("$0.00")
    expect(page.locator('[data-testid="governance-tenant-chart"] svg').first).to_be_visible()
    for tenant_slug in ("default", "fintech-sandbox", "demo-qa"):
        expect(page.get_by_test_id(f"gov-tenant-row-{tenant_slug}")).to_be_visible()
    expect(page.get_by_test_id("governance-policies-grid")).to_contain_text("STRICT_MSGPACK")
    expect(page.get_by_test_id("governance-policies-grid")).to_contain_text("sandbox-net")
    expect(page.get_by_test_id("governance-enterprise-matrix")).to_contain_text(
        "SSO SAML 2.0 / OIDC"
    )
    expect(page.get_by_test_id(f"audit-report-link-{created_report_id}")).to_be_visible()

    # Verify FastAPI SPA fallback serves deep route directly on full page reload
    page.reload(wait_until="networkidle")
    expect(page.get_by_role("heading", name="Governança e Controle Global")).to_be_visible()

    assert not page_errors, f"Uncaught JS page errors: {page_errors}"
    assert not console_errors, f"Browser console errors: {console_errors}"
    assert not recharts_warnings, f"Recharts sizing warnings: {recharts_warnings}"
    assert not http_errors, f"Unexpected HTTP >=400 responses: {http_errors}"
