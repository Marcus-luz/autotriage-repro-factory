"""Automated tests for Phase 3 LangGraph orchestration, agents, LLM fallback, and checkpointer."""

from __future__ import annotations

import asyncio
import json
import operator
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, get_args, get_origin, get_type_hints

import pytest
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel, ValidationError

from orchestrator.agents.repro import ReproStepDecision
from orchestrator.agents.test_writer import GeneratedTestSpec
from orchestrator.cli import main as cli_main
from orchestrator.graph import (
    FactoryDependencies,
    build_factory_graph,
    run_factory,
)
from orchestrator.llm_factory import (
    LLMConfigurationError,
    LLMExhaustedError,
    LLMRateLimitError,
    ResilientLLMRouter,
    StructuredInvocationResult,
    _build_gemini_provider,
    create_llm_client,
    extract_retry_after_seconds,
    has_live_llm_credentials,
    is_fallback_eligible_error,
)
from orchestrator.mcp_client import (
    BrowserMCPSession,
    FastMCPTriageClient,
)
from orchestrator.state import (
    FactoryState,
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TestArtifact,
    TriageResult,
    create_initial_state,
)


@dataclass
class RecordedLLMCall:
    """Captured prompt messages and agent name for strict assertions."""

    agent_name: str
    schema_name: str
    messages: list[BaseMessage]


class ScriptedFakeLLMClient:
    """Deterministic in-memory StructuredLLMClient for zero-API-call unit tests."""

    def __init__(
        self,
        handler: Callable[[str, type[BaseModel], Sequence[BaseMessage], int], BaseModel],
    ) -> None:
        self._handler = handler
        self.calls: list[RecordedLLMCall] = []
        self._agent_counts: dict[str, int] = {}

    async def invoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
        *,
        agent_name: str,
    ) -> StructuredInvocationResult[Any]:
        count = self._agent_counts.get(agent_name, 0) + 1
        self._agent_counts[agent_name] = count
        self.calls.append(
            RecordedLLMCall(
                agent_name=agent_name,
                schema_name=schema.__name__,
                messages=list(messages),
            )
        )
        parsed = self._handler(agent_name, schema, messages, count)
        assert isinstance(parsed, schema), (
            f"Fake LLM returned {type(parsed).__name__}, expected {schema.__name__}"
        )
        metadata = LLMCallMetadata(
            agent=agent_name,
            provider="fake-groq",
            model="fake-llama-3.3",
            input_tokens=100,
            output_tokens=25,
            total_tokens=125,
            fallback_used=False,
        )
        return StructuredInvocationResult(parsed=parsed, metadata=metadata)

    def calls_for(self, agent_name: str) -> list[RecordedLLMCall]:
        return [call for call in self.calls if call.agent_name == agent_name]


@dataclass
class FakeBrowserSession:
    """In-memory Playwright MCP session returning deterministic text Accessibility Snapshots."""

    snapshots: list[str]
    console_log: str = ""
    network_log: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    _snap_idx: int = 0

    async def list_tools(self) -> list[str]:
        return [
            "browser_navigate",
            "browser_snapshot",
            "browser_click",
            "browser_type",
            "browser_press_key",
            "browser_select_option",
            "browser_wait_for",
            "browser_console_messages",
            "browser_network_requests",
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        self.tool_calls.append((name, dict(arguments)))
        if name == "browser_snapshot":
            idx = min(self._snap_idx, len(self.snapshots) - 1)
            self._snap_idx += 1
            return self.snapshots[idx]
        if name == "browser_console_messages":
            return self.console_log
        if name == "browser_network_requests":
            return self.network_log
        return f"ok:{name}"


class FakeBrowserMCPClient:
    """Tracks browser session openings without launching Chromium."""

    def __init__(
        self,
        *,
        snapshots: list[str] | None = None,
        console_log: str = "",
        network_log: str = "",
    ) -> None:
        self.snapshots = snapshots or ["- heading 'Seu Carrinho'\n- textbox 'Cupom de desconto'"]
        self.console_log = console_log
        self.network_log = network_log
        self.sessions_opened = 0
        self.sessions: list[FakeBrowserSession] = []

    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        self.sessions_opened += 1
        sess = FakeBrowserSession(
            snapshots=list(self.snapshots),
            console_log=self.console_log,
            network_log=self.network_log,
        )
        self.sessions.append(sess)
        yield sess


class InMemorySandboxTriageClient(FastMCPTriageClient):
    """Uses real FastMCP for backlog/write/publish, but simulates sandbox pytest execution."""

    def __init__(
        self,
        *,
        artifacts_root: Path,
        exit_code: int = 1,
        timed_out: bool = False,
        stdout: str = "FAILED test_repro - AssertionError: Total negativo inesperado: -R$ 5,00",
        stderr: str = "",
        create_artifacts: bool = True,
    ) -> None:
        super().__init__()
        self._artifacts_root = artifacts_root
        self._exit_code = exit_code
        self._timed_out = timed_out
        self._stdout = stdout
        self._stderr = stderr
        self._create_artifacts = create_artifacts
        self.sandbox_runs: list[dict[str, Any]] = []

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]:
        run_index = len(self.sandbox_runs) + 1
        run_dir = self._artifacts_root / f"run_{run_index}"
        run_dir.mkdir(parents=True, exist_ok=True)

        trace_path: str | None = None
        video_path: str | None = None
        screenshot_path: str | None = None

        if self._create_artifacts and self._exit_code != 0 and not self._timed_out:
            trace_file = run_dir / "trace.zip"
            video_file = run_dir / "video.webm"
            shot_file = run_dir / "failure.png"
            trace_file.write_bytes(b"fake-trace")
            video_file.write_bytes(b"fake-video")
            shot_file.write_bytes(b"fake-png")
            trace_path = str(trace_file)
            video_path = str(video_file)
            screenshot_path = str(shot_file)

        payload = {
            "run_id": f"sim_run_{run_index}",
            "test_filename": test_filename,
            "target_url": target_url or "http://127.0.0.1:3000",
            "exit_code": self._exit_code,
            "timed_out": self._timed_out,
            "duration_seconds": 0.42,
            "stdout": self._stdout,
            "stderr": self._stderr,
            "artifacts_dir": str(run_dir),
            "trace_path": trace_path,
            "video_path": video_path,
            "screenshot_path": screenshot_path,
        }
        self.sandbox_runs.append(payload)
        return payload


