"""Unit tests for Etapa 1 SaaS multi-tenant API evolution and REST v1 endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest

from api.main import create_app
from api.runner import ProgressReporter, QueuedJob
from api.store import ReportStore
from orchestrator.state import (
    FactoryState,
    QAVerdict,
    ReproAttempt,
    TriageResult,
    create_initial_state,
)


async def _poll_terminal(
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
    raise TimeoutError(f"Report {report_id} did not reach terminal state: {last_payload}")


def _write_tenant_artifacts(
    *,
    report_id: str,
    reports_dir: Path,
    scratch_dir: Path,
) -> dict[str, str]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = "".join(ch if ch.isalnum() else "_" for ch in report_id.lower()).strip("_")

    spec_path = scratch_dir / f"test_repro_{safe_slug}.py"
    spec_path.write_text(f"def test_{safe_slug}(page):\n    assert False\n", encoding="utf-8")

    md_path = reports_dir / f"{report_id}.md"
    md_path.write_text(f"# Report {report_id}\n\nConfirmed.\n", encoding="utf-8")

    json_path = reports_dir / f"{report_id}.json"
    json_path.write_text(
        json.dumps({"report_id": report_id, "status": "CONFIRMED"}, indent=2),
        encoding="utf-8",
    )
    return {
        "spec_path": str(spec_path),
        "md_path": str(md_path),
        "json_path": str(json_path),
    }


def test_store_safe_migration_adds_tenant_id_index_and_idempotent_seed_workspaces(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy_factory.db"

    async def _exercise() -> None:
        # Simulate a pre-Etapa-1 SQLite database without workspaces or api_reports.tenant_id.
        async with aiosqlite.connect(str(db_path)) as conn:
            await conn.execute(
                """
                CREATE TABLE api_reports (
                    report_id TEXT PRIMARY KEY,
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
            await conn.execute(
                """
                INSERT INTO api_reports (
                    report_id, raw_report, target_url, status, current_stage,
                    max_attempts, created_at, updated_at
                ) VALUES (
                    'REP-LEGACY-001', 'Bug legado', 'http://127.0.0.1:3000',
                    'CONFIRMED', 'verdict', 4,
                    '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:01+00:00'
                );
                """
            )
            await conn.commit()

        store = ReportStore(db_path=db_path)
        await store.initialize()
        # Second initialize call must remain completely idempotent.
        await store.initialize()

        legacy_detail = await store.get_report("REP-LEGACY-001", tenant_id="default")
        assert legacy_detail is not None
        assert legacy_detail.tenant_id == "default"
        assert await store.get_report("REP-LEGACY-001", tenant_id="fintech-sandbox") is None

        workspaces = await store.list_workspaces()
        assert [(ws.tenant_id, ws.name, ws.plan, ws.isolation_model) for ws in workspaces] == [
            ("default", "Acme E-commerce", "Pro", "Pool"),
            ("fintech-sandbox", "PampaPay Fintech", "Enterprise", "Bridge"),
            ("demo-qa", "Demo QA Lab", "Starter", "Pool"),
        ]
        assert workspaces[0].runs_count == 1
        assert workspaces[1].runs_count == 0
        assert workspaces[2].runs_count == 0

        async with (
            aiosqlite.connect(str(db_path)) as conn,
            conn.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'index' AND name = 'idx_api_reports_tenant_created_at';
                """
            ) as cursor,
        ):
            index_row = await cursor.fetchone()
        assert index_row is not None

    asyncio.run(_exercise())


def test_cross_tenant_isolation_for_listing_detail_and_artifacts(tmp_path: Path) -> None:
    reports_dir = tmp_path / "reports"
    scratch_dir = tmp_path / "scratch"
    db_path = tmp_path / "tenant_isolation.db"

    async def _runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        paths = _write_tenant_artifacts(
            report_id=job.report_id,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
        state["attempt_count"] = 1
        state["generated_spec_path"] = paths["spec_path"]
        state["published_report_md"] = paths["md_path"]
        state["published_report_json"] = paths["json_path"]
        state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="Isolamento OK")
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 150
        state["output_tokens"] = 50
        state["total_tokens"] = 200
        return state

    app = create_app(
        db_path=db_path,
        runner=_runner,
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
            # Submit reports under 3 distinct tenants (omitted header -> 'default').
            resp_default = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Bug no workspace Acme"},
            )
            assert resp_default.status_code == 202
            assert resp_default.json()["tenant_id"] == "default"
            id_default = resp_default.json()["report_id"]

            resp_fintech = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "FINTECH-SANDBOX"},
                json={"raw_report": "Bug no workspace PampaPay"},
            )
            assert resp_fintech.status_code == 202
            assert resp_fintech.json()["tenant_id"] == "fintech-sandbox"
            id_fintech = resp_fintech.json()["report_id"]

            resp_demo = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "demo-qa"},
                json={"raw_report": "Bug no workspace Demo QA"},
            )
            assert resp_demo.status_code == 202
            assert resp_demo.json()["tenant_id"] == "demo-qa"
            id_demo = resp_demo.json()["report_id"]

            det_default = await _poll_terminal(client, id_default)
            det_fintech = await _poll_terminal(
                client,
                id_fintech,
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )
            det_demo = await _poll_terminal(
                client,
                id_demo,
                headers={"X-Tenant-ID": "demo-qa"},
            )

            assert det_default["tenant_id"] == "default"
            assert det_fintech["tenant_id"] == "fintech-sandbox"
            assert det_demo["tenant_id"] == "demo-qa"

            # Listing is segregated per tenant; whitespace header falls back to default.
            list_default = await client.get("/api/v1/reports", headers={"X-Tenant-ID": "   "})
            assert [r["report_id"] for r in list_default.json()] == [id_default]

            list_fintech = await client.get(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )
            assert [r["report_id"] for r in list_fintech.json()] == [id_fintech]

            list_demo = await client.get(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "demo-qa"},
            )
            assert [r["report_id"] for r in list_demo.json()] == [id_demo]

            # Cross-tenant detail access must return 404 (no existence leak).
            assert (await client.get(f"/api/v1/reports/{id_fintech}")).status_code == 404
            assert (
                await client.get(
                    f"/api/v1/reports/{id_fintech}",
                    headers={"X-Tenant-ID": "demo-qa"},
                )
            ).status_code == 404
            assert (
                await client.get(
                    f"/api/v1/reports/{id_default}",
                    headers={"X-Tenant-ID": "fintech-sandbox"},
                )
            ).status_code == 404

            # Cross-tenant artifact download must return 404; owning tenant succeeds (200).
            fintech_art = det_fintech["artifacts"][0]
            own_art_resp = await client.get(
                fintech_art["url"],
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )
            assert own_art_resp.status_code == 200
            assert len(own_art_resp.content) == fintech_art["size_bytes"]

            cross_default_art = await client.get(fintech_art["url"])
            assert cross_default_art.status_code == 404

            cross_demo_art = await client.get(
                fintech_art["url"],
                headers={"X-Tenant-ID": "demo-qa"},
            )
            assert cross_demo_art.status_code == 404

            # Malformed X-Tenant-ID must return 400 Bad Request.
            for bad_header in ("../evil", "tenant with spaces", "bad/slash"):
                bad_resp = await client.get(
                    "/api/v1/reports",
                    headers={"X-Tenant-ID": bad_header},
                )
                assert bad_resp.status_code == 400

    asyncio.run(_exercise())


def test_workspaces_endpoint_returns_seeded_tenants_and_live_aggregates(tmp_path: Path) -> None:
    async def _runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        if "duplicado" in job.raw_report.lower():
            state["triage"] = TriageResult(
                is_duplicate=True,
                duplicate_of_id="ISSUE-001",
                severity="high",
                target_route="/checkout",
                hypothesis="Duplicata.",
            )
            state["final_status"] = "DUPLICATE"
            state["input_tokens"] = 300
            state["output_tokens"] = 85
            state["total_tokens"] = 385
            return state

        state["attempt_count"] = 1
        state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="Reproduzido.")
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 1000
        state["output_tokens"] = 250
        state["total_tokens"] = 1250
        return state

    app = create_app(
        db_path=tmp_path / "workspaces.db",
        runner=_runner,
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
            initial = await client.get("/api/v1/workspaces")
            assert initial.status_code == 200
            items = initial.json()
            assert [w["tenant_id"] for w in items] == ["default", "fintech-sandbox", "demo-qa"]
            assert all(w["runs_count"] == 0 and w["total_tokens"] == 0 for w in items)

            r1 = await client.post("/api/v1/reports", json={"raw_report": "Bug confirmado em Acme"})
            r2 = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Relato duplicado em Acme"},
            )
            r3 = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "fintech-sandbox"},
                json={"raw_report": "Bug confirmado em PampaPay"},
            )
            await _poll_terminal(client, r1.json()["report_id"])
            await _poll_terminal(client, r2.json()["report_id"])
            await _poll_terminal(
                client,
                r3.json()["report_id"],
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )

            updated = (await client.get("/api/v1/workspaces")).json()
            by_id = {w["tenant_id"]: w for w in updated}
            assert by_id["default"]["runs_count"] == 2
            assert by_id["default"]["confirmed_count"] == 1
            assert by_id["default"]["duplicate_count"] == 1
            assert by_id["default"]["total_tokens"] == 1635

            assert by_id["fintech-sandbox"]["runs_count"] == 1
            assert by_id["fintech-sandbox"]["confirmed_count"] == 1
            assert by_id["fintech-sandbox"]["total_tokens"] == 1250

            assert by_id["demo-qa"]["runs_count"] == 0
            assert by_id["demo-qa"]["total_tokens"] == 0

    asyncio.run(_exercise())


def test_evals_latest_endpoint_reads_real_file_and_handles_missing_or_corrupt_fallback(
    tmp_path: Path,
) -> None:
    app_real = create_app(db_path=tmp_path / "evals_real.db")
    app_missing = create_app(
        db_path=tmp_path / "evals_missing.db",
        evals_latest_path=tmp_path / "nonexistent_latest.json",
    )
    corrupt_path = tmp_path / "corrupt_latest.json"
    corrupt_path.write_text("{not-valid-json", encoding="utf-8")
    app_corrupt = create_app(
        db_path=tmp_path / "evals_corrupt.db",
        evals_latest_path=corrupt_path,
    )

    async def _exercise() -> None:
        async with (
            app_real.router.lifespan_context(app_real),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_real),
                base_url="http://testserver",
            ) as client,
        ):
            resp = await client.get("/api/v1/evals/latest")
            assert resp.status_code == 200
            payload = resp.json()
            assert payload["available"] is True
            assert payload["mode"] == "mock"
            assert payload["metrics"]["total_scenarios"] == 14
            assert payload["metrics"]["passed_scenarios"] == 14
            assert payload["metrics"]["healthy_false_positive_rate"] == 0.0
            assert payload["metrics"]["duplicate_early_exit_rate"] == 1.0
            assert len(payload["results"]) == 14
            assert set(payload["metrics"]["by_category"].keys()) == {
                "real_bug",
                "duplicate",
                "healthy_false_report",
                "vague_ambiguous",
            }

        for fallback_app in (app_missing, app_corrupt):
            async with (
                fallback_app.router.lifespan_context(fallback_app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=fallback_app),
                    base_url="http://testserver",
                ) as client,
            ):
                resp = await client.get("/api/v1/evals/latest")
                assert resp.status_code == 200
                payload = resp.json()
                assert payload["available"] is False
                assert payload["mode"] == "unavailable"
                assert payload["metrics"]["total_scenarios"] == 0
                assert payload["results"] == []

    asyncio.run(_exercise())


def test_governance_summary_endpoint_aggregates_tokens_early_exit_policies_and_audit_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_REPRO_ATTEMPTS", "4")
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    monkeypatch.setenv("SANDBOX_TEST_TIMEOUT_SECONDS", "45")

    async def _runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        lowered = job.raw_report.lower()
        if "explode" in lowered:
            raise RuntimeError("Falha simulada de governança")
        if "duplicado" in lowered:
            state["triage"] = TriageResult(
                is_duplicate=True,
                duplicate_of_id="ISSUE-001",
                severity="high",
                target_route="/checkout",
                hypothesis="Duplicata.",
            )
            state["final_status"] = "DUPLICATE"
            state["input_tokens"] = 310
            state["output_tokens"] = 75
            state["total_tokens"] = 385
            return state
        if "pix" in lowered:
            state["attempt_count"] = 4
            state["attempts"] = [
                ReproAttempt(attempt_number=1, reproduced=False, observed_behavior="Saudável")
            ]
            state["qa_verdict"] = QAVerdict(decision="ESCALATE", reason="Fluxo saudável.")
            state["final_status"] = "needs-human-triage"
            state["input_tokens"] = 1200
            state["output_tokens"] = 300
            state["total_tokens"] = 1500
            return state

        state["triage"] = TriageResult(
            is_duplicate=False,
            severity="critical",
            target_route="/products",
            hypothesis="Erro 500 na busca.",
        )
        state["attempt_count"] = 1
        state["qa_verdict"] = QAVerdict(decision="CONFIRMED", reason="Erro 500 comprovado.")
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 1730
        state["output_tokens"] = 445
        state["total_tokens"] = 2175
        return state

    app = create_app(
        db_path=tmp_path / "governance.db",
        runner=_runner,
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
            empty_resp = await client.get("/api/v1/governance/summary")
            assert empty_resp.status_code == 200
            empty_body = empty_resp.json()
            assert empty_body["total_runs"] == 0
            assert empty_body["early_exit_rate"] == 0.0
            assert len(empty_body["tenant_consumption"]) == 3
            assert empty_body["policies"]["max_repro_attempts"] == 4
            assert empty_body["policies"]["strict_msgpack"] is True
            assert "sandbox-net" in empty_body["policies"]["sandbox_network"]
            assert empty_body["policies"]["sandbox_timeout_seconds"] == 45
            assert empty_body["policies"]["qa_judge_context_isolation"] is True
            assert empty_body["policies"]["path_traversal_defense"] is True
            assert empty_body["recent_audit_events"] == []

            r_conf = await client.post(
                "/api/v1/reports",
                json={"raw_report": "Busca com % gera HTTP 500"},
            )
            r_dup = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "fintech-sandbox"},
                json={"raw_report": "Ticket duplicado de cupom"},
            )
            r_esc = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "demo-qa"},
                json={"raw_report": "Botão de Pix sumiu"},
            )
            r_fail = await client.post(
                "/api/v1/reports",
                headers={"X-Tenant-ID": "fintech-sandbox"},
                json={"raw_report": "Cenário que explode"},
            )

            await _poll_terminal(client, r_conf.json()["report_id"])
            await _poll_terminal(
                client,
                r_dup.json()["report_id"],
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )
            await _poll_terminal(
                client,
                r_esc.json()["report_id"],
                headers={"X-Tenant-ID": "demo-qa"},
            )
            await _poll_terminal(
                client,
                r_fail.json()["report_id"],
                headers={"X-Tenant-ID": "fintech-sandbox"},
            )

            gov_resp = await client.get("/api/v1/governance/summary")
            assert gov_resp.status_code == 200
            gov = gov_resp.json()

            assert gov["total_runs"] == 4
            assert gov["early_exit_count"] == 1
            assert gov["early_exit_rate"] == pytest.approx(0.25)
            assert gov["total_input_tokens"] == 3240
            assert gov["total_output_tokens"] == 820
            assert gov["total_tokens"] == 4060
            assert gov["verdict_distribution"] == {
                "confirmed": 1,
                "duplicate": 1,
                "needs_human_triage": 1,
                "failed": 1,
                "in_progress": 0,
            }

            consumption = {item["tenant_id"]: item for item in gov["tenant_consumption"]}
            assert consumption["default"]["runs_count"] == 1
            assert consumption["default"]["total_tokens"] == 2175
            assert consumption["default"]["confirmed_count"] == 1

            assert consumption["fintech-sandbox"]["runs_count"] == 2
            assert consumption["fintech-sandbox"]["early_exit_count"] == 1
            assert consumption["fintech-sandbox"]["total_tokens"] == 385

            assert consumption["demo-qa"]["runs_count"] == 1
            assert consumption["demo-qa"]["total_tokens"] == 1500

            events = gov["recent_audit_events"]
            assert len(events) == 4
            assert {ev["action"] for ev in events} == {
                "REPORT_CONFIRMED",
                "EARLY_EXIT_DUPLICATE",
                "HARD_LIMIT_ESCALATION",
                "REPORT_FAILED",
            }
            assert events[0]["report_id"] == r_fail.json()["report_id"]
            assert events[0]["tenant_id"] == "fintech-sandbox"

    asyncio.run(_exercise())
