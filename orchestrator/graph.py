"""LangGraph StateGraph orchestration with AsyncSqliteSaver and Hard Limit (<= 4)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from orchestrator.agents.qa_judge import run_qa_judge_agent
from orchestrator.agents.repro import run_repro_agent
from orchestrator.agents.test_writer import run_test_writer_agent
from orchestrator.agents.triage import run_triage_agent
from orchestrator.llm_factory import StructuredLLMClient, create_llm_client
from orchestrator.mcp_client import (
    REPO_ROOT,
    BrowserMCPClient,
    FastMCPTriageClient,
    PlaywrightMCPClient,
    TriageMCPClient,
)
from orchestrator.state import (
    FactoryState,
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TestArtifact,
    TriageResult,
    create_initial_state,
    resolve_max_repro_attempts,
)

DEFAULT_CHECKPOINT_REL = "data/factory.db"

# Explicit msgpack deserialization allowlist restricted strictly to project state contracts.
ALLOWED_CHECKPOINT_MSGPACK_TYPES: tuple[type[Any], ...] = (
    TriageResult,
    ReproAttempt,
    TestArtifact,
    QAVerdict,
    LLMCallMetadata,
)


def build_checkpoint_serializer() -> JsonPlusSerializer:
    """Create a hardened JsonPlusSerializer allowing only safe built-ins and state contracts."""
    return JsonPlusSerializer(
        pickle_fallback=False,
        allowed_msgpack_modules=ALLOWED_CHECKPOINT_MSGPACK_TYPES,
    )


@asynccontextmanager
async def open_checkpoint_saver(
    checkpoint_db: str | Path | None = None,
) -> AsyncIterator[AsyncSqliteSaver]:
    """Open AsyncSqliteSaver with explicit msgpack allowlist and guaranteed connection close."""
    db_path = resolve_checkpoint_db_path(checkpoint_db)
    serde = build_checkpoint_serializer()
    async with aiosqlite.connect(str(db_path)) as conn:
        checkpointer = AsyncSqliteSaver(conn, serde=serde)
        await checkpointer.setup()
        yield checkpointer


@dataclass(frozen=True)
class FactoryDependencies:
    """Injectable runtime dependencies for building and testing the factory graph."""

    llm_client: StructuredLLMClient
    triage_client: TriageMCPClient
    browser_client: BrowserMCPClient
    max_nav_steps: int | None = None
    sandbox_timeout_seconds: int | None = None


def resolve_checkpoint_db_path(checkpoint_db: str | Path | None = None) -> Path:
    """Resolve SQLite checkpoint file path and ensure its parent directory exists."""
    candidate: Path | None = None

    if checkpoint_db is not None and str(checkpoint_db).strip():
        candidate = Path(str(checkpoint_db).strip())
    else:
        explicit_env = os.environ.get("CHECKPOINT_DB_PATH", "").strip()
        if explicit_env:
            candidate = Path(explicit_env)
        else:
            db_url = os.environ.get("DATABASE_URL", "").strip()
            if db_url.startswith("sqlite:///"):
                raw_path = db_url.removeprefix("sqlite:///")
                if raw_path and raw_path != ":memory:":
                    candidate = Path(raw_path)

    if candidate is None:
        candidate = REPO_ROOT / DEFAULT_CHECKPOINT_REL
    elif not candidate.is_absolute():
        candidate = REPO_ROOT / candidate

    resolved = candidate.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def route_after_triage(state: FactoryState) -> Literal["publish_report", "repro"]:
    """Early exit on duplicates without ever opening the browser."""
    triage = state.get("triage")
    if triage is not None and triage.is_duplicate:
        return "publish_report"
    return "repro"


def route_after_qa_judge(state: FactoryState) -> Literal["publish_report", "repro"]:
    """Route QA verdict enforcing the deterministic Hard Limit (attempt_count >= max_attempts)."""
    verdict = state.get("qa_verdict")
    max_attempts = max(1, state.get("max_attempts") or resolve_max_repro_attempts())

    if verdict is None:
        return "publish_report"
    if verdict.decision in {"CONFIRMED", "ESCALATE"}:
        return "publish_report"
    if state["attempt_count"] >= max_attempts:
        return "publish_report"
    return "repro"


def determine_final_status(state: FactoryState) -> str:
    """Determine final ticket status deterministically from typed state."""
    triage = state.get("triage")
    if triage is not None and triage.is_duplicate:
        return "DUPLICATE"
    verdict = state.get("qa_verdict")
    if verdict is not None and verdict.decision == "CONFIRMED":
        return "CONFIRMED"
    return "needs-human-triage"


def _build_report_summary(state: FactoryState, final_status: str) -> str:
    triage = state.get("triage")
    verdict = state.get("qa_verdict")
    attempts_count = state["attempt_count"]
    max_attempts = state["max_attempts"]

    if final_status == "DUPLICATE":
        dup_id = triage.duplicate_of_id if triage is not None else "desconhecido"
        hypothesis = triage.hypothesis if triage is not None else ""
        return (
            f"Ticket identificado como duplicata da issue {dup_id} "
            "(Early Exit sem abrir navegador). "
            f"Hipótese: {hypothesis}".strip()
        )

    if final_status == "CONFIRMED":
        reason = verdict.reason if verdict is not None else "Reprodução validada pelo QA Judge."
        return (
            f"Bug confirmado de forma reproduzível após {attempts_count} tentativa(s) "
            f"(exit_code={state.get('test_exit_code')}). Veredito QA: {reason}"
        )

    if verdict is not None and verdict.decision == "ESCALATE":
        return (
            f"Encaminhado para triagem humana (needs-human-triage) na tentativa {attempts_count} "
            f"por decisão ESCALATE do QA Judge: {verdict.reason}"
        )

    reason = verdict.reason if verdict is not None else "Sem veredito conclusivo."
    return (
        f"Encaminhado para triagem humana (needs-human-triage) ao atingir o Hard Limit "
        f"determinístico de {attempts_count}/{max_attempts} tentativas. Último veredito: {reason}"
    )


def _build_report_artifacts(state: FactoryState) -> dict[str, Any]:
    triage = state.get("triage")
    verdict = state.get("qa_verdict")
    attempts = state.get("attempts", [])

    artifacts: dict[str, Any] = {
        "target_url": state["target_url"],
        "attempt_count": state["attempt_count"],
        "max_attempts": state["max_attempts"],
        "token_usage": {
            "input_tokens": state.get("input_tokens", 0),
            "output_tokens": state.get("output_tokens", 0),
            "total_tokens": state.get("total_tokens", 0),
            "llm_calls": len(state.get("llm_calls", [])),
        },
    }

    if triage is not None:
        artifacts["triage"] = triage.model_dump()
        if triage.duplicate_of_id:
            artifacts["duplicate_of_id"] = triage.duplicate_of_id

    if attempts:
        artifacts["attempts_summary"] = [
            {
                "attempt_number": att.attempt_number,
                "reproduced": att.reproduced,
                "steps_count": len(att.steps_executed),
                "console_errors_count": len(att.console_errors),
                "network_errors_count": len(att.network_errors),
                "final_url": att.final_url,
            }
            for att in attempts
        ]

    if state.get("generated_spec_path"):
        artifacts["generated_spec_path"] = state["generated_spec_path"]
    if state.get("test_exit_code") is not None:
        artifacts["test_exit_code"] = state["test_exit_code"]
    if state.get("trace_path"):
        artifacts["trace_path"] = state["trace_path"]
    if state.get("video_path"):
        artifacts["video_path"] = state["video_path"]
    if state.get("screenshot_path"):
        artifacts["screenshot_path"] = state["screenshot_path"]
    if verdict is not None:
        artifacts["qa_verdict"] = verdict.model_dump()

    return artifacts


def build_factory_graph(
    deps: FactoryDependencies,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> Any:
    """Build and compile the AutoTriage & Repro Factory LangGraph StateGraph."""

    async def triage_node(state: FactoryState) -> dict[str, Any]:
        return await run_triage_agent(
            state,
            llm_client=deps.llm_client,
            triage_client=deps.triage_client,
        )

    async def repro_node(state: FactoryState) -> dict[str, Any]:
        return await run_repro_agent(
            state,
            llm_client=deps.llm_client,
            browser_client=deps.browser_client,
            max_nav_steps=deps.max_nav_steps,
        )

    async def test_writer_node(state: FactoryState) -> dict[str, Any]:
        return await run_test_writer_agent(
            state,
            llm_client=deps.llm_client,
            triage_client=deps.triage_client,
            sandbox_timeout_seconds=deps.sandbox_timeout_seconds,
        )

    async def qa_judge_node(state: FactoryState) -> dict[str, Any]:
        return await run_qa_judge_agent(
            state,
            llm_client=deps.llm_client,
        )

    async def publish_report_node(state: FactoryState) -> dict[str, Any]:
        final_status = determine_final_status(state)
        summary = _build_report_summary(state, final_status)
        artifacts = _build_report_artifacts(state)
        published = await deps.triage_client.publish_triage_report(
            report_id=state["report_id"],
            status=final_status,
            summary=summary,
            artifacts=artifacts,
        )
        return {
            "final_status": final_status,
            "published_report_json": published.get("json_path"),
            "published_report_md": published.get("markdown_path"),
        }

    builder: StateGraph[FactoryState] = StateGraph(FactoryState)
    builder.add_node("triage", triage_node)
    builder.add_node("repro", repro_node)
    builder.add_node("test_writer", test_writer_node)
    builder.add_node("qa_judge", qa_judge_node)
    builder.add_node("publish_report", publish_report_node)

    builder.add_edge(START, "triage")
    builder.add_conditional_edges(
        "triage",
        route_after_triage,
        {
            "publish_report": "publish_report",
            "repro": "repro",
        },
    )
    builder.add_edge("repro", "test_writer")
    builder.add_edge("test_writer", "qa_judge")
    builder.add_conditional_edges(
        "qa_judge",
        route_after_qa_judge,
        {
            "publish_report": "publish_report",
            "repro": "repro",
        },
    )
    builder.add_edge("publish_report", END)

    return builder.compile(checkpointer=checkpointer)


def create_default_dependencies(
    *,
    max_nav_steps: int | None = None,
    sandbox_timeout_seconds: int | None = None,
) -> FactoryDependencies:
    """Create production free-tier dependencies (Groq/Gemini + FastMCP + @playwright/mcp)."""
    return FactoryDependencies(
        llm_client=create_llm_client(),
        triage_client=FastMCPTriageClient(),
        browser_client=PlaywrightMCPClient(),
        max_nav_steps=max_nav_steps,
        sandbox_timeout_seconds=sandbox_timeout_seconds,
    )


async def run_factory(
    *,
    report_id: str,
    raw_report: str,
    target_url: str | None = None,
    max_attempts: int | None = None,
    checkpoint_db: str | Path | None = None,
    deps: FactoryDependencies | None = None,
    max_nav_steps: int | None = None,
    sandbox_timeout_seconds: int | None = None,
) -> FactoryState:
    """Run the full multi-agent workflow with AsyncSqliteSaver persistence."""
    resolved_deps = deps or create_default_dependencies(
        max_nav_steps=max_nav_steps,
        sandbox_timeout_seconds=sandbox_timeout_seconds,
    )
    initial_state = create_initial_state(
        report_id=report_id,
        raw_report=raw_report,
        target_url=target_url,
        max_attempts=max_attempts,
    )
    recursion_limit = max(25, initial_state["max_attempts"] * 4 + 10)
    config: dict[str, Any] = {
        "configurable": {"thread_id": initial_state["report_id"]},
        "recursion_limit": recursion_limit,
    }

    async with open_checkpoint_saver(checkpoint_db) as checkpointer:
        graph = build_factory_graph(resolved_deps, checkpointer=checkpointer)
        result = await graph.ainvoke(initial_state, config=config)
        return result