# ---------------------------------------------------------------------------
# (a) Contratos Pydantic v2 e reducer de histórico no FactoryState
# ---------------------------------------------------------------------------


def test_pydantic_contracts_and_factory_state_reducers() -> None:
    triage = TriageResult(
        is_duplicate=False,
        severity="high",
        target_route="cart",  # should be normalized with leading slash
        hypothesis="  Cupom DESC10 aplicado repetidas vezes gera total negativo.  ",
    )
    assert triage.target_route == "/cart"
    assert triage.hypothesis == "Cupom DESC10 aplicado repetidas vezes gera total negativo."

    with pytest.raises(ValidationError):
        TriageResult(
            is_duplicate=False,
            severity="urgent",  # type: ignore[arg-type]
            target_route="/cart",
            hypothesis="invalid severity",
        )

    attempt1 = ReproAttempt(
        attempt_number=1,
        reproduced=True,
        steps_executed=["navigate -> /cart", "click -> Aplicar Cupom"],
        console_errors=[],
        network_errors=[],
    )
    attempt2 = ReproAttempt(
        attempt_number=2,
        reproduced=False,
        steps_executed=["navigate -> /cart"],
        console_errors=["TypeError"],
        network_errors=["POST /api/cart/coupon -> 500"],
    )
    assert attempt1.attempt_number == 1

    with pytest.raises(ValidationError):
        ReproAttempt(attempt_number=0, reproduced=False)

    artifact = TestArtifact(
        test_filename="test_repro_bug1_a1.py",
        spec_path="e2e/.scratch/test_repro_bug1_a1.py",
        test_code="def test_repro(page): assert False",
        target_url="http://127.0.0.1:3000",
        exit_code=1,
    )
    assert artifact.exit_code == 1

    verdict = QAVerdict(
        decision="RETRY",
        reason="Seletor instável",
        feedback_for_retry="Usar get_by_role('button', name='Aplicar Cupom')",
    )
    assert verdict.decision == "RETRY"

    hints = get_type_hints(FactoryState, include_extras=True)
    attempts_hint = hints["attempts"]
    assert get_origin(attempts_hint) is Annotated
    attempts_args = get_args(attempts_hint)
    assert attempts_args[1] is operator.add
    combined_attempts = attempts_args[1]([attempt1], [attempt2])
    assert [att.attempt_number for att in combined_attempts] == [1, 2]

    for token_field in ("input_tokens", "output_tokens", "total_tokens"):
        token_hint = hints[token_field]
        assert get_origin(token_hint) is Annotated
        assert get_args(token_hint)[1] is operator.add

    initial = create_initial_state(
        report_id="BUG-001",
        raw_report="Cupom DESC10 aplicado duas vezes deixa total negativo.",
        target_url="http://127.0.0.1:3000/",
    )
    assert initial["target_url"] == "http://127.0.0.1:3000"
    assert initial["max_attempts"] == 4
    assert initial["attempt_count"] == 0
    assert initial["attempts"] == []
    assert initial["final_status"] == "QUEUED"


# ---------------------------------------------------------------------------
# (b) Early exit em ticket duplicado (browser e agentes seguintes nunca rodam)
# ---------------------------------------------------------------------------


