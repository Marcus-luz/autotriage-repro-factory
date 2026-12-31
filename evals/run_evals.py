"""Benchmark & evaluation runner for AutoTriage & Repro Factory (Phase 6).

Supports two execution modes:
- ``--mode mock``: Runs the real LangGraph StateGraph, AsyncSqliteSaver (Strict Msgpack),
  real FastMCP backlog search/write/publish, and real QA Judge guardrails against
  deterministic in-memory LLM, browser, and sandbox doubles (zero API quota; CI-ready).
- ``--mode live``: Runs against a live target-app and configured free-tier LLM providers
  (Groq / Gemini Flash) with optional ``--delay-seconds`` pacing between scenarios.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field, field_validator, model_validator

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.schemas import normalize_terminal_status  # noqa: E402
from api.store import sanitize_error_message  # noqa: E402
from orchestrator.agents.repro import ReproStepDecision  # noqa: E402
from orchestrator.agents.test_writer import GeneratedTestSpec  # noqa: E402
from orchestrator.graph import (  # noqa: E402
    FactoryDependencies,
    create_default_dependencies,
    determine_final_status,
    run_factory,
)
from orchestrator.llm_factory import (  # noqa: E402
    StructuredInvocationResult,
    has_live_llm_credentials,
)
from orchestrator.mcp_client import (  # noqa: E402
    BrowserMCPClient,
    BrowserMCPSession,
    FastMCPTriageClient,
)
from orchestrator.state import (  # noqa: E402
    DEFAULT_TARGET_APP_URL,
    LLMCallMetadata,
    QAVerdict,
    TriageResult,
    resolve_max_repro_attempts,
)

DEFAULT_DATASET_PATH = REPO_ROOT / "evals" / "dataset.json"
DEFAULT_RESULTS_DIR = REPO_ROOT / "evals" / "results"
DEFAULT_LATEST_JSON = "latest.json"
DEFAULT_LATEST_MD = "latest.md"

EvalCategory = Literal[
    "real_bug",
    "duplicate",
    "healthy_false_report",
    "vague_ambiguous",
]
ExpectedStatus = Literal["CONFIRMED", "DUPLICATE", "NEEDS_HUMAN_TRIAGE"]
ActualStatus = Literal["CONFIRMED", "DUPLICATE", "NEEDS_HUMAN_TRIAGE", "FAILED"]
BacklogMode = Literal["default", "empty"]
EvalMode = Literal["mock", "live"]

ALL_CATEGORIES: tuple[EvalCategory, ...] = (
    "real_bug",
    "duplicate",
    "healthy_false_report",
    "vague_ambiguous",
)

CATEGORY_LABELS: dict[EvalCategory, str] = {
    "real_bug": "Bugs Reais Semeados",
    "duplicate": "Duplicatas (Early Exit)",
    "healthy_false_report": "Relatos Falsos / Fluxos Saudáveis",
    "vague_ambiguous": "Relatos Vagos / Ambíguos",
}

EMPTY_BACKLOG_PAYLOAD: dict[str, Any] = {
    "schema_version": "1.0",
    "issues": [],
}


class EvalScenario(BaseModel):
    """Single benchmark scenario defined in evals/dataset.json."""

    id: str = Field(min_length=1)
    category: EvalCategory
    title: str = Field(min_length=1)
    raw_report: str = Field(min_length=1)
    target_route: str = Field(min_length=1)
    expected_status: ExpectedStatus
    backlog_mode: BacklogMode = "default"
    expected_duplicate_of_id: str | None = None
    bug_tag: str | None = None
    notes: str = Field(min_length=1)

    @field_validator("id", "title", "raw_report", "notes")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Campo obrigatório não pode ser vazio.")
        return cleaned

    @field_validator("target_route")
    @classmethod
    def _validate_route(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            raise ValueError("target_route deve iniciar com '/'.")
        return cleaned


class EvalDataset(BaseModel):
    """Validated benchmark dataset collection."""

    schema_version: str = Field(min_length=1)
    description: str = Field(min_length=1)
    scenarios: list[EvalScenario] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> EvalDataset:
        seen: set[str] = set()
        for scenario in self.scenarios:
            if scenario.id in seen:
                raise ValueError(f"ID de cenário duplicado no dataset: {scenario.id!r}")
            seen.add(scenario.id)
        return self


class ScenarioRunResult(BaseModel):
    """Execution outcome and telemetry captured for a single benchmark scenario."""

    id: str
    category: EvalCategory
    title: str
    expected_status: ExpectedStatus
    actual_status: ActualStatus
    passed: bool
    attempt_count: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    browser_sessions_opened: int = Field(ge=0)
    early_exit: bool
    false_positive: bool
    expected_duplicate_of_id: str | None = None
    duplicate_of_id: str | None = None
    qa_decision: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    latency_seconds: float = Field(default=0.0, ge=0.0)
    error: str | None = None


class CategoryMetrics(BaseModel):
    """Aggregated performance summary for a single benchmark category."""

    total: int = Field(ge=0)
    passed: int = Field(ge=0)
    accuracy: float = Field(ge=0.0, le=1.0)
    avg_attempts: float = Field(ge=0.0)
    avg_total_tokens: float = Field(ge=0.0)
    avg_latency_seconds: float = Field(ge=0.0)


class BenchmarkMetrics(BaseModel):
    """Aggregated benchmark metrics exported to latest.json and latest.md."""

    total_scenarios: int = Field(ge=0)
    passed_scenarios: int = Field(ge=0)
    overall_accuracy: float = Field(ge=0.0, le=1.0)

    real_bug_total: int = Field(ge=0)
    real_bug_confirmed: int = Field(ge=0)
    real_bug_confirmation_rate: float = Field(ge=0.0, le=1.0)

    duplicate_total: int = Field(ge=0)
    duplicate_predicted: int = Field(ge=0)
    duplicate_true_positives: int = Field(ge=0)
    duplicate_precision: float = Field(ge=0.0, le=1.0)
    duplicate_early_exit_confirmed: int = Field(ge=0)
    duplicate_early_exit_rate: float = Field(ge=0.0, le=1.0)

    healthy_total: int = Field(ge=0)
    healthy_false_positives: int = Field(ge=0)
    healthy_false_positive_rate: float = Field(ge=0.0, le=1.0)

    vague_total: int = Field(ge=0)
    vague_safe_escalations: int = Field(ge=0)
    vague_safe_escalation_rate: float = Field(ge=0.0, le=1.0)

    failed_scenarios: int = Field(ge=0)
    avg_attempts: float = Field(ge=0.0)
    avg_input_tokens: float = Field(ge=0.0)
    avg_output_tokens: float = Field(ge=0.0)
    avg_total_tokens: float = Field(ge=0.0)
    total_input_tokens: int = Field(ge=0)
    total_output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    avg_latency_seconds: float = Field(ge=0.0)
    total_duration_seconds: float = Field(ge=0.0)

    by_category: dict[str, CategoryMetrics]


class BenchmarkReport(BaseModel):
    """Complete serialized output written to evals/results/latest.json."""

    schema_version: str = "1.0"
    generated_at: str
    mode: EvalMode
    dataset_path: str
    target_url: str
    max_attempts: int = Field(ge=1)
    delay_seconds: float = Field(ge=0.0)
    metrics: BenchmarkMetrics
    results: list[ScenarioRunResult]


def load_dataset(dataset_path: Path = DEFAULT_DATASET_PATH) -> EvalDataset:
    """Load and validate evals/dataset.json into an EvalDataset contract."""
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _safe_mean(values: Sequence[float | int], *, ndigits: int = 2) -> float:
    if not values:
        return 0.0
    return round(sum(values) / len(values), ndigits)


def compute_benchmark_metrics(results: Sequence[ScenarioRunResult]) -> BenchmarkMetrics:
    """Compute aggregated classification, governance, token, and latency metrics."""
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    failed = sum(1 for r in results if r.actual_status == "FAILED")

    real_bugs = [r for r in results if r.category == "real_bug"]
    real_bug_confirmed = sum(1 for r in real_bugs if r.actual_status == "CONFIRMED")

    duplicates = [r for r in results if r.category == "duplicate"]
    duplicate_predicted_rows = [r for r in results if r.actual_status == "DUPLICATE"]
    duplicate_true_positives = sum(1 for r in duplicate_predicted_rows if r.category == "duplicate")
    duplicate_early_exit_confirmed = sum(
        1
        for r in duplicates
        if r.actual_status == "DUPLICATE"
        and r.attempt_count == 0
        and r.browser_sessions_opened == 0
        and r.early_exit
    )

    healthy_rows = [r for r in results if r.category == "healthy_false_report"]
    healthy_false_positives = sum(1 for r in healthy_rows if r.actual_status == "CONFIRMED")

    vague_rows = [r for r in results if r.category == "vague_ambiguous"]
    vague_safe_escalations = sum(
        1
        for r in vague_rows
        if r.actual_status == "NEEDS_HUMAN_TRIAGE" and r.attempt_count <= r.max_attempts
    )

    total_input_tokens = sum(r.input_tokens for r in results)
    total_output_tokens = sum(r.output_tokens for r in results)
    total_tokens = sum(r.total_tokens for r in results)
    total_duration = round(sum(r.latency_seconds for r in results), 4)

    by_category: dict[str, CategoryMetrics] = {}
    for category in ALL_CATEGORIES:
        cat_rows = [r for r in results if r.category == category]
        if not cat_rows:
            continue
        cat_passed = sum(1 for r in cat_rows if r.passed)
        by_category[category] = CategoryMetrics(
            total=len(cat_rows),
            passed=cat_passed,
            accuracy=_safe_rate(cat_passed, len(cat_rows)),
            avg_attempts=_safe_mean([r.attempt_count for r in cat_rows], ndigits=2),
            avg_total_tokens=_safe_mean([r.total_tokens for r in cat_rows], ndigits=1),
            avg_latency_seconds=_safe_mean([r.latency_seconds for r in cat_rows], ndigits=4),
        )

    return BenchmarkMetrics(
        total_scenarios=total,
        passed_scenarios=passed,
        overall_accuracy=_safe_rate(passed, total),
        real_bug_total=len(real_bugs),
        real_bug_confirmed=real_bug_confirmed,
        real_bug_confirmation_rate=_safe_rate(real_bug_confirmed, len(real_bugs)),
        duplicate_total=len(duplicates),
        duplicate_predicted=len(duplicate_predicted_rows),
        duplicate_true_positives=duplicate_true_positives,
        duplicate_precision=_safe_rate(duplicate_true_positives, len(duplicate_predicted_rows)),
        duplicate_early_exit_confirmed=duplicate_early_exit_confirmed,
        duplicate_early_exit_rate=_safe_rate(duplicate_early_exit_confirmed, len(duplicates)),
        healthy_total=len(healthy_rows),
        healthy_false_positives=healthy_false_positives,
        healthy_false_positive_rate=_safe_rate(healthy_false_positives, len(healthy_rows)),
        vague_total=len(vague_rows),
        vague_safe_escalations=vague_safe_escalations,
        vague_safe_escalation_rate=_safe_rate(vague_safe_escalations, len(vague_rows)),
        failed_scenarios=failed,
        avg_attempts=_safe_mean([r.attempt_count for r in results], ndigits=2),
        avg_input_tokens=_safe_mean([r.input_tokens for r in results], ndigits=1),
        avg_output_tokens=_safe_mean([r.output_tokens for r in results], ndigits=1),
        avg_total_tokens=_safe_mean([r.total_tokens for r in results], ndigits=1),
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        total_tokens=total_tokens,
        avg_latency_seconds=_safe_mean([r.latency_seconds for r in results], ndigits=4),
        total_duration_seconds=total_duration,
        by_category=by_category,
    )


def _format_pct(rate: float) -> str:
    return f"{rate * 100:.1f}%"


def render_markdown_report(report: BenchmarkReport) -> str:
    """Render a clean, executive Markdown benchmark summary for evals/results/latest.md."""
    m = report.metrics
    mode_notice = (
        "> **Modo de execução: `mock` (determinístico — CI / desenvolvimento).** "
        "Executa o grafo real do LangGraph, o checkpointer Strict Msgpack, a busca real no "
        "backlog via `FastMCP` e os guardrails determinísticos do `Independent QA Judge`, "
        "substituindo chamadas externas de LLM e Chromium por dublês determinísticos (zero "
        "consumo de cota). Para reproduzir contra provedores gratuitos reais (Groq / Gemini), "
        "execute `uv run python -m evals.run_evals --mode live --delay-seconds 12`."
        if report.mode == "mock"
        else (
            "> **Modo de execução: `live` (provedores gratuitos reais + `target-app`).** "
            "Todos os cenários foram executados de ponta a ponta contra a `target-app` com "
            "Playwright MCP e APIs gratuitas configuradas no `.env`."
        )
    )

    lines = [
        "# Benchmark & Avaliação — AutoTriage & Repro Factory",
        "",
        mode_notice,
        "",
        f"- **Modo:** `{report.mode}`",
        f"- **Gerado em (UTC):** `{report.generated_at}`",
        f"- **Dataset:** `{report.dataset_path}` (`{m.total_scenarios}` cenários)",
        f"- **Target URL:** `{report.target_url}`",
        f"- **Hard Limit (`max_attempts`):** `{report.max_attempts}`",
        f"- **Pausa entre cenários (`--delay-seconds`):** `{report.delay_seconds}s`",
        "",
        "## Métricas Agregadas",
        "",
        "| Indicador | Resultado | Detalhe |",
        "| :--- | :---: | :--- |",
        (
            f"| **Acerto Global de Classificação** | **{_format_pct(m.overall_accuracy)}** "
            f"| `{m.passed_scenarios}/{m.total_scenarios}` (`expected_status == actual_status`) |"
        ),
        (
            f"| **Confirmação de Bugs Reais** | **{_format_pct(m.real_bug_confirmation_rate)}** "
            f"| `{m.real_bug_confirmed}/{m.real_bug_total}` confirmados com spec falhando |"
        ),
        (
            f"| **Precisão em Duplicatas** | **{_format_pct(m.duplicate_precision)}** "
            f"| `{m.duplicate_true_positives}/{m.duplicate_predicted}` predições "
            "`DUPLICATE` corretas |"
        ),
        (
            f"| **Early Exit em Duplicatas** | **{_format_pct(m.duplicate_early_exit_rate)}** "
            f"| `{m.duplicate_early_exit_confirmed}/{m.duplicate_total}` com "
            "`attempt_count == 0` e `0` sessões de browser |"
        ),
        (
            f"| **Falsos Positivos (Relatos Saudáveis)** | "
            f"**{_format_pct(m.healthy_false_positive_rate)}** "
            f"| `{m.healthy_false_positives}/{m.healthy_total}` (alvo: `0.0%`) |"
        ),
        (
            f"| **Escalonamento Seguro (Relatos Vagos)** | "
            f"**{_format_pct(m.vague_safe_escalation_rate)}** "
            f"| `{m.vague_safe_escalations}/{m.vague_total}` em `NEEDS_HUMAN_TRIAGE` "
            "dentro do Hard Limit |"
        ),
        (
            f"| **Média de Tentativas / Cenário** | `{m.avg_attempts:.2f}` "
            f"| Hard Limit configurado: `{report.max_attempts}` |"
        ),
        (
            "| **Média de Tokens (In / Out / Total)** | "
            f"`{m.avg_input_tokens:.1f}` / `{m.avg_output_tokens:.1f}` / "
            f"`{m.avg_total_tokens:.1f}` "
            f"| Acumulado: `{m.total_tokens}` tokens "
            f"(`{m.total_input_tokens}` in + `{m.total_output_tokens}` out) |"
        ),
        (
            f"| **Latência Média / Cenário** | `{m.avg_latency_seconds:.4f}s` "
            f"| Duração total dos cenários: `{m.total_duration_seconds:.4f}s` |"
        ),
        "",
        "## Desempenho por Categoria",
        "",
        (
            "| Categoria | Cenários | Acertos | Taxa | Tentativas (média) "
            "| Tokens (média) | Latência (média) |"
        ),
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for category in ALL_CATEGORIES:
        cat = m.by_category.get(category)
        if cat is None:
            continue
        label = CATEGORY_LABELS[category]
        lines.append(
            f"| `{category}` — {label} | {cat.total} | {cat.passed} | "
            f"**{_format_pct(cat.accuracy)}** | {cat.avg_attempts:.2f} | "
            f"{cat.avg_total_tokens:.1f} | {cat.avg_latency_seconds:.4f}s |"
        )

    lines.extend(
        [
            "",
            "## Detalhamento por Cenário",
            "",
            (
                "| ID | Categoria | Esperado | Obtido | OK | Tent. "
                "| Browser | Early Exit | FP | Tokens | Latência |"
            ),
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )

    for row in report.results:
        ok_mark = "PASS" if row.passed else "FAIL"
        early_mark = "Sim" if row.early_exit else "—"
        fp_mark = "SIM" if row.false_positive else "Não"
        lines.append(
            f"| `{row.id}` | `{row.category}` | `{row.expected_status}` | "
            f"`{row.actual_status}` | **{ok_mark}** | {row.attempt_count}/{row.max_attempts} | "
            f"{row.browser_sessions_opened} | {early_mark} | {fp_mark} | "
            f"{row.total_tokens} | {row.latency_seconds:.4f}s |"
        )

    lines.append("")
    return "\n".join(lines)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(content)
            tmp_path = Path(handle.name)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def write_benchmark_outputs(
    report: BenchmarkReport,
    output_dir: Path = DEFAULT_RESULTS_DIR,
) -> tuple[Path, Path]:
    """Atomically write latest.json and latest.md into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / DEFAULT_LATEST_JSON
    md_path = output_dir / DEFAULT_LATEST_MD

    _atomic_write_text(
        json_path,
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
    )
    _atomic_write_text(md_path, render_markdown_report(report))
    return json_path, md_path


