"""Unit tests for Phase 4 sandbox hardening, artifact rotation, checkpointer safety, and CI."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from orchestrator.agents.qa_judge import run_qa_judge_agent
from orchestrator.agents.repro import ReproStepDecision
from orchestrator.agents.test_writer import GeneratedTestSpec
from orchestrator.graph import (
    ALLOWED_CHECKPOINT_MSGPACK_TYPES,
    FactoryDependencies,
    build_checkpoint_serializer,
    build_factory_graph,
    open_checkpoint_saver,
    run_factory,
)
from orchestrator.llm_factory import StructuredInvocationResult
from orchestrator.mcp_client import BrowserMCPSession, FastMCPTriageClient
from orchestrator.state import (
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TestArtifact,
    TriageResult,
    create_initial_state,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_SERVERS_DIR = REPO_ROOT / "mcp-servers"
BACKEND_DIR = REPO_ROOT / "target-app" / "backend"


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


triage_mcp = _load_module("triage_tools_mcp", MCP_SERVERS_DIR / "triage_tools_mcp.py")
playwright_mcp = _load_module("playwright_mcp", MCP_SERVERS_DIR / "playwright_mcp.py")


class _UntrustedExternalModel(BaseModel):
    """Pydantic model intentionally NOT registered in ALLOWED_CHECKPOINT_MSGPACK_TYPES."""

    secret: str


class _SingleVerdictLLM:
    def __init__(self, verdict: QAVerdict) -> None:
        self._verdict = verdict

    async def invoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
        *,
        agent_name: str,
    ) -> StructuredInvocationResult[Any]:
        assert schema is QAVerdict
        return StructuredInvocationResult(
            parsed=self._verdict,
            metadata=LLMCallMetadata(
                agent=agent_name,
                provider="fake",
                model="fake-model",
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
            ),
        )


class _ScriptedFlowLLM:
    def __init__(self) -> None:
        self._repro_calls = 0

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
                hypothesis="Busca com '%' dispara HTTP 500.",
            )
        elif agent_name == "repro":
            self._repro_calls += 1
            parsed = ReproStepDecision(
                action="finish",
                reasoning="Bug reproduzido.",
                reproduced=True,
                observed_behavior="HTTP 500 exibido no catálogo.",
            )
        elif agent_name == "test_writer":
            parsed = GeneratedTestSpec(
                test_code="def test_repro(page):\n    assert False\n",
                expected_failure_assertion="Não deve exibir erro 500.",
            )
        elif agent_name == "qa_judge":
            parsed = QAVerdict(
                decision="CONFIRMED",
                reason="Falha determinística reproduzida no sandbox.",
                feedback_for_retry=None,
            )
        else:
            raise AssertionError(f"Unexpected agent: {agent_name}")

        assert isinstance(parsed, schema)
        return StructuredInvocationResult(
            parsed=parsed,
            metadata=LLMCallMetadata(
                agent=agent_name,
                provider="fake-groq",
                model="fake-llama",
                input_tokens=20,
                output_tokens=10,
                total_tokens=30,
            ),
        )


class _StubBrowserSession:
    async def list_tools(self) -> list[str]:
        return ["browser_navigate", "browser_snapshot"]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        return "heading 'Catálogo de Produtos'"


class _StubBrowserClient:
    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        yield _StubBrowserSession()


class _StubSandboxTriageClient(FastMCPTriageClient):
    def __init__(self, artifacts_dir: Path) -> None:
        super().__init__()
        self._artifacts_dir = artifacts_dir

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]:
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        trace_file = self._artifacts_dir / "trace.zip"
        trace_file.write_bytes(b"zip")
        return {
            "run_id": "run_chk_1",
            "test_filename": test_filename,
            "target_url": target_url or "http://127.0.0.1:3000",
            "exit_code": 1,
            "timed_out": False,
            "duration_seconds": 0.25,
            "stdout": "FAILED test_repro - AssertionError",
            "stderr": "",
            "artifacts_dir": str(self._artifacts_dir),
            "trace_path": str(trace_file),
            "video_path": None,
            "screenshot_path": None,
        }


# ---------------------------------------------------------------------------
# 1. Sandbox timeout handling & QA Judge timeout guardrail
# ---------------------------------------------------------------------------


def test_sandbox_timeout_returns_structured_failure_and_preserves_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    scratch_dir.mkdir()
    (scratch_dir / ".gitkeep").write_text("", encoding="utf-8")
    spec_file = scratch_dir / "test_timeout_case.py"
    spec_file.write_text("def test_hang():\n    assert True\n", encoding="utf-8")

    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setattr(triage_mcp, "_reset_target_app_state", lambda _env: None)

    def _raise_timeout(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(
            cmd=args[0],
            timeout=kwargs["timeout"],
            output=b"collected 1 item\nrunning...",
            stderr=b"waiting on selector",
        )

    monkeypatch.setattr(triage_mcp.subprocess, "run", _raise_timeout)

    result = triage_mcp.run_repro_test_in_sandbox(
        test_filename="test_timeout_case.py",
        timeout_seconds=3,
        target_url="http://target-app-frontend:3000",
    )

    assert result.timed_out is True
    assert result.exit_code == -1
    assert result.target_url == "http://target-app-frontend:3000"
    assert "collected 1 item" in result.stdout
    assert "waiting on selector" in result.stderr
    assert "[sandbox] Execução excedeu timeout rígido de 3s." in result.stderr
    assert result.duration_seconds >= 0.0
    assert (scratch_dir / ".gitkeep").is_file()


def test_sandbox_real_subprocess_timeout_enforced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    scratch_dir.mkdir()
    (scratch_dir / ".gitkeep").write_text("", encoding="utf-8")
    (scratch_dir / "test_real_hang.py").write_text(
        "import time\n\ndef test_hang() -> None:\n    time.sleep(10)\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setattr(triage_mcp, "_reset_target_app_state", lambda _env: None)

    result = triage_mcp.run_repro_test_in_sandbox(
        test_filename="test_real_hang.py",
        timeout_seconds=1,
        target_url="http://127.0.0.1:3000",
    )

    assert result.timed_out is True
    assert result.exit_code == -1
    assert "[sandbox] Execução excedeu timeout rígido de 1s." in result.stderr
    assert (scratch_dir / ".gitkeep").is_file()


def test_qa_judge_guardrail_blocks_confirmed_on_sandbox_timeout() -> None:
    state = create_initial_state(
        report_id="TIMEOUT-GUARD-01",
        raw_report="Botão travou no checkout.",
        target_url="http://127.0.0.1:3000",
    )
    state["test_artifact"] = TestArtifact(
        test_filename="test_repro_timeout_a1.py",
        spec_path="e2e/.scratch/test_repro_timeout_a1.py",
        test_code="def test_repro(page): pass",
        target_url="http://127.0.0.1:3000",
        exit_code=-1,
        timed_out=True,
        stderr="[sandbox] Execução excedeu timeout rígido de 45s.",
    )
    state["test_exit_code"] = -1

    update = asyncio.run(
        run_qa_judge_agent(
            state,
            llm_client=_SingleVerdictLLM(
                QAVerdict(decision="CONFIRMED", reason="Timeout significa bug.")
            ),
        )
    )

    verdict = update["qa_verdict"]
    assert isinstance(verdict, QAVerdict)
    assert verdict.decision == "RETRY"
    assert verdict.feedback_for_retry is not None
    assert "timed_out=True" in verdict.reason


# ---------------------------------------------------------------------------
# 2. Safe artifact cleanup and rotation in e2e/.scratch/
# ---------------------------------------------------------------------------


def test_cleanup_preserves_gitkeep_and_rotates_old_specs_and_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    artifacts_dir = scratch_dir / "artifacts"
    artifacts_dir.mkdir(parents=True)

    gitkeep = scratch_dir / ".gitkeep"
    gitkeep.write_text("", encoding="utf-8")

    now_ts = time.time()
    old_ts = now_ts - (48 * 3600)
    mid_ts = now_ts - (2 * 3600)
    recent_ts = now_ts - 60

    # Make .gitkeep ancient to verify it is NEVER deleted even under aggressive retention.
    os.utime(gitkeep, (old_ts, old_ts))

    spec_old = scratch_dir / "test_old_bug.py"
    spec_mid = scratch_dir / "test_mid_bug.py"
    spec_recent = scratch_dir / "test_recent_bug.py"
    spec_protected = scratch_dir / "test_active_run.py"
    for spec, ts in [
        (spec_old, old_ts),
        (spec_mid, mid_ts),
        (spec_recent, recent_ts),
        (spec_protected, old_ts),
    ]:
        spec.write_text("def test_x():\n    assert True\n", encoding="utf-8")
        os.utime(spec, (ts, ts))

    run_old = artifacts_dir / "run_001_old"
    run_mid = artifacts_dir / "run_002_mid"
    run_recent = artifacts_dir / "run_003_recent"
    run_protected = artifacts_dir / "run_004_active"
    for run_dir, ts in [
        (run_old, old_ts),
        (run_mid, mid_ts),
        (run_recent, recent_ts),
        (run_protected, old_ts),
    ]:
        run_dir.mkdir()
        trace = run_dir / "trace.zip"
        trace.write_bytes(b"0123456789")
        os.utime(trace, (ts, ts))
        os.utime(run_dir, (ts, ts))

    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))

    # Dry run reports what would be removed without deleting anything.
    dry_result = triage_mcp.cleanup_scratch_artifacts(
        max_age_hours=24.0,
        max_spec_files=1,
        max_artifact_runs=1,
        exclude_names={"test_active_run.py", "run_004_active"},
        dry_run=True,
        now_timestamp=now_ts,
    )
    assert set(dry_result.removed_files) == {"test_old_bug.py", "test_mid_bug.py"}
    assert set(dry_result.removed_dirs) == {"run_001_old", "run_002_mid"}
    assert dry_result.preserved_gitkeep is True
    assert dry_result.bytes_reclaimed > 0
    assert spec_old.is_file()
    assert run_old.is_dir()

    # Real run deletes old/excess items while preserving newest, protected, and .gitkeep.
    real_result = triage_mcp.cleanup_scratch_artifacts(
        max_age_hours=24.0,
        max_spec_files=1,
        max_artifact_runs=1,
        exclude_names={"test_active_run.py", "run_004_active"},
        dry_run=False,
        now_timestamp=now_ts,
    )
    assert set(real_result.removed_files) == {"test_old_bug.py", "test_mid_bug.py"}
    assert set(real_result.removed_dirs) == {"run_001_old", "run_002_mid"}
    assert real_result.preserved_gitkeep is True

    assert gitkeep.is_file()
    assert spec_recent.is_file()
    assert spec_protected.is_file()
    assert not spec_old.exists()
    assert not spec_mid.exists()
    assert run_recent.is_dir()
    assert run_protected.is_dir()
    assert not run_old.exists()
    assert not run_mid.exists()

    # Even with zero retention and zero max counts, .gitkeep MUST survive.
    zero_result = triage_mcp.cleanup_scratch_artifacts(
        max_age_hours=0.0,
        max_spec_files=0,
        max_artifact_runs=0,
        now_timestamp=now_ts + 10,
    )
    assert zero_result.preserved_gitkeep is True
    assert gitkeep.is_file()


def test_cleanup_blocks_operations_outside_scratch_and_escaping_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    outside_dir = tmp_path / "outside"
    scratch_dir.mkdir()
    outside_dir.mkdir()

    outside_file = outside_dir / "precious.txt"
    outside_file.write_text("do not delete", encoding="utf-8")

    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))

    # Explicit target_dir outside scratch must be rejected.
    with pytest.raises(ValueError, match="bloqueada fora de e2e/.scratch"):
        triage_mcp.cleanup_scratch_artifacts(target_dir=outside_dir)

    # Traversal target_dir must be rejected.
    with pytest.raises(ValueError, match="bloqueada fora de e2e/.scratch"):
        triage_mcp.cleanup_scratch_artifacts(target_dir=scratch_dir / ".." / "outside")

    # Misconfigured E2E_SCRATCH_DIR pointing to repo root must be rejected.
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(REPO_ROOT))
    with pytest.raises(ValueError, match="inseguro bloqueado"):
        triage_mcp.cleanup_scratch_artifacts()

    # Symlink detection must fail-closed before deleting anything.
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    fake_link_file = scratch_dir / "test_symlink_escape.py"
    try:
        fake_link_file.symlink_to(outside_file)
    except OSError:
        # Windows environments without Developer Mode may disallow symlink creation;
        # simulate symlink detection deterministically so the guard is always tested.
        fake_link_file.write_text("placeholder", encoding="utf-8")
        real_is_symlink = Path.is_symlink

        def _patched_is_symlink(self: Path) -> bool:
            if self.name == "test_symlink_escape.py":
                return True
            return real_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", _patched_is_symlink)

    with pytest.raises(ValueError, match="Symlink não permitido"):
        triage_mcp.cleanup_scratch_artifacts(max_age_hours=0.0, max_spec_files=0)

    assert outside_file.read_text(encoding="utf-8") == "do not delete"


# ---------------------------------------------------------------------------
# 3. Checkpointer safe serialization, allowlist blocking, and clean closure
# ---------------------------------------------------------------------------


def test_checkpointer_roundtrip_serializes_all_orchestrator_state_contracts_without_warnings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scratch_dir = tmp_path / "scratch"
    reports_dir = tmp_path / "reports"
    artifacts_dir = tmp_path / "artifacts" / "run_1"
    checkpoint_db = tmp_path / "hardened_checkpoints.db"

    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    deps = FactoryDependencies(
        llm_client=_ScriptedFlowLLM(),
        triage_client=_StubSandboxTriageClient(artifacts_dir=artifacts_dir),
        browser_client=_StubBrowserClient(),
        max_nav_steps=2,
    )

    with caplog.at_level(logging.WARNING, logger="langgraph"):
        final_state = asyncio.run(
            run_factory(
                report_id="CHK-HARDENED-01",
                raw_report="Busca com '%' retorna HTTP 500.",
                target_url="http://127.0.0.1:3000",
                checkpoint_db=checkpoint_db,
                deps=deps,
            )
        )

        async def _reload() -> dict[str, Any]:
            async with open_checkpoint_saver(checkpoint_db) as saver:
                graph = build_factory_graph(deps, checkpointer=saver)
                snapshot = await graph.aget_state(
                    {"configurable": {"thread_id": "CHK-HARDENED-01"}}
                )
                return dict(snapshot.values)

        reloaded = asyncio.run(_reload())

    assert final_state["final_status"] == "CONFIRMED"
    assert isinstance(reloaded["triage"], TriageResult)
    assert len(reloaded["attempts"]) == 1
    assert isinstance(reloaded["attempts"][0], ReproAttempt)
    assert isinstance(reloaded["test_artifact"], TestArtifact)
    assert isinstance(reloaded["qa_verdict"], QAVerdict)
    assert len(reloaded["llm_calls"]) == 4
    assert all(isinstance(call, LLMCallMetadata) for call in reloaded["llm_calls"])

    warning_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "Deserializing unregistered type" not in warning_text
    assert "Blocked deserialization" not in warning_text


def test_checkpoint_serializer_blocks_unregistered_custom_types() -> None:
    serde = build_checkpoint_serializer()
    assert serde.pickle_fallback is False
    assert set(ALLOWED_CHECKPOINT_MSGPACK_TYPES) == {
        TriageResult,
        ReproAttempt,
        TestArtifact,
        QAVerdict,
        LLMCallMetadata,
    }

    # Allowed contract round-trips as a real Pydantic model instance.
    allowed_model = TriageResult(
        is_duplicate=False,
        severity="medium",
        target_route="/cart",
        hypothesis="Cupom acumulado.",
    )
    loaded_allowed = serde.loads_typed(serde.dumps_typed(allowed_model))
    assert isinstance(loaded_allowed, TriageResult)
    assert loaded_allowed == allowed_model

    # Unregistered external model MUST NOT be instantiated during deserialization.
    untrusted = _UntrustedExternalModel(secret="should-not-instantiate")
    loaded_untrusted = serde.loads_typed(serde.dumps_typed(untrusted))
    assert not isinstance(loaded_untrusted, _UntrustedExternalModel)
    assert loaded_untrusted == {"secret": "should-not-instantiate"}


def test_open_checkpoint_saver_closes_connection_on_normal_and_error_exit(
    tmp_path: Path,
) -> None:
    checkpoint_db = tmp_path / "lifecycle.db"

    async def _run_lifecycle() -> tuple[Any, Any]:
        async with open_checkpoint_saver(checkpoint_db) as saver_ok:
            conn_ok = saver_ok.conn
            async with conn_ok.execute("SELECT 1") as cur:
                row = await cur.fetchone()
                assert row == (1,)

        conn_err: Any = None
        with pytest.raises(RuntimeError, match="boom"):
            async with open_checkpoint_saver(checkpoint_db) as saver_err:
                conn_err = saver_err.conn
                raise RuntimeError("boom")

        return conn_ok, conn_err

    conn_ok, conn_err = asyncio.run(_run_lifecycle())
    assert conn_ok._running is False
    assert conn_err._running is False


# ---------------------------------------------------------------------------
# 4. Internal HTTP reset, pre-installed Playwright MCP binary, Docker & CI sanity
# ---------------------------------------------------------------------------


def test_target_app_reset_endpoint_and_sandbox_http_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "reset_api.db"
    monkeypatch.setenv("TARGET_APP_DB_PATH", str(db_file))
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    reset_seed = _load_module("target_app_reset_seed_p4", BACKEND_DIR / "reset_seed.py")
    reset_seed.reset_database(db_file)
    backend_main = _load_module("target_app_backend_main_p4", BACKEND_DIR / "main.py")

    client = TestClient(backend_main.app)
    client.post("/api/cart/coupon", json={"code": "DESC10"})
    assert client.get("/api/cart").json()["total"] == 5.0

    reset_resp = client.post("/api/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json() == {"status": "reset"}
    assert client.get("/api/cart").json()["total"] == 15.0

    # Verify _reset_target_app_state uses HTTP POST when TARGET_APP_RESET_URL is set.
    captured_requests: list[tuple[str, str]] = []

    class _FakeHttpResponse:
        status = 200

        def __enter__(self) -> _FakeHttpResponse:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

    def _fake_urlopen(req: Any, timeout: float = 15) -> _FakeHttpResponse:
        captured_requests.append((req.full_url, req.get_method()))
        assert timeout == 15
        return _FakeHttpResponse()

    monkeypatch.setenv("TARGET_APP_RESET_URL", "http://target-app-backend:8001/api/reset")
    monkeypatch.setattr(triage_mcp, "urlopen", _fake_urlopen)
    triage_mcp._reset_target_app_state(os.environ.copy())
    assert captured_requests == [("http://target-app-backend:8001/api/reset", "POST")]


def test_playwright_mcp_uses_preinstalled_binary_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLAYWRIGHT_MCP_BIN", "playwright-mcp")
    spec = playwright_mcp.build_playwright_mcp_command(
        headless=True,
        isolated=True,
        browser="chromium",
    )
    assert "@playwright/mcp@latest" not in spec.args
    assert "-y" not in spec.args
    assert "--headless" in spec.args
    assert "--isolated" in spec.args
    assert "--browser" in spec.args
    assert "chromium" in spec.args


def test_docker_compose_dockerignore_and_ci_workflow_enforce_phase4_contract() -> None:
    dockerignore_lines = {
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required_ignore in {
        ".env",
        ".env.*",
        "!.env.example",
        "!.gitignore",
        ".venv/",
        ".git/",
        "*.db",
        "frontend/node_modules/",
        "frontend/dist/",
        "e2e/.scratch/*",
        "!e2e/.scratch/.gitkeep",
    }:
        assert required_ignore in dockerignore_lines

    dockerfile_text = (REPO_ROOT / "docker" / "Dockerfile.factory-runner").read_text(
        encoding="utf-8"
    )
    assert "FROM node:22-slim AS frontend-builder" in dockerfile_text
    assert "COPY --from=frontend-builder /frontend/dist /app/frontend/dist" in dockerfile_text
    assert "USER factory" in dockerfile_text

    compose_data = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose_data["services"]
    assert {"target-app-backend", "target-app-frontend", "factory-runner"}.issubset(services.keys())

    backend = services["target-app-backend"]
    frontend = services["target-app-frontend"]
    runner = services["factory-runner"]

    # Target-app stays strictly internal with healthchecks and zero host port bindings.
    assert "ports" not in backend
    assert "ports" not in frontend
    assert "healthcheck" in backend
    assert "healthcheck" in frontend
    assert backend["networks"] == ["sandbox-net"]
    assert frontend["networks"] == ["sandbox-net"]
    assert compose_data["networks"]["sandbox-net"]["internal"] is True

    # Runner has init + ipc=host, internal target URLs, and clean volumes.
    assert runner["init"] is True
    assert runner["ipc"] == "host"
    assert runner["environment"]["TARGET_APP_URL"] == "http://target-app-frontend:3000"
    assert runner["environment"]["TARGET_APP_API_URL"] == "http://target-app-backend:8001"
    assert runner["environment"]["LANGGRAPH_STRICT_MSGPACK"] == "true"
    assert "./data/reports:/app/data/reports" in runner["volumes"]
    assert "./e2e/.scratch:/app/e2e/.scratch" in runner["volumes"]

    # CI workflow defines both required jobs without LLM key dependencies and builds frontend SPA.
    ci_data = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    triggers = ci_data.get("on") or ci_data.get(True)
    assert "main" in triggers["push"]["branches"]
    assert "main" in triggers["pull_request"]["branches"]
    assert {"quality-and-unit", "e2e-sandbox"}.issubset(ci_data["jobs"].keys())
    for job_name in ("quality-and-unit", "e2e-sandbox"):
        step_runs = " ".join(
            str(step.get("run", "")) for step in ci_data["jobs"][job_name].get("steps", [])
        )
        assert "npm ci && npm run build" in step_runs
