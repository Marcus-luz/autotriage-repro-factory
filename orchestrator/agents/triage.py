"""Triage Agent: searches backlog via FastMCP, classifies bug, and decides Early Exit."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from orchestrator.llm_factory import StructuredLLMClient
from orchestrator.mcp_client import TriageMCPClient
from orchestrator.state import FactoryState, TriageResult

TRIAGE_SYSTEM_PROMPT = """Você é o Triage Agent da fábrica AutoTriage & Repro Factory.

Seu papel é:
1. Analisar o relato bruto de bug enviado pelo usuário.
2. Comparar o relato com os resultados da busca no backlog (`search_existing_issues`).
3. Decidir se o ticket é duplicata (`is_duplicate=True`) de uma issue existente no backlog.
   - Marque `is_duplicate=True` e informe `duplicate_of_id` somente quando o relato descrever
     claramente o mesmo problema raiz de uma issue retornada no backlog.
   - Se não houver correspondência sólida, marque `is_duplicate=False` e `duplicate_of_id=None`.
4. Definir severidade (`low`, `medium`, `high`, `critical`), rota alvo na aplicação
   (por exemplo: `/products`, `/cart`, `/checkout`, `/profile`) e uma hipótese objetiva de causa.

Responda estritamente no esquema estruturado `TriageResult`.
"""


def build_triage_messages(
    raw_report: str,
    issue_search_result: dict[str, Any],
) -> list[BaseMessage]:
    """Build deterministic prompt messages for Triage Agent."""
    backlog_json = json.dumps(issue_search_result, ensure_ascii=False, indent=2)
    user_content = (
        f"## Relato Bruto do Bug\n{raw_report}\n\n"
        f"## Resultado de search_existing_issues (Backlog)\n```json\n{backlog_json}\n```\n\n"
        "Classifique o relato e indique se é duplicata."
    )
    return [
        SystemMessage(content=TRIAGE_SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ]


async def run_triage_agent(
    state: FactoryState,
    *,
    llm_client: StructuredLLMClient,
    triage_client: TriageMCPClient,
) -> dict[str, Any]:
    """Execute Triage Agent node using FastMCP backlog search and structured LLM output."""
    search_result = await triage_client.search_existing_issues(state["raw_report"])
    messages = build_triage_messages(state["raw_report"], search_result)

    invocation = await llm_client.invoke_structured(
        TriageResult,
        messages,
        agent_name="triage",
    )
    triage_result = invocation.parsed

    if triage_result.is_duplicate and not triage_result.duplicate_of_id:
        top_match_id = search_result.get("top_match_id")
        if isinstance(top_match_id, str) and top_match_id.strip():
            triage_result = triage_result.model_copy(
                update={"duplicate_of_id": top_match_id.strip()}
            )
    elif not triage_result.is_duplicate and triage_result.duplicate_of_id is not None:
        triage_result = triage_result.model_copy(update={"duplicate_of_id": None})

    metadata = invocation.metadata
    next_status = "DUPLICATE" if triage_result.is_duplicate else "RUNNING"

    return {
        "triage": triage_result,
        "final_status": next_status,
        "input_tokens": metadata.input_tokens,
        "output_tokens": metadata.output_tokens,
        "total_tokens": metadata.total_tokens,
        "llm_calls": [metadata],
    }
