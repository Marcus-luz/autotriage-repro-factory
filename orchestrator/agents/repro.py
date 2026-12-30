"""Repro Agent: explores target-app via @playwright/mcp Accessibility Snapshots (no Vision)."""

from __future__ import annotations

import os
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from orchestrator.llm_factory import StructuredLLMClient
from orchestrator.mcp_client import BrowserMCPClient, BrowserMCPSession
from orchestrator.state import FactoryState, LLMCallMetadata, ReproAttempt

DEFAULT_MAX_NAV_STEPS = 8
MAX_SNAPSHOT_CHARS = 12_000
MAX_LOG_CHARS = 3_000

REPRO_SYSTEM_PROMPT = """Você é o Repro Agent da fábrica AutoTriage & Repro Factory.

Seu objetivo é reproduzir o bug relatado navegando na aplicação alvo usando EXCLUSIVAMENTE
Accessibility Snapshots (texto estruturado do DOM acessível) e logs de console/rede.
NÃO existem screenshots nem visão computacional.

Regras rígidas:
1. Em cada passo, escolha exatamente UMA ação no esquema `ReproStepDecision`:
   - `navigate`: navegar para uma rota dentro da aplicação alvo (informe `url`).
   - `click`: clicar em um elemento visível no snapshot (informe `element_description` e `ref`).
   - `type`: digitar texto em um campo do snapshot (`element_description`, `ref`, `text`,
     opcionalmente `submit`).
   - `press_key`: pressionar uma tecla (informe `key`, ex.: `Enter`).
   - `select_option`: selecionar opção em `<select>` (`element_description`, `ref`, `values`).
   - `wait`: aguardar brevemente atualização assíncrona.
   - `finish`: encerrar a tentativa atual (informe `reproduced=True/False` e `observed_behavior`).
2. Seja objetivo e econômico em passos: assim que confirmar claramente o bug OU constatar que o
   comportamento funciona normalmente sem bug, emita `action="finish"`.
3. Nunca invente erros que não estejam visíveis no snapshot ou nos logs de console/rede.
"""


class ReproStepDecision(BaseModel):
    """Single bounded navigation action emitted by Repro Agent per step."""

    action: Literal[
        "navigate",
        "click",
        "type",
        "press_key",
        "select_option",
        "wait",
        "finish",
    ]
    reasoning: str = Field(
        default="",
        description="Raciocínio interno do Repro Agent (nunca repassado ao QA Judge).",
    )
    element_description: str | None = None
    ref: str | None = None
    text: str | None = None
    url: str | None = None
    key: str | None = None
    values: list[str] | None = None
    submit: bool = False
    reproduced: bool = False
    observed_behavior: str = ""


def resolve_max_nav_steps(explicit: int | None = None) -> int:
    """Resolve the per-attempt maximum number of navigation steps."""
    if explicit is not None:
        return max(1, explicit)
    raw = os.environ.get("MAX_REPRO_NAV_STEPS", "").strip()
    if not raw:
        return DEFAULT_MAX_NAV_STEPS
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_NAV_STEPS


def _resolve_same_origin_url(raw_url: str | None, base_target_url: str) -> str:
    base = base_target_url.rstrip("/") + "/"
    if not raw_url or not raw_url.strip():
        return base.rstrip("/")
    candidate = urljoin(base, raw_url.strip())
    base_parsed = urlparse(base)
    cand_parsed = urlparse(candidate)
    if (cand_parsed.scheme, cand_parsed.netloc) != (base_parsed.scheme, base_parsed.netloc):
        raise ValueError(
            f"Navegação para origem externa bloqueada: {candidate!r} "
            f"(permitido: {base_target_url!r})"
        )
    return candidate


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}\n...[truncado]"


def _dedupe_extend(target: list[str], items: list[str]) -> None:
    seen = set(target)
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            target.append(cleaned)


def _extract_error_lines(raw_text: str, *, kind: Literal["console", "network"]) -> list[str]:
    if not raw_text.strip():
        return []
    matches: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if kind == "console":
            if any(
                token in lowered
                for token in ("[error]", "error", "exception", "uncaught", "status of 500")
            ):
                matches.append(line)
        else:
            if any(
                token in lowered
                for token in (" 500", " 502", " 503", " 504", " 400", " 404", "=> 5", "failed")
            ):
                matches.append(line)
    return matches