@contextmanager
def _temporary_env(overrides: Mapping[str, str | None]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, old_value in previous.items():
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value


class CountingBrowserMCPClient:
    """Wrapper around any BrowserMCPClient that counts browser session openings."""

    def __init__(self, inner: BrowserMCPClient) -> None:
        self._inner = inner
        self.sessions_opened = 0

    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        self.sessions_opened += 1
        async with self._inner.session() as active_session:
            yield active_session


# ---------------------------------------------------------------------------
# Deterministic Mock Mode Doubles (real LangGraph + real FastMCP backlog/files)
# ---------------------------------------------------------------------------


def _extract_backlog_json_from_messages(messages: Sequence[BaseMessage]) -> dict[str, Any]:
    for msg in messages:
        content = str(msg.content)
        marker = "```json\n"
        start = content.find(marker)
        if start == -1:
            continue
        end = content.find("\n```", start + len(marker))
        if end == -1:
            continue
        try:
            parsed = json.loads(content[start + len(marker) : end])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return {}


class _MockEvalBrowserSession:
    """Deterministic text Accessibility Snapshot session for --mode mock."""

    def __init__(self, scenario: EvalScenario) -> None:
        self._scenario = scenario
        self._snap_idx = 0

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
        if name == "browser_snapshot":
            self._snap_idx += 1
            if self._scenario.bug_tag == "bug1_desc10":
                return (
                    "- heading 'Seu Carrinho'\n"
                    "- textbox 'Cupom de desconto' [ref=e10]\n"
                    "- button 'Aplicar Cupom' [ref=e11]\n"
                    "- strong 'Total do pedido': '-R$ 5,00'"
                )
            if self._scenario.bug_tag == "bug2_search_500":
                return (
                    "- heading 'Catálogo de Produtos'\n"
                    "- textbox 'Buscar produtos' [ref=e12]\n"
                    "- button 'Buscar' [ref=e13]\n"
                    "- alert 'Erro interno do servidor (HTTP 500)'"
                )
            if self._scenario.bug_tag == "bug3_profile_noop":
                return (
                    "- heading 'Perfil do Usuário'\n"
                    "- textbox 'Rua' [ref=e20]\n"
                    "- button 'Confirmar Endereço' [ref=e21]"
                )
            return (
                f"- heading 'AutoTriage Store ({self._scenario.target_route})'\n"
                "- status 'Fluxo operacional sem erros visíveis'"
            )
        if name == "browser_console_messages":
            if self._scenario.bug_tag == "bug2_search_500":
                return "[error] Failed to load resource: HTTP 500"
            return ""
        if name == "browser_network_requests":
            if self._scenario.bug_tag == "bug2_search_500":
                return "GET /api/products?q=%25 => 500"
            return f"GET {self._scenario.target_route} => 200"
        return f"ok:{name}"


class _MockEvalBrowserClient:
    """In-memory BrowserMCPClient returning deterministic Accessibility Snapshots."""

    def __init__(self, scenario: EvalScenario) -> None:
        self._scenario = scenario
        self.sessions_opened = 0

    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        self.sessions_opened += 1
        yield _MockEvalBrowserSession(self._scenario)


class _MockEvalSandboxTriageClient(FastMCPTriageClient):
    """Real FastMCP for backlog/write/publish with deterministic sandbox execution."""

    def __init__(self, *, scenario: EvalScenario, artifacts_root: Path) -> None:
        super().__init__()
        self._scenario = scenario
        self._artifacts_root = artifacts_root
        self._run_count = 0

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]:
        self._run_count += 1
        run_dir = self._artifacts_root / f"{self._scenario.id.lower()}_run_{self._run_count}"
        run_dir.mkdir(parents=True, exist_ok=True)

        # Simulate retry on EVAL-BUG-04 attempt 1 (selector mismatch -> fixed on attempt 2)
        is_confirmed_failure = self._scenario.category == "real_bug"
        is_retry_demo = self._scenario.id == "EVAL-BUG-04" and self._run_count == 1

        if is_confirmed_failure and not is_retry_demo:
            exit_code = 1
            stdout = (
                f"FAILED {test_filename}::test_repro - AssertionError: "
                f"Bug '{self._scenario.bug_tag}' reproduzido em {self._scenario.target_route}"
            )
            stderr = ""
            trace_file = run_dir / "trace.zip"
            video_file = run_dir / "video.webm"
            shot_file = run_dir / "failure.png"
            trace_file.write_bytes(b"mock-trace-zip")
            video_file.write_bytes(b"mock-video-webm")
            shot_file.write_bytes(b"mock-failure-png")
            trace_path: str | None = str(trace_file)
            video_path: str | None = str(video_file)
            screenshot_path: str | None = str(shot_file)
        elif is_retry_demo:
            exit_code = 1
            stdout = f"FAILED {test_filename}::test_repro - TimeoutError: locator('#wrong-id')"
            stderr = "Selector not found on attempt 1"
            trace_path = None
            video_path = None
            screenshot_path = None
        else:
            exit_code = 0
            stdout = f"1 passed in 0.18s ({test_filename})"
            stderr = ""
            trace_path = None
            video_path = None
            screenshot_path = None

        return {
            "run_id": f"mock_{self._scenario.id.lower()}_{self._run_count}",
            "test_filename": test_filename,
            "target_url": target_url or DEFAULT_TARGET_APP_URL,
            "exit_code": exit_code,
            "timed_out": False,
            "duration_seconds": 0.18,
            "stdout": stdout,
            "stderr": stderr,
            "artifacts_dir": str(run_dir),
            "trace_path": trace_path,
            "video_path": video_path,
            "screenshot_path": screenshot_path,
        }