def test_duplicate_ticket_triggers_early_exit_without_opening_browser(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        messages: Sequence[BaseMessage],
        _count: int,
    ) -> BaseModel:
        assert agent_name == "triage"
        prompt_text = "\n".join(str(m.content) for m in messages)
        # Confirms real FastMCP search_existing_issues ran against mock_backlog.json
        assert "ISSUE-001" in prompt_text
        return TriageResult(
            is_duplicate=True,
            duplicate_of_id="ISSUE-001",
            severity="high",
            target_route="/checkout",
            hypothesis="Duplicata direta da ISSUE-001 sobre cupom DESC10.",
        )

    fake_llm = ScriptedFakeLLMClient(fake_handler)
    fake_browser = FakeBrowserMCPClient()
    triage_client = FastMCPTriageClient()

    deps = FactoryDependencies(
        llm_client=fake_llm,
        triage_client=triage_client,
        browser_client=fake_browser,
    )

    final_state = asyncio.run(
        run_factory(
            report_id="DUP-001",
            raw_report="Quando aplico cupom DESC10 duas vezes o total fica negativo no checkout",
            target_url="http://127.0.0.1:3000",
            checkpoint_db=tmp_path / "checkpoints.db",
            deps=deps,
        )
    )

    assert final_state["final_status"] == "DUPLICATE"
    assert final_state["triage"] is not None
    assert final_state["triage"].is_duplicate is True
    assert final_state["triage"].duplicate_of_id == "ISSUE-001"
    assert final_state["attempt_count"] == 0
    assert final_state["attempts"] == []
    assert final_state["qa_verdict"] is None

    # Critical invariants: browser never opened, repro/test_writer/qa_judge never called
    assert fake_browser.sessions_opened == 0
    assert fake_llm.calls_for("repro") == []
    assert fake_llm.calls_for("test_writer") == []
    assert fake_llm.calls_for("qa_judge") == []
    assert len(fake_llm.calls_for("triage")) == 1

    # Published report files exist with DUPLICATE status
    assert final_state["published_report_json"] is not None
    assert final_state["published_report_md"] is not None
    report_json = json.loads(Path(final_state["published_report_json"]).read_text(encoding="utf-8"))
    assert report_json["status"] == "DUPLICATE"
    assert report_json["artifacts"]["duplicate_of_id"] == "ISSUE-001"


# ---------------------------------------------------------------------------
# (c) Fluxo CONFIRMED na 1.ª tentativa publicando relatório completo
# ---------------------------------------------------------------------------


def test_confirmed_bug_on_first_attempt_publishes_full_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    reports_dir = tmp_path / "reports"
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    sample_test_code = (
        "import os\n"
        "from playwright.sync_api import Page\n\n"
        "def test_repro(page: Page) -> None:\n"
        "    base_url = os.environ['TARGET_APP_URL'].rstrip('/')\n"
        "    page.goto(f'{base_url}/products')\n"
        "    assert page.get_by_role('alert').count() == 0\n"
    )

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        _messages: Sequence[BaseMessage],
        count: int,
    ) -> BaseModel:
        if agent_name == "triage":
            return TriageResult(
                is_duplicate=False,
                duplicate_of_id=None,
                severity="high",
                target_route="/products",
                hypothesis="Busca com '%' dispara HTTP 500 no backend.",
            )
        if agent_name == "repro":
            if count == 1:
                return ReproStepDecision(
                    action="type",
                    reasoning="Digitar '%' na busca para acionar o erro 500.",
                    element_description="Buscar produtos",
                    ref="e12",
                    text="%",
                    submit=True,
                )
            return ReproStepDecision(
                action="finish",
                reasoning="HTTP 500 confirmado no console e alerta visível.",
                reproduced=True,
                observed_behavior="Alerta HTTP 500 apareceu após buscar '%'.",
            )
        if agent_name == "test_writer":
            return GeneratedTestSpec(
                test_code=sample_test_code,
                expected_failure_assertion="A busca por '%' não deve exibir erro HTTP 500.",
            )
        if agent_name == "qa_judge":
            return QAVerdict(
                decision="CONFIRMED",
                reason="O teste falhou de forma determinística na asserção de erro HTTP 500.",
                feedback_for_retry=None,
            )
        raise AssertionError(f"Agente inesperado: {agent_name}")

    fake_llm = ScriptedFakeLLMClient(fake_handler)
    fake_browser = FakeBrowserMCPClient(
        snapshots=[
            "- heading 'Catálogo de Produtos'\n- textbox 'Buscar produtos' [ref=e12]",
            "- heading 'Catálogo de Produtos'\n- alert 'Erro HTTP 500 ao buscar produtos'",
        ],
        console_log="[error] Failed to load resource: status of 500",
        network_log="GET /api/products?q=%25 => 500",
    )
    triage_client = InMemorySandboxTriageClient(
        artifacts_root=artifacts_root,
        exit_code=1,
        stdout="FAILED test_repro - AssertionError: expected 0 alerts, got 1 (HTTP 500)",
    )
    deps = FactoryDependencies(
        llm_client=fake_llm,
        triage_client=triage_client,
        browser_client=fake_browser,
        max_nav_steps=4,
    )

    final_state = asyncio.run(
        run_factory(
            report_id="BUG-500-SEARCH",
            raw_report="Buscar por '%' no catálogo retorna HTTP 500.",
            target_url="http://127.0.0.1:3000",
            checkpoint_db=tmp_path / "checkpoints.db",
            deps=deps,
        )
    )

    assert final_state["final_status"] == "CONFIRMED"
    assert final_state["attempt_count"] == 1
    assert len(final_state["attempts"]) == 1
    assert final_state["attempts"][0].reproduced is True
    assert any("500" in err for err in final_state["attempts"][0].console_errors)
    assert any("500" in err for err in final_state["attempts"][0].network_errors)

    assert final_state["generated_spec_path"] is not None
    spec_file = Path(final_state["generated_spec_path"])
    assert spec_file.is_file()
    assert spec_file.resolve().parent == scratch_dir.resolve()
    assert final_state["test_exit_code"] == 1
    assert final_state["trace_path"] is not None and Path(final_state["trace_path"]).is_file()
    assert final_state["qa_verdict"] is not None
    assert final_state["qa_verdict"].decision == "CONFIRMED"

    # Token usage accumulated across all 5 LLM invocations (1 triage + 2 repro + 1 writer + 1 judge)
    assert len(final_state["llm_calls"]) == 5
    assert final_state["total_tokens"] == 625

    assert final_state["published_report_json"] is not None
    report_json = json.loads(Path(final_state["published_report_json"]).read_text(encoding="utf-8"))
    assert report_json["status"] == "CONFIRMED"
    assert report_json["artifacts"]["attempt_count"] == 1
    assert report_json["artifacts"]["trace_path"] == final_state["trace_path"]


