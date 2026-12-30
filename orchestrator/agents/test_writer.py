"""Test Writer Agent: writes pytest-playwright scratch test and executes it in sandbox."""

from __future__ import annotations

import os
import re
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from orchestrator.llm_factory import StructuredLLMClient
from orchestrator.mcp_client import TriageMCPClient
from orchestrator.state import FactoryState, ReproAttempt, TestArtifact

DEFAULT_SANDBOX_TIMEOUT_SECONDS = 45
MAX_FEEDBACK_LOG_CHARS = 3_000

TEST_WRITER_SYSTEM_PROMPT = """Você é o Test Writer Agent da fábrica AutoTriage & Repro Factory.

Seu papel é escrever um teste Python limpo, autônomo e determinístico com `pytest-playwright`
para verificar o bug relatado na aplicação alvo.

Regras obrigatórias do código gerado:
1. Defina uma única função `def test_repro(page: Page) -> None:` importando `os` e
   `from playwright.sync_api import Page, expect`.
2. Leia a URL base exclusivamente de `os.environ["TARGET_APP_URL"].rstrip("/")`.
3. Use seletores acessíveis determinísticos (`get_by_role`, `get_by_label`, `get_by_text`, ou IDs
   estáveis quando necessário).
4. **Regra de Ouro da Prova de Bug:** o teste DEVE afirmar o **comportamento saudável esperado**
   pelo usuário.
   - Se o bug realmente existir na aplicação, a asserção de comportamento saudável vai FALHAR
     (`exit_code != 0`), gerando trace, vídeo e screenshot no sandbox.
   - Se a funcionalidade estiver funcionando corretamente (relato falso), o teste deve PASSAR
     (`exit_code == 0`).
   - NUNCA escreva `assert False` artificialmente ou forje falhas não ligadas ao estado real da app.
5. Não use `time.sleep` longo; mantenha o teste rápido (< 15s).
6. Retorne código Python puro sem cercas Markdown em `test_code`.
"""


class GeneratedTestSpec(BaseModel):
    """Structured code generation payload returned by the Test Writer LLM."""

    test_code: str = Field(
        min_length=1,
        description="Código Python completo de um teste pytest-playwright válido.",
    )
    expected_failure_assertion: str = Field(
        min_length=1,
        description="Descrição curta da asserção de comportamento saudável verificada pelo teste.",
    )


def resolve_sandbox_timeout(explicit: int | None = None) -> int:
    """Resolve sandbox execution timeout in seconds (default 45s per AGENTS.md)."""
    if explicit is not None:
        return max(1, min(120, explicit))
    raw = os.environ.get("SANDBOX_TEST_TIMEOUT_SECONDS", "").strip()
    if not raw:
        return DEFAULT_SANDBOX_TIMEOUT_SECONDS
    try:
        return max(1, min(120, int(raw)))
    except ValueError:
        return DEFAULT_SANDBOX_TIMEOUT_SECONDS