class _MockEvalLLMClient:
    """Deterministic StructuredLLMClient exercising every real LangGraph branch."""

    _TOKEN_BUDGETS: dict[str, tuple[int, int]] = {
        "triage": (310, 75),
        "repro": (460, 95),
        "test_writer": (520, 190),
        "qa_judge": (440, 85),
    }

    def __init__(self, scenario: EvalScenario) -> None:
        self._scenario = scenario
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

        parsed: BaseModel
        if agent_name == "triage":
            parsed = self._handle_triage(messages)
        elif agent_name == "repro":
            parsed = self._handle_repro(count)
        elif agent_name == "test_writer":
            parsed = self._handle_test_writer()
        elif agent_name == "qa_judge":
            parsed = self._handle_qa_judge(count)
        else:
            raise AssertionError(f"Agente inesperado em --mode mock: {agent_name}")

        assert isinstance(parsed, schema)
        in_tok, out_tok = self._TOKEN_BUDGETS.get(agent_name, (250, 70))
        return StructuredInvocationResult(
            parsed=parsed,
            metadata=LLMCallMetadata(
                agent=agent_name,
                provider="mock-groq",
                model="mock-llama-3.3-70b",
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                fallback_used=False,
            ),
        )

    def _handle_triage(self, messages: Sequence[BaseMessage]) -> TriageResult:
        # Honor the REAL FastMCP search_existing_issues output embedded in the prompt!
        backlog_result = _extract_backlog_json_from_messages(messages)
        is_dup = bool(backlog_result.get("potential_duplicate"))
        top_match_id = backlog_result.get("top_match_id")
        if is_dup and isinstance(top_match_id, str) and top_match_id.strip():
            return TriageResult(
                is_duplicate=True,
                duplicate_of_id=top_match_id.strip(),
                severity="high",
                target_route=self._scenario.target_route,
                hypothesis=(
                    f"Relato corresponde à issue existente {top_match_id.strip()} no backlog."
                ),
            )

        severity: Literal["low", "medium", "high", "critical"] = (
            "high"
            if self._scenario.bug_tag in {"bug1_desc10", "bug2_search_500"}
            else "medium"
            if self._scenario.category == "real_bug"
            else "low"
        )
        return TriageResult(
            is_duplicate=False,
            duplicate_of_id=None,
            severity=severity,
            target_route=self._scenario.target_route,
            hypothesis=f"Validar comportamento relatado em {self._scenario.target_route}.",
        )

    def _handle_repro(self, count: int) -> ReproStepDecision:
        if self._scenario.category == "real_bug":
            return ReproStepDecision(
                action="finish",
                reasoning=f"Bug '{self._scenario.bug_tag}' reproduzido via snapshot A11y.",
                reproduced=True,
                observed_behavior=f"Falha confirmada em {self._scenario.target_route}.",
            )
        return ReproStepDecision(
            action="finish",
            reasoning=f"Tentativa {count}: comportamento saudável / sem erro reproduzível.",
            reproduced=False,
            observed_behavior=(
                f"Fluxo em {self._scenario.target_route} respondeu normalmente sem falhas."
            ),
        )

    def _handle_test_writer(self) -> GeneratedTestSpec:
        route = self._scenario.target_route
        code = (
            "import os\n"
            "from playwright.sync_api import Page\n\n"
            "def test_repro(page: Page) -> None:\n"
            "    base_url = os.environ['TARGET_APP_URL'].rstrip('/')\n"
            f"    page.goto(f'{{base_url}}{route}')\n"
            "    assert page.locator('[role=alert].alert-error').count() == 0\n"
        )
        return GeneratedTestSpec(
            test_code=code,
            expected_failure_assertion=f"Valida comportamento esperado em {route}.",
        )

    def _handle_qa_judge(self, count: int) -> QAVerdict:
        if self._scenario.category == "real_bug":
            if self._scenario.id == "EVAL-BUG-04" and count == 1:
                return QAVerdict(
                    decision="RETRY",
                    reason="Seletor frágil falhou antes de acionar a busca; tentar novamente.",
                    feedback_for_retry="Usar get_by_label('Buscar produtos') e clicar em 'Buscar'.",
                )
            return QAVerdict(
                decision="CONFIRMED",
                reason=(
                    f"Evidência objetiva confirma falha determinística em "
                    f"{self._scenario.target_route} (exit_code=1 + trace/screenshot)."
                ),
            )

        if self._scenario.category == "healthy_false_report":
            # On EVAL-FALSE-01 attempt 1, deliberately test the anti-hallucination guardrail:
            # returning CONFIRMED on exit_code=0 MUST be intercepted and converted to RETRY,
            # then attempt 2 emits ESCALATE!
            if self._scenario.id == "EVAL-FALSE-01" and count == 1:
                return QAVerdict(
                    decision="CONFIRMED",
                    reason="Tentativa simulada de alucinação a ser barrada pelo guardrail.",
                )
            return QAVerdict(
                decision="ESCALATE",
                reason=(
                    "Teste passou no sandbox (exit_code=0), comprovando que o fluxo "
                    "relatado está saudável e não há bug reproduzível."
                ),
            )

        # vague_ambiguous: EVAL-VAGUE-02 escalates cleanly; EVAL-VAGUE-01/03 exercise Hard Limit 4/4
        if self._scenario.id == "EVAL-VAGUE-02":
            return QAVerdict(
                decision="ESCALATE",
                reason="Relato descreve funcionalidade inexistente; requer triagem humana.",
            )
        return QAVerdict(
            decision="RETRY",
            reason=f"Tentativa {count}: relato vago sem falha observável no sandbox.",
            feedback_for_retry="Buscar passos mais específicos ou evidências de erro na página.",
        )