# ---------------------------------------------------------------------------
# (d) Ciclo RETRY com feedback + Hard Limit determinístico na 4.ª tentativa
# ---------------------------------------------------------------------------


def test_retry_feedback_loop_and_deterministic_hard_limit_at_4_attempts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    reports_dir = tmp_path / "reports"
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    repro_prompts_received: list[str] = []

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        messages: Sequence[BaseMessage],
        count: int,
    ) -> BaseModel:
        if agent_name == "triage":
            return TriageResult(
                is_duplicate=False,
                severity="medium",
                target_route="/checkout",
                hypothesis="Verificar se botão Pix está ausente.",
            )
        if agent_name == "repro":
            repro_prompts_received.append("\n".join(str(m.content) for m in messages))
            return ReproStepDecision(
                action="finish",
                reasoning=f"Exploração tentativa {count}: botão Pix presente e funcional.",
                reproduced=False,
                observed_behavior="Botão Pagar com Pix visível e funcional.",
            )
        if agent_name == "test_writer":
            return GeneratedTestSpec(
                test_code=(
                    "import os\n"
                    "from playwright.sync_api import Page\n\n"
                    "def test_repro(page: Page) -> None:\n"
                    "    assert True\n"
                ),
                expected_failure_assertion="Verifica presença do botão Pix no checkout.",
            )
        if agent_name == "qa_judge":
            return QAVerdict(
                decision="RETRY",
                reason=f"Tentativa {count} não reproduziu falha.",
                feedback_for_retry=(
                    f"FEEDBACK_TENTATIVA_{count}: testar fluxo completo de checkout."
                ),
            )
        raise AssertionError(f"Agente inesperado: {agent_name}")

    fake_llm = ScriptedFakeLLMClient(fake_handler)
    fake_browser = FakeBrowserMCPClient()
    triage_client = InMemorySandboxTriageClient(
        artifacts_root=artifacts_root,
        exit_code=0,
        stdout="1 passed in 0.25s",
        create_artifacts=False,
    )
    deps = FactoryDependencies(
        llm_client=fake_llm,
        triage_client=triage_client,
        browser_client=fake_browser,
        max_nav_steps=2,
    )

    final_state = asyncio.run(
        run_factory(
            report_id="FALSE-PIX-001",
            raw_report="Usuário diz que o botão de Pix sumiu do checkout.",
            target_url="http://127.0.0.1:3000",
            max_attempts=4,
            checkpoint_db=tmp_path / "checkpoints.db",
            deps=deps,
        )
    )

    # Hard Limit MUST stop deterministically at exactly 4 attempts
    assert final_state["final_status"] == "needs-human-triage"
    assert final_state["attempt_count"] == 4
    assert len(final_state["attempts"]) == 4
    assert [att.attempt_number for att in final_state["attempts"]] == [1, 2, 3, 4]
    assert fake_browser.sessions_opened == 4
    assert len(fake_llm.calls_for("qa_judge")) == 4

    # Feedback from attempt N MUST be delivered to Repro Agent on attempt N+1
    assert "FEEDBACK_TENTATIVA_1" in repro_prompts_received[1]
    assert "FEEDBACK_TENTATIVA_2" in repro_prompts_received[2]
    assert "FEEDBACK_TENTATIVA_3" in repro_prompts_received[3]

    assert final_state["published_report_json"] is not None
    report_json = json.loads(Path(final_state["published_report_json"]).read_text(encoding="utf-8"))
    assert report_json["status"] == "needs-human-triage"
    assert report_json["artifacts"]["attempt_count"] == 4


