"""Unit tests for public cloud deploy hardening, Cloud Demo Mode, and deploy artifacts."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
import zipfile
from io import BytesIO
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import yaml

from api.main import create_app
from api.runner import ProgressReporter, QueuedJob
from api.security import SlidingWindowRateLimiter
from orchestrator.state import FactoryState, QAVerdict, create_initial_state

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, file_path: Path) -> ModuleType:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, file_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


async def _poll_until_terminal(
    client: httpx.AsyncClient,
    report_id: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = await client.get(f"/api/v1/reports/{report_id}", headers=headers or {})
        assert resp.status_code == 200
        last_payload = resp.json()
        if last_payload["is_terminal"]:
            return last_payload
        await asyncio.sleep(0.02)
    raise TimeoutError(f"Report {report_id} did not finish in time: {last_payload}")


async def _noop_confirmed_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
    state = create_initial_state(
        report_id=job.report_id,
        raw_report=job.raw_report,
        target_url=job.target_url,
        max_attempts=job.max_attempts,
    )
    state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="OK")
    state["final_status"] = "CONFIRMED"
    return state


# ---------------------------------------------------------------------------
# 1. SSRF protection on target_url (ALLOWED_TARGET_HOSTS & private/metadata IPs)
# ---------------------------------------------------------------------------


def test_ssrf_blocks_metadata_private_ips_and_disallowed_domains(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOWED_TARGET_HOSTS", raising=False)
    app = create_app(
        db_path=tmp_path / "ssrf.db",
        runner=_noop_confirmed_runner,
        reports_dir=tmp_path / "reports",
        scratch_dir=tmp_path / "scratch",
        rate_limit_per_minute=0,
    )

    blocked_urls = [
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.169.254",
        "http://10.0.0.1:8080/internal",
        "http://172.16.0.12:3000",
        "http://192.168.1.50/admin",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "https://evil.example.com/hook",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://127.0.0.1@169.254.169.254/",
    ]
    allowed_urls = [
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://target-app-frontend:3000",
        "http://target-app-backend:8001",
    ]

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            for bad_url in blocked_urls:
                resp = await client.post(
                    "/api/v1/reports",
                    json={"raw_report": "Teste SSRF", "target_url": bad_url},
                )
                assert resp.status_code == 400, (
                    f"Expected HTTP 400 for SSRF URL {bad_url!r}, got {resp.status_code}: "
                    f"{resp.text}"
                )
                assert "SSRF" in resp.json()["detail"]

            for ok_url in allowed_urls:
                resp = await client.post(
                    "/api/v1/reports",
                    json={"raw_report": "Teste permitido", "target_url": ok_url},
                )
                assert resp.status_code == 202, (
                    f"Expected HTTP 202 for allowlisted URL {ok_url!r}, got {resp.status_code}"
                )

    asyncio.run(_exercise())


def test_ssrf_respects_custom_allowed_target_hosts_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALLOWED_TARGET_HOSTS", "staging.autotriage.internal,127.0.0.1")
    app = create_app(
        db_path=tmp_path / "ssrf_custom.db",
        runner=_noop_confirmed_runner,
        reports_dir=tmp_path / "reports",
        scratch_dir=tmp_path / "scratch",
        rate_limit_per_minute=0,
    )

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            ok_resp = await client.post(
                "/api/v1/reports",
                json={
                    "raw_report": "Bug em staging",
                    "target_url": "https://staging.autotriage.internal",
                },
            )
            assert ok_resp.status_code == 202

            blocked_resp = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Bug em localhost", "target_url": "http://localhost:3000"},
            )
            assert blocked_resp.status_code == 400

    asyncio.run(_exercise())


# ---------------------------------------------------------------------------
# 2. Per-IP sliding-window rate limiting on POST /api/v1/reports & CORS_ORIGINS
# ---------------------------------------------------------------------------


def test_rate_limit_returns_429_with_retry_after_and_respects_x_forwarded_for(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_LIMIT_REPORTS_PER_MINUTE", "3")
    app = create_app(
        db_path=tmp_path / "rate_limit.db",
        runner=_noop_confirmed_runner,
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
            ip_a_headers = {"X-Forwarded-For": "203.0.113.10, 10.0.0.2"}
            for idx in range(3):
                resp = await client.post(
                    "/api/v1/reports",
                    headers=ip_a_headers,
                    json={"raw_report": f"Relato {idx + 1} do IP A"},
                )
                assert resp.status_code == 202

            # 4th request from same IP within the 60s window must return 429 + Retry-After.
            blocked = await client.post(
                "/api/v1/reports",
                headers=ip_a_headers,
                json={"raw_report": "Relato 4 bloqueado"},
            )
            assert blocked.status_code == 429
            retry_after = blocked.headers.get("retry-after")
            assert retry_after is not None
            assert retry_after.isdigit()
            assert 1 <= int(retry_after) <= 60

            # Distinct client IP behind reverse proxy keeps its own independent quota.
            other_ip = await client.post(
                "/api/v1/reports",
                headers={"X-Forwarded-For": "198.51.100.42"},
                json={"raw_report": "Relato do IP B"},
            )
            assert other_ip.status_code == 202

    asyncio.run(_exercise())


def test_sliding_window_rate_limiter_recovers_after_window_expires() -> None:
    now = 100.0
    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=60.0,
        clock=lambda: now,
    )

    assert limiter.check_and_record("1.2.3.4") == (True, 0)
    now = 110.0
    assert limiter.check_and_record("1.2.3.4") == (True, 0)

    now = 120.0
    allowed, retry_after = limiter.check_and_record("1.2.3.4")
    assert allowed is False
    assert retry_after == 40

    # Advance past first timestamp's 60s window (100 + 60 = 160).
    now = 161.0
    assert limiter.check_and_record("1.2.3.4") == (True, 0)


def test_cors_origins_env_and_local_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CORS_ORIGINS",
        "https://autotriage-demo.vercel.app/,http://127.0.0.1:5173",
    )
    app = create_app(db_path=tmp_path / "cors_custom.db")

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            ok_resp = await client.get(
                "/health",
                headers={"Origin": "https://autotriage-demo.vercel.app"},
            )
            assert ok_resp.status_code == 200
            assert (
                ok_resp.headers.get("access-control-allow-origin")
                == "https://autotriage-demo.vercel.app"
            )

            disallowed_resp = await client.get(
                "/health",
                headers={"Origin": "https://evil.example.org"},
            )
            assert disallowed_resp.status_code == 200
            assert "access-control-allow-origin" not in disallowed_resp.headers

    asyncio.run(_exercise())

    # Default fallback when CORS_ORIGINS and FACTORY_CORS_ORIGINS are unset.
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("FACTORY_CORS_ORIGINS", raising=False)
    fallback_app = create_app(db_path=tmp_path / "cors_default.db")

    async def _exercise_fallback() -> None:
        async with (
            fallback_app.router.lifespan_context(fallback_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fallback_app),
                base_url="http://testserver",
            ) as client,
        ):
            for origin in (
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                "http://127.0.0.1:8000",
            ):
                resp = await client.get("/health", headers={"Origin": origin})
                assert resp.headers.get("access-control-allow-origin") == origin

    asyncio.run(_exercise_fallback())


# ---------------------------------------------------------------------------
# 3. PUBLIC_DEMO_MODE: idempotent auto-seed, /health mode & deterministic pipeline
# ---------------------------------------------------------------------------


def test_public_demo_mode_auto_seed_idempotency_health_and_deterministic_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "cloud_demo.db"
    reports_dir = tmp_path / "reports"
    scratch_dir = tmp_path / "scratch"

    monkeypatch.setenv("PUBLIC_DEMO_MODE", "true")
    monkeypatch.setenv("CLOUD_DEMO_STEP_DELAY_SECONDS", "0.01")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # First boot: DB is empty -> must auto-seed 4 executions across all 3 workspaces.
    app1 = create_app(
        db_path=db_path,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
        rate_limit_per_minute=0,
    )

    async def _first_boot() -> None:
        async with (
            app1.router.lifespan_context(app1),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app1),
                base_url="http://testserver",
            ) as client,
        ):
            health = (await client.get("/health")).json()
            assert health["status"] == "ok"
            assert health["execution_mode"] == "cloud_demo"

            workspaces = {
                w["tenant_id"]: w for w in (await client.get("/api/v1/workspaces")).json()
            }
            assert workspaces["default"]["runs_count"] == 2
            assert workspaces["default"]["confirmed_count"] == 1
            assert workspaces["default"]["duplicate_count"] == 1
            assert workspaces["fintech-sandbox"]["runs_count"] == 1
            assert workspaces["fintech-sandbox"]["confirmed_count"] == 1
            assert workspaces["demo-qa"]["runs_count"] == 1

            # Verify default workspace runs (CONFIRMED + DUPLICATE Early Exit 0/4)
            default_runs = (await client.get("/api/v1/reports")).json()
            assert len(default_runs) == 2
            by_status = {r["status"]: r for r in default_runs}
            assert set(by_status.keys()) == {"CONFIRMED", "DUPLICATE"}
            assert by_status["DUPLICATE"]["attempt_count"] == 0

            # Verify real downloadable artifacts on seeded CONFIRMED report
            confirmed_id = by_status["CONFIRMED"]["report_id"]
            det = (await client.get(f"/api/v1/reports/{confirmed_id}")).json()
            art_kinds = {a["kind"]: a for a in det["artifacts"]}
            assert {"report_md", "report_json", "test_spec", "screenshot", "trace"}.issubset(
                art_kinds.keys()
            )

            png_resp = await client.get(art_kinds["screenshot"]["url"])
            assert png_resp.status_code == 200
            assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

            zip_resp = await client.get(art_kinds["trace"]["url"])
            assert zip_resp.status_code == 200
            with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
                assert "trace.metadata.json" in zf.namelist()

            spec_resp = await client.get(art_kinds["test_spec"]["url"])
            assert spec_resp.status_code == 200
            assert "def test_" in spec_resp.text

            # Verify second tenant has its own CONFIRMED run and cross-tenant isolation holds
            fintech_runs = (
                await client.get("/api/v1/reports", headers={"X-Tenant-ID": "fintech-sandbox"})
            ).json()
            assert len(fintech_runs) == 1
            assert fintech_runs[0]["status"] == "CONFIRMED"
            fintech_id = fintech_runs[0]["report_id"]
            assert (await client.get(f"/api/v1/reports/{fintech_id}")).status_code == 404

            # Verify third tenant has NEEDS_HUMAN_TRIAGE
            demo_qa_runs = (
                await client.get("/api/v1/reports", headers={"X-Tenant-ID": "demo-qa"})
            ).json()
            assert len(demo_qa_runs) == 1
            assert demo_qa_runs[0]["status"] == "NEEDS_HUMAN_TRIAGE"
            assert demo_qa_runs[0]["attempt_count"] == 4

    asyncio.run(_first_boot())

    # Second boot against the same DB must be strictly idempotent (still 4 seeded runs).
    app2 = create_app(
        db_path=db_path,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
        rate_limit_per_minute=0,
    )

    async def _second_boot_and_submit() -> None:
        async with (
            app2.router.lifespan_context(app2),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app2),
                base_url="http://testserver",
            ) as client,
        ):
            gov_before = (await client.get("/api/v1/governance/summary")).json()
            assert gov_before["total_runs"] == 4

            # Submit a new report in fintech-sandbox -> deterministic CONFIRMED with artifacts
            post_conf = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "fintech-sandbox"},
                json={"raw_report": "Ao buscar '%' em /products retorna HTTP 500"},
            )
            assert post_conf.status_code == 202
            new_id = post_conf.json()["report_id"]
            det_conf = await _poll_until_terminal(
                client,
                new_id,
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )
            assert det_conf["status"] == "CONFIRMED"
            assert det_conf["tenant_id"] == "fintech-sandbox"
            assert [ev["status"] for ev in det_conf["stage_history"]] == [
                "QUEUED",
                "TRIAGING",
                "REPRODUCING",
                "WRITING_TEST",
                "JUDGING",
                "CONFIRMED",
            ]
            assert len(det_conf["artifacts"]) >= 5
            for art in det_conf["artifacts"]:
                art_resp = await client.get(
                    art["url"],
                    headers={"X-Tenant-ID": "fintech-sandbox"},
                )
                assert art_resp.status_code == 200
                assert len(art_resp.content) == art["size_bytes"]

            # Submit duplicate report -> Early Exit DUPLICATE (0/4)
            post_dup = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "demo-qa"},
                json={"raw_report": "Cupom DESC10 duplicado no checkout deixando total negativo"},
            )
            assert post_dup.status_code == 202
            det_dup = await _poll_until_terminal(
                client,
                post_dup.json()["report_id"],
                headers={"X-Tenant-ID": "demo-qa"},
            )
            assert det_dup["status"] == "DUPLICATE"
            assert det_dup["attempt_count"] == 0
            assert det_dup["triage"]["duplicate_of_id"] == "ISSUE-001"

    asyncio.run(_second_boot_and_submit())


def test_health_exposes_live_sandbox_when_public_demo_mode_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "false")
    app = create_app(db_path=tmp_path / "live_mode.db")

    async def _exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            health = (await client.get("/health")).json()
            assert health["execution_mode"] == "live_sandbox"
            assert (await client.get("/api/v1/reports")).json() == []

    asyncio.run(_exercise())


# ---------------------------------------------------------------------------
# 4. Chromium container stability flags (--disable-dev-shm-usage)
# ---------------------------------------------------------------------------


def test_chromium_disable_dev_shm_usage_configured_for_live_runners() -> None:
    e2e_conftest = _load_module("e2e_conftest_cloud_test", REPO_ROOT / "e2e" / "conftest.py")
    merged = e2e_conftest.merge_chromium_launch_args({"headless": True})
    assert "--disable-dev-shm-usage" in merged["args"]

    playwright_mcp = _load_module(
        "playwright_mcp_cloud_test",
        REPO_ROOT / "mcp-servers" / "playwright_mcp.py",
    )
    spec = playwright_mcp.build_playwright_mcp_command(
        headless=True,
        isolated=True,
        browser="chromium",
    )
    assert "--config" in spec.args
    config_idx = spec.args.index("--config")
    config_path = Path(spec.args[config_idx + 1])
    assert config_path.is_file()
    config_data = json.loads(config_path.read_text(encoding="utf-8"))
    assert "--disable-dev-shm-usage" in config_data["browser"]["launchOptions"]["args"]


# ---------------------------------------------------------------------------
# 5. Structural validation of deploy artifacts & UI/docs typography rule
# ---------------------------------------------------------------------------


def test_deploy_artifacts_vercel_render_and_dockerfiles_are_valid() -> None:
    # 1) frontend/vercel.json SPA rewrite
    vercel_path = REPO_ROOT / "frontend" / "vercel.json"
    assert vercel_path.is_file()
    vercel_cfg = json.loads(vercel_path.read_text(encoding="utf-8"))
    rewrites = vercel_cfg.get("rewrites")
    assert isinstance(rewrites, list) and len(rewrites) >= 1
    assert any(
        rule.get("source") == "/(.*)" and rule.get("destination") == "/index.html"
        for rule in rewrites
    )

    # 2) render.yaml Blueprint
    render_path = REPO_ROOT / "render.yaml"
    assert render_path.is_file()
    render_cfg = yaml.safe_load(render_path.read_text(encoding="utf-8"))
    services = render_cfg.get("services")
    assert isinstance(services, list) and len(services) >= 1
    api_svc = next((svc for svc in services if svc.get("name") == "autotriage-api"), None)
    assert api_svc is not None
    assert api_svc["type"] == "web"
    assert api_svc["plan"] == "free"
    assert api_svc["healthCheckPath"] == "/health"
    assert "docker/Dockerfile.cloud-demo" in api_svc["dockerfilePath"]

    env_map = {item["key"]: item.get("value") for item in api_svc["envVars"]}
    assert env_map["PUBLIC_DEMO_MODE"] == "true"
    assert env_map["RATE_LIMIT_REPORTS_PER_MINUTE"] == "5"
    assert "ALLOWED_TARGET_HOSTS" in env_map
    assert "CORS_ORIGINS" in env_map

    # 3) docker/Dockerfile.cloud-demo (lightweight Python-only, non-root, dynamic PORT)
    cloud_df_path = REPO_ROOT / "docker" / "Dockerfile.cloud-demo"
    assert cloud_df_path.is_file()
    cloud_df = cloud_df_path.read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in cloud_df
    assert "nodejs" not in cloud_df.lower()
    assert "playwright install" not in cloud_df.lower()
    assert "USER factory" in cloud_df
    assert "${PORT:-8000}" in cloud_df
    assert "0.0.0.0" in cloud_df

    # 4) docker/Dockerfile.factory-runner honors ${PORT:-8000}
    runner_df = (REPO_ROOT / "docker" / "Dockerfile.factory-runner").read_text(encoding="utf-8")
    assert "${PORT:-8000}" in runner_df
    assert "USER factory" in runner_df

    # 5) frontend/.env.example documents VITE_API_BASE_URL
    frontend_env = (REPO_ROOT / "frontend" / ".env.example").read_text(encoding="utf-8")
    assert "VITE_API_BASE_URL=" in frontend_env


def test_zero_en_or_em_dashes_in_frontend_src_and_readmes() -> None:
    targets = [path for path in (REPO_ROOT / "frontend" / "src").rglob("*") if path.is_file()] + [
        REPO_ROOT / "README.md",
        REPO_ROOT / "api" / "README.md",
    ]
    violations: list[str] = []
    for file_path in targets:
        text = file_path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if "\u2013" in line or "\u2014" in line:
                rel = file_path.relative_to(REPO_ROOT).as_posix()
                violations.append(f"{rel}:{line_no}: {line.strip()}")

    assert not violations, "Travessão (U+2014) ou meia-risca (U+2013) encontrado:\n" + "\n".join(
        violations
    )