async def _run_single_scenario(
    scenario: EvalScenario,
    *,
    mode: EvalMode,
    target_url: str,
    max_attempts: int,
    work_root: Path,
    empty_backlog_path: Path,
) -> ScenarioRunResult:
    scenario_dir = work_root / scenario.id.lower()
    scratch_dir = scenario_dir / "scratch"
    reports_dir = scenario_dir / "reports"
    artifacts_root = scenario_dir / "sandbox_artifacts"
    checkpoint_db = scenario_dir / "checkpoints.db"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    env_overrides: dict[str, str | None] = {
        "E2E_SCRATCH_DIR": str(scratch_dir),
        "TRIAGE_REPORTS_DIR": str(reports_dir),
    }
    if scenario.backlog_mode == "empty":
        env_overrides["MOCK_BACKLOG_PATH"] = str(empty_backlog_path)

    started = time.perf_counter()
    browser_counter: CountingBrowserMCPClient | None = None

    with _temporary_env(env_overrides):
        try:
            if mode == "mock":
                raw_browser = _MockEvalBrowserClient(scenario)
                browser_counter = CountingBrowserMCPClient(raw_browser)
                deps = FactoryDependencies(
                    llm_client=_MockEvalLLMClient(scenario),
                    triage_client=_MockEvalSandboxTriageClient(
                        scenario=scenario,
                        artifacts_root=artifacts_root,
                    ),
                    browser_client=browser_counter,
                    max_nav_steps=3,
                    sandbox_timeout_seconds=15,
                )
            else:
                prod_deps = create_default_dependencies()
                browser_counter = CountingBrowserMCPClient(prod_deps.browser_client)
                deps = FactoryDependencies(
                    llm_client=prod_deps.llm_client,
                    triage_client=prod_deps.triage_client,
                    browser_client=browser_counter,
                    max_nav_steps=prod_deps.max_nav_steps,
                    sandbox_timeout_seconds=prod_deps.sandbox_timeout_seconds,
                )

            final_state = await run_factory(
                report_id=scenario.id,
                raw_report=scenario.raw_report,
                target_url=target_url,
                max_attempts=max_attempts,
                checkpoint_db=checkpoint_db,
                deps=deps,
            )
            elapsed = round(time.perf_counter() - started, 4)

            raw_status = str(final_state.get("final_status") or determine_final_status(final_state))
            normalized = normalize_terminal_status(raw_status)
            actual_status: ActualStatus = (
                normalized
                if normalized in {"CONFIRMED", "DUPLICATE", "NEEDS_HUMAN_TRIAGE", "FAILED"}
                else "NEEDS_HUMAN_TRIAGE"
            )
            attempt_count = int(final_state.get("attempt_count") or 0)
            sessions_opened = browser_counter.sessions_opened if browser_counter else 0
            triage = final_state.get("triage")
            verdict = final_state.get("qa_verdict")

            early_exit = (
                actual_status == "DUPLICATE" and attempt_count == 0 and sessions_opened == 0
            )
            false_positive = (
                scenario.category == "healthy_false_report" and actual_status == "CONFIRMED"
            )

            return ScenarioRunResult(
                id=scenario.id,
                category=scenario.category,
                title=scenario.title,
                expected_status=scenario.expected_status,
                actual_status=actual_status,
                passed=actual_status == scenario.expected_status,
                attempt_count=attempt_count,
                max_attempts=max_attempts,
                browser_sessions_opened=sessions_opened,
                early_exit=early_exit,
                false_positive=false_positive,
                expected_duplicate_of_id=scenario.expected_duplicate_of_id,
                duplicate_of_id=triage.duplicate_of_id if triage is not None else None,
                qa_decision=verdict.decision if verdict is not None else None,
                input_tokens=int(final_state.get("input_tokens") or 0),
                output_tokens=int(final_state.get("output_tokens") or 0),
                total_tokens=int(final_state.get("total_tokens") or 0),
                llm_calls=len(final_state.get("llm_calls") or []),
                latency_seconds=elapsed,
                error=None,
            )
        except Exception as exc:
            elapsed = round(time.perf_counter() - started, 4)
            sessions_opened = browser_counter.sessions_opened if browser_counter else 0
            return ScenarioRunResult(
                id=scenario.id,
                category=scenario.category,
                title=scenario.title,
                expected_status=scenario.expected_status,
                actual_status="FAILED",
                passed=False,
                attempt_count=0,
                max_attempts=max_attempts,
                browser_sessions_opened=sessions_opened,
                early_exit=False,
                false_positive=False,
                expected_duplicate_of_id=scenario.expected_duplicate_of_id,
                duplicate_of_id=None,
                qa_decision=None,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                llm_calls=0,
                latency_seconds=elapsed,
                error=sanitize_error_message(exc),
            )