def test_qa_judge_escalate_stops_immediately_and_blocks_confirmed_when_test_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    reports_dir = tmp_path / "reports"
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        _messages: Sequence[BaseMessage],
        count: int,
    ) -> BaseModel:
        if agent_name == "triage":
            return TriageResult(
                is_duplicate=False,
                severity="low",
                target_route="/checkout",
                hypothesis="Checar Pix.",
            )
        if agent_name == "repro":
            return ReproStepDecision(
                action="finish",
                reproduced=False,
                observed_behavior="Pix normal.",
            )
        if agent_name == "test_writer":
            return GeneratedTestSpec(
                test_code="def test_repro(page): assert True",
                expected_failure_assertion="Pix funciona.",
            )
        if agent_name == "qa_judge":
            if count == 1:
                # Hallucinated CONFIRMED on exit_code == 0 -> guardrail must convert to RETRY!
                return QAVerdict(
                    decision="CONFIRMED",
                    reason="Falso positivo alucinado.",
                )
            return QAVerdict(
                decision="ESCALATE",
                reason="Funcionalidade saudável; relato falso.",
            )
        raise AssertionError(f"Agente inesperado: {agent_name}")

    deps = FactoryDependencies(
        llm_client=ScriptedFakeLLMClient(fake_handler),
        triage_client=InMemorySandboxTriageClient(
            artifacts_root=artifacts_root,
            exit_code=0,
            stdout="1 passed",
            create_artifacts=False,
        ),
        browser_client=FakeBrowserMCPClient(),
    )

    final_state = asyncio.run(
        run_factory(
            report_id="ESCALATE-GUARD-001",
            raw_report="Botão de Pix sumiu.",
            target_url="http://127.0.0.1:3000",
            checkpoint_db=tmp_path / "checkpoints.db",
            deps=deps,
        )
    )

    # Attempt 1 CONFIRMED with exit_code=0 was converted to RETRY; Attempt 2 ESCALATE stopped early.
    assert final_state["attempt_count"] == 2
    assert final_state["final_status"] == "needs-human-triage"
    assert final_state["qa_verdict"] is not None
    assert final_state["qa_verdict"].decision == "ESCALATE"


# ---------------------------------------------------------------------------
# (e) Prova explícita de isolamento estrito de contexto do QA Judge
# ---------------------------------------------------------------------------


def test_qa_judge_prompt_strictly_excludes_repro_and_test_writer_reasoning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    reports_dir = tmp_path / "reports"
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    sentinel_triage_hypothesis = "SENTINEL_TRIAGE_HYPOTHESIS_PRIVATE_901"
    sentinel_repro_reasoning = "SENTINEL_REPRO_CHAIN_OF_THOUGHT_PRIVATE_902"
    sentinel_repro_observed = "SENTINEL_REPRO_OBSERVED_BEHAVIOR_PRIVATE_903"
    sentinel_writer_assertion = "SENTINEL_WRITER_INTERNAL_REASONING_PRIVATE_904"

    raw_report = "Botão Confirmar Endereço no perfil não dispara nenhuma ação ao clicar."
    spec_code = (
        "import os\n"
        "from playwright.sync_api import Page\n\n"
        "def test_repro(page: Page) -> None:\n"
        "    # CODE_SENTINEL_ALLOWED_777\n"
        "    assert False, 'NO_PROFILE_REQUEST_SENT'\n"
    )
    sandbox_stdout = "FAILED test_repro - AssertionError: NO_PROFILE_REQUEST_SENT"
    sandbox_stderr = "STDERR_SANDBOX_MARKER_888"

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        _messages: Sequence[BaseMessage],
        _count: int,
    ) -> BaseModel:
        if agent_name == "triage":
            return TriageResult(
                is_duplicate=False,
                severity="medium",
                target_route="/profile",
                hypothesis=sentinel_triage_hypothesis,
            )
        if agent_name == "repro":
            return ReproStepDecision(
                action="finish",
                reasoning=sentinel_repro_reasoning,
                reproduced=True,
                observed_behavior=sentinel_repro_observed,
            )
        if agent_name == "test_writer":
            return GeneratedTestSpec(
                test_code=spec_code,
                expected_failure_assertion=sentinel_writer_assertion,
            )
        if agent_name == "qa_judge":
            return QAVerdict(
                decision="CONFIRMED",
                reason="Evidência objetiva confirma que botão não envia requisição.",
            )
        raise AssertionError(f"Agente inesperado: {agent_name}")

    fake_llm = ScriptedFakeLLMClient(fake_handler)
    deps = FactoryDependencies(
        llm_client=fake_llm,
        triage_client=InMemorySandboxTriageClient(
            artifacts_root=artifacts_root,
            exit_code=1,
            stdout=sandbox_stdout,
            stderr=sandbox_stderr,
            create_artifacts=True,
        ),
        browser_client=FakeBrowserMCPClient(),
    )

    final_state = asyncio.run(
        run_factory(
            report_id="ISOLATION-001",
            raw_report=raw_report,
            target_url="http://127.0.0.1:3000",
            checkpoint_db=tmp_path / "checkpoints.db",
            deps=deps,
        )
    )
    assert final_state["final_status"] == "CONFIRMED"

    judge_calls = fake_llm.calls_for("qa_judge")
    assert len(judge_calls) == 1
    judge_prompt = "\n".join(str(msg.content) for msg in judge_calls[0].messages)

    # STRICT ISOLATION: none of the upstream reasoning/history sentinels may leak into qa_judge!
    assert sentinel_triage_hypothesis not in judge_prompt
    assert sentinel_repro_reasoning not in judge_prompt
    assert sentinel_repro_observed not in judge_prompt
    assert sentinel_writer_assertion not in judge_prompt
    assert "navigate ->" not in judge_prompt

    # PERMITTED EVIDENCE MUST BE PRESENT
    assert raw_report in judge_prompt
    assert "CODE_SENTINEL_ALLOWED_777" in judge_prompt
    assert "exit_code: 1" in judge_prompt
    assert sandbox_stdout in judge_prompt
    assert sandbox_stderr in judge_prompt
    assert "trace_exists: True" in judge_prompt
    assert "video_exists: True" in judge_prompt
    assert "screenshot_exists: True" in judge_prompt


