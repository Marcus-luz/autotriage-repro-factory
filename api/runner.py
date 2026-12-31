"""Background job execution coordinator, Semaphore(1) serialization, and LangGraph runner."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

from api.artifacts import collect_state_artifacts
from api.schemas import ReportStage, ReportStatus, normalize_terminal_status
from api.store import ReportStore, sanitize_error_message
from orchestrator.graph import (
    FactoryDependencies,
    build_factory_graph,
    create_default_dependencies,
    determine_final_status,
    open_checkpoint_saver,
    route_after_qa_judge,
)
from orchestrator.state import (
    FactoryState,
    QAVerdict,
    ReproAttempt,
    TriageResult,
    create_initial_state,
)


@dataclass(frozen=True)
class QueuedJob:
    """Immutable descriptor of a queued triage & reproduction job."""

    report_id: str
    raw_report: str
    target_url: str
    max_attempts: int


class ProgressReporter:
    """Per-job callback helper that persists live stage transitions via isolated DB connections."""

    def __init__(
        self,
        *,
        store: ReportStore,
        report_id: str,
        reports_dir: Path | None = None,
        scratch_dir: Path | None = None,
    ) -> None:
        self._store = store
        self._report_id = report_id
        self._reports_dir = reports_dir
        self._scratch_dir = scratch_dir

    @property
    def report_id(self) -> str:
        return self._report_id

    async def report_stage(
        self,
        *,
        status: ReportStatus,
        stage: ReportStage,
        message: str,
        state: Mapping[str, Any] | None = None,
        attempt_count: int | None = None,
    ) -> None:
        """Persist current execution stage and optional partial FactoryState snapshot."""
        triage: TriageResult | None = None
        attempts: list[ReproAttempt] | None = None
        qa_verdict: QAVerdict | None = None
        in_tokens: int | None = None
        out_tokens: int | None = None
        total_tokens: int | None = None
        llm_calls_count: int | None = None
        test_exit_code: int | None = None
        artifacts = None
        artifact_map = None

        if state is not None:
            raw_triage = state.get("triage")
            if isinstance(raw_triage, TriageResult):
                triage = raw_triage
            raw_attempts = state.get("attempts")
            if isinstance(raw_attempts, list):
                attempts = [att for att in raw_attempts if isinstance(att, ReproAttempt)]
            raw_verdict = state.get("qa_verdict")
            if isinstance(raw_verdict, QAVerdict):
                qa_verdict = raw_verdict
            if "attempt_count" in state and attempt_count is None:
                attempt_count = int(state.get("attempt_count") or 0)
            if "input_tokens" in state:
                in_tokens = int(state.get("input_tokens") or 0)
            if "output_tokens" in state:
                out_tokens = int(state.get("output_tokens") or 0)
            if "total_tokens" in state:
                total_tokens = int(state.get("total_tokens") or 0)
            raw_calls = state.get("llm_calls")
            if isinstance(raw_calls, list):
                llm_calls_count = len(raw_calls)
            if state.get("test_exit_code") is not None:
                test_exit_code = int(state["test_exit_code"])

            collected, collected_map = collect_state_artifacts(
                self._report_id,
                state,
                reports_dir=self._reports_dir,
                scratch_dir=self._scratch_dir,
            )
            if collected:
                artifacts = collected
                artifact_map = collected_map

        await self._store.update_progress(
            self._report_id,
            status=status,
            stage=stage,
            message=message,
            attempt_count=attempt_count,
            triage=triage,
            attempts=attempts,
            qa_verdict=qa_verdict,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            total_tokens=total_tokens,
            llm_calls_count=llm_calls_count,
            test_exit_code=test_exit_code,
            artifacts=artifacts,
            artifact_map=artifact_map,
        )


class FactoryRunner(Protocol):
    """Injectable async runner contract for executing a QueuedJob."""

    async def __call__(
        self,
        job: QueuedJob,
        reporter: ProgressReporter,
    ) -> FactoryState: ...


def _merge_node_update(accumulated: dict[str, Any], patch: Mapping[str, Any]) -> None:
    """Apply a LangGraph node update dictionary onto a local state mirror."""
    for key, value in patch.items():
        if key in {"attempts", "llm_calls"} and isinstance(value, list):
            existing = list(accumulated.get(key) or [])
            existing.extend(value)
            accumulated[key] = existing
        elif key in {"input_tokens", "output_tokens", "total_tokens"} and isinstance(value, int):
            accumulated[key] = int(accumulated.get(key) or 0) + value
        else:
            accumulated[key] = value


class LangGraphFactoryRunner:
    """Production runner executing the LangGraph workflow with live stage streaming."""

    def __init__(
        self,
        *,
        deps_factory: Callable[[], FactoryDependencies] | None = None,
        checkpoint_db: str | Path | None = None,
    ) -> None:
        self._deps_factory = deps_factory or create_default_dependencies
        self._checkpoint_db = checkpoint_db

    async def __call__(
        self,
        job: QueuedJob,
        reporter: ProgressReporter,
    ) -> FactoryState:
        deps = self._deps_factory()
        # Strict ID alignment across api_reports, LangGraph thread_id, and data/reports/ files.
        initial_state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        recursion_limit = max(25, initial_state["max_attempts"] * 4 + 10)
        config: dict[str, Any] = {
            "configurable": {"thread_id": job.report_id},
            "recursion_limit": recursion_limit,
        }
        working_state: dict[str, Any] = dict(initial_state)

        await reporter.report_stage(
            status="TRIAGING",
            stage="triage",
            message="Triage Agent consultando backlog via FastMCP e classificando relato.",
            state=working_state,
        )

        async with open_checkpoint_saver(self._checkpoint_db) as checkpointer:
            graph = build_factory_graph(deps, checkpointer=checkpointer)
            async for event in graph.astream(initial_state, config=config, stream_mode="updates"):
                if not isinstance(event, Mapping):
                    continue
                for node_name, node_patch in event.items():
                    if isinstance(node_patch, Mapping):
                        _merge_node_update(working_state, node_patch)

                    if node_name == "triage":
                        triage = working_state.get("triage")
                        if isinstance(triage, TriageResult) and triage.is_duplicate:
                            continue
                        await reporter.report_stage(
                            status="REPRODUCING",
                            stage="repro",
                            message=(
                                "Repro Agent navegando via Accessibility Snapshots (tentativa 1)."
                            ),
                            state=working_state,
                        )
                    elif node_name == "repro":
                        attempt_num = int(working_state.get("attempt_count") or 1)
                        await reporter.report_stage(
                            status="WRITING_TEST",
                            stage="test_writer",
                            message=(
                                f"Test Writer Agent gerando e executando spec no sandbox "
                                f"(tentativa {attempt_num}/{job.max_attempts})."
                            ),
                            state=working_state,
                        )
                    elif node_name == "test_writer":
                        attempt_num = int(working_state.get("attempt_count") or 1)
                        await reporter.report_stage(
                            status="JUDGING",
                            stage="qa_judge",
                            message=(
                                f"Independent QA Judge auditando evidências isoladas "
                                f"(tentativa {attempt_num}/{job.max_attempts})."
                            ),
                            state=working_state,
                        )
                    elif node_name == "qa_judge":
                        next_hop = route_after_qa_judge(cast(FactoryState, working_state))
                        if next_hop == "repro":
                            next_attempt = int(working_state.get("attempt_count") or 0) + 1
                            await reporter.report_stage(
                                status="REPRODUCING",
                                stage="repro",
                                message=(
                                    f"QA Judge solicitou RETRY — iniciando tentativa "
                                    f"{next_attempt}/{job.max_attempts}."
                                ),
                                state=working_state,
                            )

            snapshot = await graph.aget_state(config)
            if snapshot and isinstance(snapshot.values, Mapping) and snapshot.values:
                return cast(FactoryState, dict(snapshot.values))

        return cast(FactoryState, working_state)


def _build_terminal_message(final_status: ReportStatus, state: Mapping[str, Any]) -> str:
    triage = state.get("triage")
    verdict = state.get("qa_verdict")
    attempt_count = int(state.get("attempt_count") or 0)
    max_attempts = int(state.get("max_attempts") or 4)

    if final_status == "DUPLICATE":
        dup_id = triage.duplicate_of_id if isinstance(triage, TriageResult) else None
        suffix = f" ({dup_id})" if dup_id else ""
        return f"Early Exit concluído: relato duplicado{suffix} sem abrir navegador."
    if final_status == "CONFIRMED":
        reason = verdict.reason if isinstance(verdict, QAVerdict) else "Bug reproduzido no sandbox."
        return f"Bug confirmado após {attempt_count}/{max_attempts} tentativa(s): {reason}"
    reason = (
        verdict.reason
        if isinstance(verdict, QAVerdict)
        else "Sem reprodução conclusiva dentro do Hard Limit."
    )
    return f"Escalado para triagem humana ({attempt_count}/{max_attempts} tentativas): {reason}"


class JobCoordinator:
    """Lifecycle-aware background worker coordinator enforcing Semaphore(1) serialization."""

    def __init__(
        self,
        *,
        store: ReportStore,
        runner: FactoryRunner,
        reports_dir: Path | None = None,
        scratch_dir: Path | None = None,
    ) -> None:
        self._store = store
        self._runner = runner
        self._reports_dir = reports_dir
        self._scratch_dir = scratch_dir
        # Instantiated strictly inside lifespan start() on the active running event loop.
        self._semaphore: asyncio.Semaphore | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._queued_ids: set[str] = set()
        self._active_ids: set[str] = set()
        self._closing = False

    def start(self) -> None:
        """Initialize loop-bound primitives inside the running ASGI lifespan event loop."""
        asyncio.get_running_loop()
        self._semaphore = asyncio.Semaphore(1)
        self._closing = False

    @property
    def active_jobs(self) -> int:
        return len(self._active_ids)

    @property
    def queued_jobs(self) -> int:
        return len(self._queued_ids)

    def _require_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            raise RuntimeError(
                "JobCoordinator não inicializado: execute start() dentro do lifespan da FastAPI."
            )
        return self._semaphore

    def enqueue(self, job: QueuedJob) -> asyncio.Task[None]:
        """Schedule a persisted QUEUED report for serialized background execution."""
        if self._closing:
            raise RuntimeError("JobCoordinator está em processo de encerramento.")
        self._require_semaphore()
        self._queued_ids.add(job.report_id)
        task = asyncio.create_task(
            self._run_job(job),
            name=f"factory-job-{job.report_id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _run_job(self, job: QueuedJob) -> None:
        semaphore = self._require_semaphore()
        try:
            async with semaphore:
                self._queued_ids.discard(job.report_id)
                self._active_ids.add(job.report_id)
                try:
                    reporter = ProgressReporter(
                        store=self._store,
                        report_id=job.report_id,
                        reports_dir=self._reports_dir,
                        scratch_dir=self._scratch_dir,
                    )
                    final_state = await self._runner(job, reporter)
                    raw_final = str(
                        final_state.get("final_status") or determine_final_status(final_state)
                    )
                    final_status = normalize_terminal_status(raw_final)
                    artifacts, artifact_map = collect_state_artifacts(
                        job.report_id,
                        final_state,
                        reports_dir=self._reports_dir,
                        scratch_dir=self._scratch_dir,
                    )
                    await self._store.complete_report(
                        job.report_id,
                        final_status=final_status,
                        message=_build_terminal_message(final_status, final_state),
                        state=final_state,
                        artifacts=artifacts,
                        artifact_map=artifact_map,
                    )
                finally:
                    self._active_ids.discard(job.report_id)
        except asyncio.CancelledError:
            self._queued_ids.discard(job.report_id)
            await asyncio.shield(
                self._store.fail_report(
                    job.report_id,
                    "Execução interrompida com segurança durante shutdown da API.",
                )
            )
            raise
        except Exception as exc:
            self._queued_ids.discard(job.report_id)
            await self._store.fail_report(job.report_id, sanitize_error_message(exc))

    async def shutdown(self) -> None:
        """Cancel and drain any active or queued background tasks safely on lifespan exit."""
        self._closing = True
        pending = [task for task in list(self._tasks) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        self._queued_ids.clear()
        self._active_ids.clear()
        await self._store.reconcile_orphaned_jobs(
            reason="Execução interrompida durante shutdown da API."
        )
