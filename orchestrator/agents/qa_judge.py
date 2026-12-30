"""Independent QA Judge Agent with STRICT context isolation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from orchestrator.llm_factory import StructuredLLMClient
from orchestrator.state import FactoryState, QAVerdict

MAX_JUDGE_OUTPUT_CHARS = 6_000

QA_JUDGE_SYSTEM_PROMPT = """Você é o Independent QA Judge da fábrica AutoTriage & Repro Factory.

Você atua como auditor independente. Você NÃO tem acesso ao histórico de raciocínio de nenhum
outro agente e DEVE julgar exclusivamente com base nas 3 evidências objetivas fornecidas:
1. O relato bruto original do usuário (`raw_report`).
2. O código fonte do teste automatizado gerado (`test_*.py`).
3. O resultado real da execução desse teste no sandbox (`exit_code`, `timed_out`, `stdout`,
   `stderr` e existência de artefatos de falha: trace, vídeo e screenshot).

Critérios estritos de veredito (`QAVerdict`):
- `CONFIRMED`:
  - O teste testa genuinamente o cenário descrito em `raw_report`.
  - O teste FALHOU (`exit_code != 0` e `timed_out == False`) por uma asserção legítima de
    comportamento esperado que comprova o bug relatado (não por erro de sintaxe, import,
    seletor quebrado ou `assert False` artificial).
- `RETRY`:
  - O teste falhou por erro de infraestrutura/sintaxe/seletor/timeout ou testou fluxo incompleto
    e uma nova tentativa pode corrigi-lo.
  - SEMPRE forneça `feedback_for_retry` claro e acionável quando emitir `RETRY`.
- `ESCALATE`:
  - O teste executou corretamente o fluxo relatado e PASSOU (`exit_code == 0`), indicando que o
    relato provavelmente é falso/inválido ou irreproduzível sem intervenção humana.
"""


class QAJudgeEvidence(BaseModel):
    """Strictly isolated input contract for Independent QA Judge.

    By design, this model excludes `attempts`, `ReproAttempt`, `triage.hypothesis`,
    and any chain-of-thought from `repro.py` or `test_writer.py`.
    """

    raw_report: str
    spec_filename: str
    spec_code: str
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    trace_exists: bool
    video_exists: bool
    screenshot_exists: bool


def _path_exists(raw_path: str | None) -> bool:
    if not raw_path:
        return False
    try:
        return Path(raw_path).is_file()
    except OSError:
        return False


def _read_spec_code(spec_path: str | None, fallback_code: str) -> str:
    if spec_path:
        path = Path(spec_path)
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                pass
    return fallback_code


def extract_qa_judge_evidence(state: FactoryState) -> QAJudgeEvidence:
    """Extract ONLY the permitted objective evidence from FactoryState."""
    artifact = state.get("test_artifact")
    spec_path = state.get("generated_spec_path") or (
        artifact.spec_path if artifact is not None else None
    )
    fallback_code = artifact.test_code if artifact is not None else ""
    spec_code = _read_spec_code(spec_path, fallback_code)

    if artifact is not None:
        spec_filename = artifact.test_filename
        exit_code = artifact.exit_code
        timed_out = artifact.timed_out
        stdout = artifact.stdout
        stderr = artifact.stderr
        trace_path = artifact.trace_path or state.get("trace_path")
        video_path = artifact.video_path or state.get("video_path")
        screenshot_path = artifact.screenshot_path or state.get("screenshot_path")
    else:
        spec_filename = Path(spec_path).name if spec_path else "unknown_spec.py"
        exit_code = state["test_exit_code"] if state.get("test_exit_code") is not None else -1
        timed_out = False
        stdout = state.get("test_stdout") or ""
        stderr = state.get("test_stderr") or ""
        trace_path = state.get("trace_path")
        video_path = state.get("video_path")
        screenshot_path = state.get("screenshot_path")

    return QAJudgeEvidence(
        raw_report=state["raw_report"],
        spec_filename=spec_filename,
        spec_code=spec_code,
        exit_code=exit_code,
        timed_out=timed_out,
        stdout=stdout,
        stderr=stderr,
        trace_exists=_path_exists(trace_path),
        video_exists=_path_exists(video_path),
        screenshot_exists=_path_exists(screenshot_path),
    )


def build_qa_judge_messages(evidence: QAJudgeEvidence) -> list[BaseMessage]:
    """Build strictly isolated prompt messages using ONLY QAJudgeEvidence."""
    stdout_excerpt = evidence.stdout[-MAX_JUDGE_OUTPUT_CHARS:]
    stderr_excerpt = evidence.stderr[-MAX_JUDGE_OUTPUT_CHARS:]

    user_content = (
        f"## Relato Bruto do Bug (raw_report)\n{evidence.raw_report}\n\n"
        f"## Teste Gerado ({evidence.spec_filename})\n```python\n{evidence.spec_code}\n```\n\n"
        f"## Resultado da Execução no Sandbox\n"
        f"- exit_code: {evidence.exit_code}\n"
        f"- timed_out: {evidence.timed_out}\n"
        f"- trace_exists: {evidence.trace_exists}\n"
        f"- video_exists: {evidence.video_exists}\n"
        f"- screenshot_exists: {evidence.screenshot_exists}\n\n"
        f"### stdout\n```text\n{stdout_excerpt}\n```\n\n"
        f"### stderr\n```text\n{stderr_excerpt}\n```\n\n"
        "Emita seu veredito independente no formato `QAVerdict`."
    )
    return [
        SystemMessage(content=QA_JUDGE_SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ]


async def run_qa_judge_agent(
    state: FactoryState,
    *,
    llm_client: StructuredLLMClient,
) -> dict[str, Any]:
    """Evaluate generated test and sandbox execution strictly in isolation."""
    evidence = extract_qa_judge_evidence(state)
    messages = build_qa_judge_messages(evidence)

    invocation = await llm_client.invoke_structured(
        QAVerdict,
        messages,
        agent_name="qa_judge",
    )
    verdict = invocation.parsed

    # Deterministic anti-hallucination guardrail: a passing or timed-out test cannot confirm a bug.
    if verdict.decision == "CONFIRMED" and (evidence.exit_code == 0 or evidence.timed_out):
        verdict = QAVerdict(
            decision="RETRY",
            reason=(
                "Guarda determinística impediu CONFIRMED porque o teste no sandbox não falhou "
                f"de forma válida (exit_code={evidence.exit_code}, "
                f"timed_out={evidence.timed_out}). "
                f"Motivo original do juiz: {verdict.reason}"
            ),
            feedback_for_retry=(
                "O teste no sandbox passou (exit_code=0) ou excedeu o timeout. "
                "Revise os seletores e garanta que a asserção valida o comportamento saudável "
                "esperado, ou verifique se o bug realmente é reproduzível."
            ),
        )

    metadata = invocation.metadata
    return {
        "qa_verdict": verdict,
        "input_tokens": metadata.input_tokens,
        "output_tokens": metadata.output_tokens,
        "total_tokens": metadata.total_tokens,
        "llm_calls": [metadata],
    }