# ---------------------------------------------------------------------------
# (f) Fallback automático no llm_factory em erro de rate limit (429)
# ---------------------------------------------------------------------------


class _FailingProvider:
    def __init__(self, name: str, model: str, exc: Exception) -> None:
        self._name = name
        self._model = model
        self._exc = exc
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def model_name(self) -> str:
        return self._model

    async def ainvoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
    ) -> tuple[Any, int, int, int]:
        self.calls += 1
        raise self._exc


class _SuccessProvider:
    def __init__(self, name: str, model: str, output: BaseModel) -> None:
        self._name = name
        self._model = model
        self._output = output
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def model_name(self) -> str:
        return self._model

    async def ainvoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
    ) -> tuple[Any, int, int, int]:
        self.calls += 1
        return self._output, 42, 18, 60


def test_llm_factory_falls_back_on_rate_limit_429_and_reports_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = QAVerdict(decision="CONFIRMED", reason="Validado pelo provedor fallback.")

    primary = _FailingProvider(
        "groq",
        "llama-3.3-70b-versatile",
        RuntimeError("Error code: 429 - rate_limit_exceeded on Groq free tier"),
    )
    secondary = _SuccessProvider("gemini", "gemini-2.5-flash", expected)
    router = create_llm_client(providers=[primary, secondary])

    assert is_fallback_eligible_error(LLMRateLimitError("429")) is True
    assert is_fallback_eligible_error(RuntimeError("HTTP 503 Service Unavailable")) is True
    assert is_fallback_eligible_error(ValueError("invalid local schema bug")) is False

    result = asyncio.run(
        router.invoke_structured(
            QAVerdict,
            [SystemMessage(content="sys"), HumanMessage(content="user")],
            agent_name="qa_judge",
        )
    )

    assert primary.calls == 1
    assert secondary.calls == 1
    assert result.parsed == expected
    assert result.metadata.provider == "gemini"
    assert result.metadata.model == "gemini-2.5-flash"
    assert result.metadata.fallback_used is True
    assert result.metadata.total_tokens == 60

    # Both failing across all retry rounds raises LLMExhaustedError (sleep mocked for speed)
    sleeps: list[float] = []

    async def _noop_sleep(delay: float) -> None:
        sleeps.append(delay)

    both_failing = ResilientLLMRouter(
        [
            _FailingProvider("groq", "llama", LLMRateLimitError("429 Groq")),
            _FailingProvider("gemini", "flash", LLMRateLimitError("429 Gemini")),
        ],
        max_retry_rounds=2,
        backoff_schedule=(3.0, 6.0),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda: 0.2,
    )
    with pytest.raises(LLMExhaustedError) as exc_info:
        asyncio.run(
            both_failing.invoke_structured(
                QAVerdict,
                [HumanMessage(content="test")],
                agent_name="qa_judge",
            )
        )
    assert len(exc_info.value.errors) == 6
    assert sleeps == [pytest.approx(3.2), pytest.approx(6.2)]

    # Missing keys raises clear LLMConfigurationError
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(LLMConfigurationError):
        create_llm_client(load_env=False)


class _ScriptedSequenceProvider:
    """Provider returning/raising a scripted sequence of outcomes per call."""

    def __init__(self, name: str, model: str, outcomes: Sequence[BaseModel | Exception]) -> None:
        self._name = name
        self._model = model
        self._outcomes = list(outcomes)
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def model_name(self) -> str:
        return self._model

    async def ainvoke_structured(
        self,
        schema: type[Any],
        messages: Sequence[BaseMessage],
    ) -> tuple[Any, int, int, int]:
        idx = min(self.calls, len(self._outcomes) - 1)
        self.calls += 1
        outcome = self._outcomes[idx]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome, 50, 20, 70