async def _safe_call_tool(
    session: BrowserMCPSession,
    available_tools: set[str],
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[bool, str]:
    if available_tools and tool_name not in available_tools:
        return False, f"Ferramenta '{tool_name}' indisponível na sessão MCP."
    try:
        output = await session.call_tool(tool_name, arguments)
        return True, output
    except Exception as exc:
        return False, f"Erro ao executar {tool_name}: {exc}"


def _build_repro_step_messages(
    *,
    raw_report: str,
    target_url: str,
    target_route: str,
    hypothesis: str,
    attempt_number: int,
    step_number: int,
    max_steps: int,
    current_url: str,
    snapshot_text: str,
    steps_executed: list[str],
    console_errors: list[str],
    network_errors: list[str],
    feedback_for_retry: str | None,
    previous_attempts: list[ReproAttempt],
) -> list[BaseMessage]:
    sections: list[str] = [
        f"## Relato do Bug\n{raw_report}",
        (
            f"## Contexto da Tentativa\n"
            f"- Tentativa: {attempt_number}\n"
            f"- Passo atual: {step_number}/{max_steps}\n"
            f"- URL base: {target_url}\n"
            f"- Rota alvo inicial: {target_route}\n"
            f"- URL atual: {current_url}\n"
            f"- Hipótese de triagem: {hypothesis}"
        ),
    ]

    if feedback_for_retry:
        sections.append(f"## Feedback do QA Judge para esta Retentativa\n{feedback_for_retry}")

    if previous_attempts:
        prev_lines = [
            f"- Tentativa {att.attempt_number}: reproduced={att.reproduced}, "
            f"passos={len(att.steps_executed)}, observado={att.observed_behavior or 'N/A'}"
            for att in previous_attempts
        ]
        sections.append("## Resumo de Tentativas Anteriores\n" + "\n".join(prev_lines))

    if steps_executed:
        sections.append(
            "## Passos Já Executados Nesta Tentativa\n"
            + "\n".join(f"{idx}. {step}" for idx, step in enumerate(steps_executed, start=1))
        )

    if console_errors:
        sections.append(
            "## Erros de Console Capturados\n" + _truncate("\n".join(console_errors), MAX_LOG_CHARS)
        )

    if network_errors:
        sections.append(
            "## Erros de Rede Capturados\n" + _truncate("\n".join(network_errors), MAX_LOG_CHARS)
        )

    sections.append(
        "## Accessibility Snapshot Atual (Texto)\n```text\n"
        + _truncate(snapshot_text or "(snapshot vazio)", MAX_SNAPSHOT_CHARS)
        + "\n```"
    )

    return [
        SystemMessage(content=REPRO_SYSTEM_PROMPT),
        HumanMessage(content="\n\n".join(sections)),
    ]


async def run_repro_agent(
    state: FactoryState,
    *,
    llm_client: StructuredLLMClient,
    browser_client: BrowserMCPClient,
    max_nav_steps: int | None = None,
) -> dict[str, Any]:
    """Execute one bounded browser reproduction attempt using @playwright/mcp."""
    next_attempt = state["attempt_count"] + 1
    resolved_max_steps = resolve_max_nav_steps(max_nav_steps)

    triage = state.get("triage")
    target_route = triage.target_route if triage is not None else "/"
    hypothesis = triage.hypothesis if triage is not None else "Investigar relato na aplicação alvo."
    target_url = state["target_url"].rstrip("/")
    initial_url = _resolve_same_origin_url(target_route, target_url)

    qa_verdict = state.get("qa_verdict")
    feedback_for_retry = qa_verdict.feedback_for_retry if qa_verdict is not None else None

    steps_executed: list[str] = []
    console_errors: list[str] = []
    network_errors: list[str] = []
    current_url = initial_url
    reproduced = False
    observed_behavior = ""

    total_input_tokens = 0
    total_output_tokens = 0
    total_tokens = 0
    llm_calls: list[LLMCallMetadata] = []

    async with browser_client.session() as session:
        available_tools = set(await session.list_tools())

        ok_init, init_output = await _safe_call_tool(
            session,
            available_tools,
            "browser_navigate",
            {"url": initial_url},
        )
        steps_executed.append(
            f"navigate -> {initial_url}"
            if ok_init
            else f"navigate -> {initial_url} (falha: {init_output})"
        )

        for step_number in range(1, resolved_max_steps + 1):
            _, snapshot_text = await _safe_call_tool(
                session,
                available_tools,
                "browser_snapshot",
                {},
            )

            if "browser_console_messages" in available_tools:
                ok_console, console_text = await _safe_call_tool(
                    session,
                    available_tools,
                    "browser_console_messages",
                    {},
                )
                if ok_console:
                    _dedupe_extend(
                        console_errors,
                        _extract_error_lines(console_text, kind="console"),
                    )

            if "browser_network_requests" in available_tools:
                ok_network, network_text = await _safe_call_tool(
                    session,
                    available_tools,
                    "browser_network_requests",
                    {},
                )
                if ok_network:
                    _dedupe_extend(
                        network_errors,
                        _extract_error_lines(network_text, kind="network"),
                    )

            messages = _build_repro_step_messages(
                raw_report=state["raw_report"],
                target_url=target_url,
                target_route=target_route,
                hypothesis=hypothesis,
                attempt_number=next_attempt,
                step_number=step_number,
                max_steps=resolved_max_steps,
                current_url=current_url,
                snapshot_text=snapshot_text,
                steps_executed=steps_executed,
                console_errors=console_errors,
                network_errors=network_errors,
                feedback_for_retry=feedback_for_retry,
                previous_attempts=state.get("attempts", []),
            )

            invocation = await llm_client.invoke_structured(
                ReproStepDecision,
                messages,
                agent_name="repro",
            )
            decision = invocation.parsed
            meta = invocation.metadata
            total_input_tokens += meta.input_tokens
            total_output_tokens += meta.output_tokens
            total_tokens += meta.total_tokens
            llm_calls.append(meta)

            if decision.action == "finish":
                reproduced = decision.reproduced
                observed_behavior = decision.observed_behavior.strip()
                steps_executed.append(
                    f"finish (reproduced={reproduced}): {observed_behavior or 'sem resumo'}"
                )
                break

            if decision.action == "navigate":
                try:
                    dest = _resolve_same_origin_url(decision.url, target_url)
                    ok, out = await _safe_call_tool(
                        session,
                        available_tools,
                        "browser_navigate",
                        {"url": dest},
                    )
                    if ok:
                        current_url = dest
                        steps_executed.append(f"navigate -> {dest}")
                    else:
                        steps_executed.append(f"navigate -> {dest} (falha: {out})")
                except ValueError as exc:
                    steps_executed.append(f"navigate bloqueada: {exc}")
            elif decision.action == "click":
                args: dict[str, Any] = {
                    "element": decision.element_description or "elemento",
                    "ref": decision.ref or "",
                }
                ok, out = await _safe_call_tool(session, available_tools, "browser_click", args)
                label = decision.element_description or decision.ref or "elemento"
                steps_executed.append(
                    f"click -> {label}" if ok else f"click -> {label} (falha: {out})"
                )
            elif decision.action == "type":
                args = {
                    "element": decision.element_description or "campo",
                    "ref": decision.ref or "",
                    "text": decision.text or "",
                    "submit": bool(decision.submit),
                }
                ok, out = await _safe_call_tool(session, available_tools, "browser_type", args)
                label = decision.element_description or decision.ref or "campo"
                steps_executed.append(
                    f"type '{decision.text or ''}' -> {label}"
                    if ok
                    else f"type -> {label} (falha: {out})"
                )
            elif decision.action == "press_key":
                key = decision.key or "Enter"
                ok, out = await _safe_call_tool(
                    session,
                    available_tools,
                    "browser_press_key",
                    {"key": key},
                )
                steps_executed.append(
                    f"press_key -> {key}" if ok else f"press_key -> {key} (falha: {out})"
                )
            elif decision.action == "select_option":
                args = {
                    "element": decision.element_description or "select",
                    "ref": decision.ref or "",
                    "values": decision.values or [],
                }
                ok, out = await _safe_call_tool(
                    session,
                    available_tools,
                    "browser_select_option",
                    args,
                )
                label = decision.element_description or decision.ref or "select"
                steps_executed.append(
                    f"select_option {decision.values or []} -> {label}"
                    if ok
                    else f"select_option -> {label} (falha: {out})"
                )
            elif decision.action == "wait":
                ok, out = await _safe_call_tool(
                    session,
                    available_tools,
                    "browser_wait_for",
                    {"time": 1},
                )
                steps_executed.append("wait 1s" if ok else f"wait (falha: {out})")

        # Final error sweep after the loop concludes.
        if "browser_console_messages" in available_tools:
            ok_console, console_text = await _safe_call_tool(
                session,
                available_tools,
                "browser_console_messages",
                {},
            )
            if ok_console:
                _dedupe_extend(
                    console_errors,
                    _extract_error_lines(console_text, kind="console"),
                )

        if "browser_network_requests" in available_tools:
            ok_network, network_text = await _safe_call_tool(
                session,
                available_tools,
                "browser_network_requests",
                {},
            )
            if ok_network:
                _dedupe_extend(
                    network_errors,
                    _extract_error_lines(network_text, kind="network"),
                )

    attempt = ReproAttempt(
        attempt_number=next_attempt,
        reproduced=reproduced,
        steps_executed=steps_executed,
        console_errors=console_errors,
        network_errors=network_errors,
        observed_behavior=observed_behavior,
        final_url=current_url,
    )

    return {
        "attempts": [attempt],
        "attempt_count": next_attempt,
        "input_tokens": total_input_tokens,
        "output_tokens": total_output_tokens,
        "total_tokens": total_tokens,
        "llm_calls": llm_calls,
    }