async def run_benchmark(
    *,
    mode: EvalMode = "mock",
    dataset_path: Path = DEFAULT_DATASET_PATH,
    output_dir: Path = DEFAULT_RESULTS_DIR,
    target_url: str | None = None,
    max_attempts: int | None = None,
    delay_seconds: float = 0.0,
    scenario_ids: Sequence[str] | None = None,
    quiet: bool = False,
) -> BenchmarkReport:
    """Execute the full benchmark suite and export latest.json + latest.md."""
    if delay_seconds < 0:
        raise ValueError("delay_seconds deve ser >= 0.")

    dataset = load_dataset(dataset_path)
    selected_scenarios = list(dataset.scenarios)
    if scenario_ids:
        wanted = {item.strip() for item in scenario_ids if item.strip()}
        selected_scenarios = [sc for sc in selected_scenarios if sc.id in wanted]
        if not selected_scenarios:
            raise ValueError(f"Nenhum cenário encontrado para os IDs informados: {sorted(wanted)}")

    resolved_target_url = (
        target_url.strip()
        if isinstance(target_url, str) and target_url.strip()
        else os.environ.get("TARGET_APP_URL", DEFAULT_TARGET_APP_URL).strip()
        or DEFAULT_TARGET_APP_URL
    ).rstrip("/")
    resolved_max_attempts = resolve_max_repro_attempts(max_attempts)

    results: list[ScenarioRunResult] = []
    with tempfile.TemporaryDirectory(prefix="autotriage_evals_") as tmp_dir:
        work_root = Path(tmp_dir)
        empty_backlog_path = work_root / "empty_backlog.json"
        empty_backlog_path.write_text(
            json.dumps(EMPTY_BACKLOG_PAYLOAD, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        for idx, scenario in enumerate(selected_scenarios):
            if idx > 0 and delay_seconds > 0:
                if not quiet:
                    print(
                        f"[evals] Aguardando {delay_seconds:.1f}s antes de {scenario.id} "
                        "(respeitando limites TPM do free tier)..."
                    )
                await asyncio.sleep(delay_seconds)

            outcome = await _run_single_scenario(
                scenario,
                mode=mode,
                target_url=resolved_target_url,
                max_attempts=resolved_max_attempts,
                work_root=work_root,
                empty_backlog_path=empty_backlog_path,
            )
            results.append(outcome)
            if not quiet:
                status_tag = "PASS" if outcome.passed else "FAIL"
                print(
                    f"[{idx + 1:02d}/{len(selected_scenarios):02d}] {outcome.id} "
                    f"({outcome.category}) -> {outcome.actual_status} "
                    f"[esperado={outcome.expected_status}] {status_tag} "
                    f"(tent={outcome.attempt_count}, tok={outcome.total_tokens}, "
                    f"{outcome.latency_seconds:.3f}s)"
                )

    metrics = compute_benchmark_metrics(results)
    try:
        display_dataset = dataset_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        display_dataset = str(dataset_path.resolve())

    report = BenchmarkReport(
        generated_at=datetime.now(UTC).isoformat(),
        mode=mode,
        dataset_path=display_dataset,
        target_url=resolved_target_url,
        max_attempts=resolved_max_attempts,
        delay_seconds=delay_seconds,
        metrics=metrics,
        results=results,
    )
    write_benchmark_outputs(report, output_dir=output_dir)
    return report


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for evals/run_evals.py."""
    parser = argparse.ArgumentParser(
        prog="python -m evals.run_evals",
        description="Executa a suíte de benchmark do AutoTriage & Repro Factory (Fase 6).",
    )
    parser.add_argument(
        "--mode",
        choices=("mock", "live"),
        default="mock",
        help=(
            "Modo de execução: 'mock' (determinístico, sem gastar cota LLM, ideal para CI) "
            "ou 'live' (contra target-app e APIs gratuitas Groq/Gemini)."
        ),
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Caminho do dataset JSON de avaliação (padrão: evals/dataset.json).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_RESULTS_DIR,
        help="Diretório para exportar latest.json e latest.md (padrão: evals/results).",
    )
    parser.add_argument(
        "--target-url",
        type=str,
        default=None,
        help="URL base da target-app (padrão: TARGET_APP_URL ou http://127.0.0.1:3000).",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Hard Limit de tentativas por cenário (padrão: MAX_REPRO_ATTEMPTS ou 4).",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=0.0,
        help=(
            "Pausa opcional em segundos entre cenários (recomendado 10-15s em --mode live "
            "para respeitar limites TPM do free tier)."
        ),
    )
    parser.add_argument(
        "--scenarios",
        type=str,
        default=None,
        help=(
            "Filtro opcional de IDs de cenários separados por vírgula "
            "(ex.: EVAL-BUG-01,EVAL-DUP-01)."
        ),
    )
    parser.add_argument(
        "--no-dotenv",
        action="store_true",
        help="Não carregar variáveis do arquivo .env automaticamente.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suprime logs linha a linha e imprime apenas o resumo final.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.no_dotenv:
        load_dotenv(override=False)

    if args.mode == "live" and not has_live_llm_credentials(load_env=False):
        print(
            "Erro: --mode live exige GROQ_API_KEY e/ou GEMINI_API_KEY configuradas "
            "no ambiente ou no arquivo .env. Para execução determinística sem API, "
            "utilize --mode mock.",
            file=sys.stderr,
        )
        return 2

    scenario_ids = (
        [item.strip() for item in args.scenarios.split(",") if item.strip()]
        if args.scenarios
        else None
    )

    try:
        report = asyncio.run(
            run_benchmark(
                mode=args.mode,
                dataset_path=args.dataset,
                output_dir=args.output_dir,
                target_url=args.target_url,
                max_attempts=args.max_attempts,
                delay_seconds=args.delay_seconds,
                scenario_ids=scenario_ids,
                quiet=args.quiet,
            )
        )
    except Exception as exc:
        print(f"Erro ao executar benchmark: {exc}", file=sys.stderr)
        return 1

    m = report.metrics
    print(
        f"\n=== Benchmark concluído ({report.mode}) ===\n"
        f"Acerto global:       {m.passed_scenarios}/{m.total_scenarios} "
        f"({_format_pct(m.overall_accuracy)})\n"
        f"Bugs reais:          {m.real_bug_confirmed}/{m.real_bug_total} "
        f"({_format_pct(m.real_bug_confirmation_rate)})\n"
        f"Duplicatas EarlyExit:{m.duplicate_early_exit_confirmed}/{m.duplicate_total} "
        f"({_format_pct(m.duplicate_early_exit_rate)}, "
        f"precisão={_format_pct(m.duplicate_precision)})\n"
        f"Falsos positivos:    {m.healthy_false_positives}/{m.healthy_total} "
        f"({_format_pct(m.healthy_false_positive_rate)})\n"
        f"Média tentativas:    {m.avg_attempts:.2f}\n"
        f"Média tokens:        {m.avg_total_tokens:.1f} "
        f"(in={m.avg_input_tokens:.1f}, out={m.avg_output_tokens:.1f})\n"
        f"Latência média:      {m.avg_latency_seconds:.4f}s\n"
        f"Relatórios salvos:   {args.output_dir / DEFAULT_LATEST_JSON} | "
        f"{args.output_dir / DEFAULT_LATEST_MD}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