def test_llm_factory_recovers_after_transient_429_and_503_with_backoff_and_retry_after() -> None:
    expected = QAVerdict(decision="CONFIRMED", reason="Recuperado após pico transitório.")

    # Scenario 1: Round 1 fails with Groq 429 (hint 4.2s) + Gemini 503; Round 2 succeeds on Gemini.
    recorded_sleeps_1: list[float] = []

    async def _sleep_1(delay: float) -> None:
        recorded_sleeps_1.append(delay)

    groq_1 = _ScriptedSequenceProvider(
        "groq",
        "llama-3.3-70b-versatile",
        [
            RuntimeError("Error code: 429 - Rate limit reached. Please try again in 4.2s."),
            RuntimeError("Error code: 429 - Rate limit reached."),
        ],
    )
    gemini_1 = _ScriptedSequenceProvider(
        "gemini",
        "gemini-3.8-flash",
        [
            RuntimeError("503 UNAVAILABLE: Temporary overload"),
            expected,
        ],
    )
    router_1 = create_llm_client(
        providers=[groq_1, gemini_1],
        max_retry_rounds=3,
        backoff_schedule=(3.0, 6.0, 10.0),
        sleep_fn=_sleep_1,
        jitter_fn=lambda: 0.25,
    )

    result_1 = asyncio.run(
        router_1.invoke_structured(
            QAVerdict,
            [HumanMessage(content="audit")],
            agent_name="qa_judge",
        )
    )
    assert result_1.parsed == expected
    assert result_1.metadata.provider == "gemini"
    assert result_1.metadata.fallback_used is True
    assert groq_1.calls == 2
    assert gemini_1.calls == 2
    assert recorded_sleeps_1 == [pytest.approx(4.45)]

    # Scenario 2: Full exponential schedule 3s -> 6s -> 10s, Groq recovers on 4th round.
    recorded_sleeps_2: list[float] = []

    async def _sleep_2(delay: float) -> None:
        recorded_sleeps_2.append(delay)

    groq_2 = _ScriptedSequenceProvider(
        "groq",
        "llama-3.3-70b-versatile",
        [
            LLMRateLimitError("429 TPM"),
            LLMRateLimitError("429 TPM"),
            LLMRateLimitError("429 TPM"),
            expected,
        ],
    )
    gemini_2 = _ScriptedSequenceProvider(
        "gemini",
        "gemini-3.8-flash",
        [
            RuntimeError("503 UNAVAILABLE"),
            RuntimeError("503 UNAVAILABLE"),
            RuntimeError("503 UNAVAILABLE"),
        ],
    )
    router_2 = create_llm_client(
        providers=[groq_2, gemini_2],
        max_retry_rounds=3,
        backoff_schedule=(3.0, 6.0, 10.0),
        sleep_fn=_sleep_2,
        jitter_fn=lambda: 0.25,
    )

    result_2 = asyncio.run(
        router_2.invoke_structured(
            QAVerdict,
            [HumanMessage(content="audit")],
            agent_name="qa_judge",
        )
    )
    assert result_2.parsed == expected
    assert result_2.metadata.provider == "groq"
    assert result_2.metadata.fallback_used is False
    assert groq_2.calls == 4
    assert gemini_2.calls == 3
    assert recorded_sleeps_2 == [
        pytest.approx(3.25),
        pytest.approx(6.25),
        pytest.approx(10.25),
    ]

    # Scenario 3: extract_retry_after_seconds parses headers and Groq/Gemini text formats.
    class _FakeResponse:
        headers = {"Retry-After": "3.5"}

    class _HeaderError(RuntimeError):
        response = _FakeResponse()

    assert extract_retry_after_seconds(_HeaderError("429")) == pytest.approx(3.5)
    assert extract_retry_after_seconds(
        RuntimeError("Rate limit reached. Please try again in 750ms.")
    ) == pytest.approx(0.75)
    assert extract_retry_after_seconds(RuntimeError("Please try again in 1m2.5s")) == pytest.approx(
        62.5
    )
    assert extract_retry_after_seconds(RuntimeError('{"retryDelay": "5s"}')) == pytest.approx(5.0)
    assert extract_retry_after_seconds(RuntimeError("503 UNAVAILABLE")) is None


def test_gemini_provider_omits_temperature_for_gemini_3x_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_kwargs: list[dict[str, Any]] = []

    class _FakeChatGoogleGenerativeAI:
        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.append(kwargs)

    monkeypatch.setattr(
        "langchain_google_genai.ChatGoogleGenerativeAI",
        _FakeChatGoogleGenerativeAI,
    )

    _build_gemini_provider(api_key="fake-key", model_name="gemini-3.8-flash", temperature=0.0)
    _build_gemini_provider(api_key="fake-key", model_name="models/gemini-3.0-pro", temperature=0.0)
    _build_gemini_provider(api_key="fake-key", model_name="gemini-2.5-flash", temperature=0.0)

    assert "temperature" not in captured_kwargs[0]
    assert captured_kwargs[0]["model"] == "gemini-3.8-flash"
    assert "temperature" not in captured_kwargs[1]
    assert captured_kwargs[1]["model"] == "models/gemini-3.0-pro"
    assert captured_kwargs[2]["temperature"] == 0.0
    assert captured_kwargs[2]["model"] == "gemini-2.5-flash"