def build_scratch_test_filename(report_id: str, attempt_number: int) -> str:
    """Create a deterministic scratch filename matching ^test_[A-Za-z0-9_]+\\.py$."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", report_id).strip("_").lower()
    if not cleaned:
        cleaned = "report"
    cleaned = cleaned[:40].strip("_") or "report"
    return f"test_repro_{cleaned}_a{attempt_number}.py"


def strip_markdown_code_fences(code: str) -> str:
    """Remove accidental markdown ```python fences around generated code."""
    stripped = code.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


def build_test_writer_messages(
    *,
    raw_report: str,
    target_url: str,
    target_route: str,
    hypothesis: str,
    latest_attempt: ReproAttempt | None,
    feedback_for_retry: str | None,
    previous_stdout: str | None,
    previous_stderr: str | None,
) -> list[BaseMessage]:
    """Build prompt messages for Test Writer Agent."""
    sections = [
        f"## Relato Bruto do Bug\n{raw_report}",
        (
            f"## Alvo\n"
            f"- TARGET_APP_URL: {target_url}\n"
            f"- Rota alvo: {target_route}\n"
            f"- Hipótese: {hypothesis}"
        ),
    ]

    if latest_attempt is not None:
        steps_block = "\n".join(f"- {step}" for step in latest_attempt.steps_executed) or "- nenhum"
        console_block = "\n".join(f"- {err}" for err in latest_attempt.console_errors) or "- nenhum"
        network_block = "\n".join(f"- {err}" for err in latest_attempt.network_errors) or "- nenhum"
        sections.append(
            f"## Evidências da Última Tentativa de Reprodução (#{latest_attempt.attempt_number})\n"
            f"- Reproduzido na exploração: {latest_attempt.reproduced}\n"
            f"- URL final: {latest_attempt.final_url or 'N/A'}\n"
            f"- Comportamento observado: {latest_attempt.observed_behavior or 'N/A'}\n"
            f"- Passos executados:\n{steps_block}\n"
            f"- Erros de console:\n{console_block}\n"
            f"- Erros de rede:\n{network_block}"
        )

    if feedback_for_retry:
        sections.append(f"## Feedback do QA Judge da Tentativa Anterior\n{feedback_for_retry}")

    if previous_stdout or previous_stderr:
        prev_out = (previous_stdout or "")[-MAX_FEEDBACK_LOG_CHARS:]
        prev_err = (previous_stderr or "")[-MAX_FEEDBACK_LOG_CHARS:]
        sections.append(
            "## Saída Anterior do Sandbox (para correção)\n"
            f"### stdout\n```text\n{prev_out}\n```\n"
            f"### stderr\n```text\n{prev_err}\n```"
        )

    return [
        SystemMessage(content=TEST_WRITER_SYSTEM_PROMPT),
        HumanMessage(content="\n\n".join(sections)),
    ]


async def run_test_writer_agent(
    state: FactoryState,
    *,
    llm_client: StructuredLLMClient,
    triage_client: TriageMCPClient,
    sandbox_timeout_seconds: int | None = None,
) -> dict[str, Any]:
    """Generate a pytest-playwright scratch test, save it in e2e/.scratch/, and run it."""
    triage = state.get("triage")
    target_route = triage.target_route if triage is not None else "/"
    hypothesis = triage.hypothesis if triage is not None else "Validar bug relatado."
    attempts = state.get("attempts", [])
    latest_attempt = attempts[-1] if attempts else None
    attempt_number = state["attempt_count"] or (
        latest_attempt.attempt_number if latest_attempt is not None else 1
    )

    qa_verdict = state.get("qa_verdict")
    feedback_for_retry = qa_verdict.feedback_for_retry if qa_verdict is not None else None

    messages = build_test_writer_messages(
        raw_report=state["raw_report"],
        target_url=state["target_url"],
        target_route=target_route,
        hypothesis=hypothesis,
        latest_attempt=latest_attempt,
        feedback_for_retry=feedback_for_retry,
        previous_stdout=state.get("test_stdout"),
        previous_stderr=state.get("test_stderr"),
    )

    invocation = await llm_client.invoke_structured(
        GeneratedTestSpec,
        messages,
        agent_name="test_writer",
    )
    cleaned_code = strip_markdown_code_fences(invocation.parsed.test_code)
    test_filename = build_scratch_test_filename(state["report_id"], attempt_number)

    write_payload = await triage_client.write_scratch_test(
        filename=test_filename,
        content=cleaned_code,
    )
    spec_path = str(write_payload.get("absolute_path") or write_payload.get("relative_path") or "")

    resolved_timeout = resolve_sandbox_timeout(sandbox_timeout_seconds)
    run_payload = await triage_client.run_repro_test_in_sandbox(
        test_filename=test_filename,
        timeout_seconds=resolved_timeout,
        target_url=state["target_url"],
    )

    artifact = TestArtifact(
        test_filename=test_filename,
        spec_path=spec_path,
        test_code=cleaned_code,
        target_url=str(run_payload.get("target_url") or state["target_url"]),
        run_id=run_payload.get("run_id"),
        exit_code=int(run_payload["exit_code"]),
        timed_out=bool(run_payload.get("timed_out", False)),
        duration_seconds=float(run_payload.get("duration_seconds", 0.0)),
        stdout=str(run_payload.get("stdout", "")),
        stderr=str(run_payload.get("stderr", "")),
        artifacts_dir=run_payload.get("artifacts_dir"),
        trace_path=run_payload.get("trace_path"),
        video_path=run_payload.get("video_path"),
        screenshot_path=run_payload.get("screenshot_path"),
    )

    metadata = invocation.metadata
    return {
        "test_artifact": artifact,
        "generated_spec_path": artifact.spec_path,
        "test_exit_code": artifact.exit_code,
        "test_stdout": artifact.stdout,
        "test_stderr": artifact.stderr,
        "trace_path": artifact.trace_path,
        "video_path": artifact.video_path,
        "screenshot_path": artifact.screenshot_path,
        "input_tokens": metadata.input_tokens,
        "output_tokens": metadata.output_tokens,
        "total_tokens": metadata.total_tokens,
        "llm_calls": [metadata],
    }