# ---------------------------------------------------------------------------
# (g) Persistência do checkpointer AsyncSqliteSaver em SQLite temporário
# ---------------------------------------------------------------------------


def test_async_sqlite_checkpointer_persists_and_reloads_graph_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    checkpoint_db = tmp_path / "factory_checkpoints.db"
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    def fake_handler(
        agent_name: str,
        _schema: type[BaseModel],
        _messages: Sequence[BaseMessage],
        _count: int,
    ) -> BaseModel:
        assert agent_name == "triage"
        return TriageResult(
            is_duplicate=True,
            duplicate_of_id="ISSUE-002",
            severity="low",
            target_route="/products",
            hypothesis="Duplicata da ISSUE-002 (ordenação por preço ao recarregar).",
        )

    deps = FactoryDependencies(
        llm_client=ScriptedFakeLLMClient(fake_handler),
        triage_client=FastMCPTriageClient(),
        browser_client=FakeBrowserMCPClient(),
    )

    report_id = "CHK-PERSIST-001"
    final_state = asyncio.run(
        run_factory(
            report_id=report_id,
            raw_report="Filtro de ordenação por preço volta ao padrão ao dar F5 nos produtos.",
            target_url="http://127.0.0.1:3000",
            checkpoint_db=checkpoint_db,
            deps=deps,
        )
    )
    assert checkpoint_db.is_file()
    assert final_state["final_status"] == "DUPLICATE"

    async def _reload_persisted_state() -> dict[str, Any]:
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_db)) as checkpointer:
            graph = build_factory_graph(deps, checkpointer=checkpointer)
            snapshot = await graph.aget_state({"configurable": {"thread_id": report_id}})
            return dict(snapshot.values)

    reloaded = asyncio.run(_reload_persisted_state())
    assert reloaded["report_id"] == report_id
    assert reloaded["final_status"] == "DUPLICATE"
    assert reloaded["triage"].duplicate_of_id == "ISSUE-002"
    assert reloaded["total_tokens"] == 125
    assert reloaded["published_report_json"] == final_state["published_report_json"]


# ---------------------------------------------------------------------------
# Extra: CLI entrypoint smoke test (zero external calls)
# ---------------------------------------------------------------------------


def test_cli_entrypoint_formats_json_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_state = create_initial_state(
        report_id="CLI-TEST-1",
        raw_report="Teste CLI",
        target_url="http://127.0.0.1:3000",
    )
    fake_state["final_status"] = "DUPLICATE"
    fake_state["triage"] = TriageResult(
        is_duplicate=True,
        duplicate_of_id="ISSUE-001",
        severity="high",
        target_route="/checkout",
        hypothesis="Duplicata simulada.",
    )

    async def _fake_run_factory(**kwargs: Any) -> FactoryState:
        assert kwargs["report_id"] == "CLI-TEST-1"
        assert kwargs["target_url"] == "http://127.0.0.1:3000"
        return fake_state

    monkeypatch.setattr("orchestrator.cli.load_dotenv", lambda **_kwargs: False)
    monkeypatch.setattr("orchestrator.cli.run_factory", _fake_run_factory)

    exit_code = cli_main(
        [
            "--report",
            "Teste CLI",
            "--report-id",
            "CLI-TEST-1",
            "--target-url",
            "http://127.0.0.1:3000",
            "--json",
        ]
    )
    assert exit_code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["report_id"] == "CLI-TEST-1"
    assert printed["final_status"] == "DUPLICATE"
    assert printed["triage"]["duplicate_of_id"] == "ISSUE-001"


# ---------------------------------------------------------------------------
# (h) Smoke test opcional @pytest.mark.live_llm (ignorado se sem chaves reais)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_live_llm_structured_output_smoke() -> None:
    import os

    load_env = os.environ.get("RUN_LIVE_LLM", "").strip() == "1"
    if not has_live_llm_credentials(load_env=load_env):
        pytest.skip("GROQ_API_KEY/GEMINI_API_KEY não configuradas no ambiente para teste live_llm.")

    client = create_llm_client(load_env=load_env)
    messages = [
        SystemMessage(content="Classifique o relato de bug no esquema TriageResult."),
        HumanMessage(
            content=(
                "Relato: Ao clicar em Confirmar Endereço em /profile nada acontece.\n"
                "Backlog: nenhuma issue semelhante encontrada (is_duplicate deve ser false)."
            )
        ),
    ]
    result = asyncio.run(
        client.invoke_structured(
            TriageResult,
            messages,
            agent_name="live_smoke",
        )
    )
    assert isinstance(result.parsed, TriageResult)
    assert result.parsed.is_duplicate is False
    assert result.parsed.target_route.startswith("/")
    assert result.metadata.provider in {"groq", "gemini"}
