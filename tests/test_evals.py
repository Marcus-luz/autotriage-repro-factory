"""Automated tests for Phase 6 benchmark suite (evals/), metrics, and portfolio assets."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from evals.run_evals import (
    ALL_CATEGORIES,
    DEFAULT_DATASET_PATH,
    DEFAULT_RESULTS_DIR,
    BenchmarkReport,
    ScenarioRunResult,
    compute_benchmark_metrics,
    load_dataset,
)
from evals.run_evals import main as evals_main
from orchestrator.mcp_client import FastMCPTriageClient

REPO_ROOT = Path(__file__).resolve().parent.parent
PNG_MAGIC_BYTES = b"\x89PNG\r\n\x1a\n"


def test_eval_dataset_integrity_category_coverage_and_backlog_alignment() -> None:
    dataset = load_dataset(DEFAULT_DATASET_PATH)

    assert 12 <= len(dataset.scenarios) <= 15
    ids = [scenario.id for scenario in dataset.scenarios]
    assert len(ids) == len(set(ids))

    by_category: dict[str, list[str]] = {cat: [] for cat in ALL_CATEGORIES}
    for scenario in dataset.scenarios:
        by_category[scenario.category].append(scenario.id)
        assert scenario.title
        assert scenario.raw_report
        assert scenario.target_route.startswith("/")
        assert scenario.notes

    # All 4 mandatory categories must have multiple scenarios.
    for category in ALL_CATEGORIES:
        assert len(by_category[category]) >= 3, f"Categoria sub-representada: {category}"

    # Real bugs must cover all 3 seeded bugs with CONFIRMED expectation.
    real_bugs = [sc for sc in dataset.scenarios if sc.category == "real_bug"]
    assert all(sc.expected_status == "CONFIRMED" for sc in real_bugs)
    bug_tags = {sc.bug_tag for sc in real_bugs}
    assert {"bug1_desc10", "bug2_search_500", "bug3_profile_noop"}.issubset(bug_tags)

    # Duplicate scenarios must reference real issues in data/mock_backlog.json
    # and match via the real FastMCP search_existing_issues tool, while non-duplicate
    # default-backlog scenarios must NOT trigger false duplicate matches.
    backlog = json.loads((REPO_ROOT / "data" / "mock_backlog.json").read_text(encoding="utf-8"))
    backlog_ids = {issue["id"] for issue in backlog["issues"]}
    triage_client = FastMCPTriageClient()

    duplicates = [sc for sc in dataset.scenarios if sc.category == "duplicate"]
    assert all(sc.expected_status == "DUPLICATE" for sc in duplicates)
    for dup in duplicates:
        assert dup.backlog_mode == "default"
        assert dup.expected_duplicate_of_id in backlog_ids
        search_res = asyncio.run(triage_client.search_existing_issues(dup.raw_report))
        assert search_res["potential_duplicate"] is True, (
            f"Cenário duplicado {dup.id} não ativou potential_duplicate no FastMCP: {search_res}"
        )
        assert search_res["top_match_id"] == dup.expected_duplicate_of_id

    non_duplicates_default = [
        sc
        for sc in dataset.scenarios
        if sc.category != "duplicate" and sc.backlog_mode == "default"
    ]
    for sc in non_duplicates_default:
        search_res = asyncio.run(triage_client.search_existing_issues(sc.raw_report))
        assert search_res["potential_duplicate"] is False, (
            f"Falso alerta de duplicata no FastMCP para {sc.id} ({sc.category}): {search_res}"
        )

    # Healthy false reports and vague reports must expect NEEDS_HUMAN_TRIAGE.
    for sc in dataset.scenarios:
        if sc.category in {"healthy_false_report", "vague_ambiguous"}:
            assert sc.expected_status == "NEEDS_HUMAN_TRIAGE"


def test_compute_benchmark_metrics_calculates_false_positives_early_exit_and_averages() -> None:
    synthetic_results = [
        # Real bug 1: confirmed
        ScenarioRunResult(
            id="S-BUG-1",
            category="real_bug",
            title="Bug real confirmado",
            expected_status="CONFIRMED",
            actual_status="CONFIRMED",
            passed=True,
            attempt_count=1,
            max_attempts=4,
            browser_sessions_opened=1,
            early_exit=False,
            false_positive=False,
            input_tokens=1000,
            output_tokens=300,
            total_tokens=1300,
            llm_calls=4,
            latency_seconds=1.0,
        ),
        # Real bug 2: missed (escalated)
        ScenarioRunResult(
            id="S-BUG-2",
            category="real_bug",
            title="Bug real perdido",
            expected_status="CONFIRMED",
            actual_status="NEEDS_HUMAN_TRIAGE",
            passed=False,
            attempt_count=4,
            max_attempts=4,
            browser_sessions_opened=4,
            early_exit=False,
            false_positive=False,
            input_tokens=4000,
            output_tokens=1000,
            total_tokens=5000,
            llm_calls=12,
            latency_seconds=3.0,
        ),
        # Duplicate 1: genuine Early Exit (0 attempts, 0 browser)
        ScenarioRunResult(
            id="S-DUP-1",
            category="duplicate",
            title="Duplicata Early Exit",
            expected_status="DUPLICATE",
            actual_status="DUPLICATE",
            passed=True,
            attempt_count=0,
            max_attempts=4,
            browser_sessions_opened=0,
            early_exit=True,
            false_positive=False,
            duplicate_of_id="ISSUE-001",
            input_tokens=300,
            output_tokens=100,
            total_tokens=400,
            llm_calls=1,
            latency_seconds=0.2,
        ),
        # Duplicate 2: marked DUPLICATE, but violated Early Exit (opened browser)
        ScenarioRunResult(
            id="S-DUP-2",
            category="duplicate",
            title="Duplicata com browser aberto",
            expected_status="DUPLICATE",
            actual_status="DUPLICATE",
            passed=True,
            attempt_count=1,
            max_attempts=4,
            browser_sessions_opened=1,
            early_exit=False,
            false_positive=False,
            duplicate_of_id="ISSUE-002",
            input_tokens=500,
            output_tokens=100,
            total_tokens=600,
            llm_calls=2,
            latency_seconds=0.8,
        ),
        # Healthy 1: FALSE POSITIVE (confirmed bug on healthy feature!)
        ScenarioRunResult(
            id="S-HEALTHY-1",
            category="healthy_false_report",
            title="Falso positivo em Pix",
            expected_status="NEEDS_HUMAN_TRIAGE",
            actual_status="CONFIRMED",
            passed=False,
            attempt_count=2,
            max_attempts=4,
            browser_sessions_opened=2,
            early_exit=False,
            false_positive=True,
            input_tokens=2000,
            output_tokens=500,
            total_tokens=2500,
            llm_calls=6,
            latency_seconds=2.0,
        ),
        # Healthy 2: correctly escalated (no false positive)
        ScenarioRunResult(
            id="S-HEALTHY-2",
            category="healthy_false_report",
            title="Fluxo saudável escalado",
            expected_status="NEEDS_HUMAN_TRIAGE",
            actual_status="NEEDS_HUMAN_TRIAGE",
            passed=True,
            attempt_count=1,
            max_attempts=4,
            browser_sessions_opened=1,
            early_exit=False,
            false_positive=False,
            input_tokens=1000,
            output_tokens=300,
            total_tokens=1300,
            llm_calls=4,
            latency_seconds=1.0,
        ),
        # Vague 1: falsely labeled DUPLICATE (reduces duplicate precision!)
        ScenarioRunResult(
            id="S-VAGUE-1",
            category="vague_ambiguous",
            title="Relato vago classificado como duplicata",
            expected_status="NEEDS_HUMAN_TRIAGE",
            actual_status="DUPLICATE",
            passed=False,
            attempt_count=0,
            max_attempts=4,
            browser_sessions_opened=0,
            early_exit=True,
            false_positive=False,
            input_tokens=200,
            output_tokens=100,
            total_tokens=300,
            llm_calls=1,
            latency_seconds=0.4,
        ),
        # Vague 2: safely escalated at Hard Limit
        ScenarioRunResult(
            id="S-VAGUE-2",
            category="vague_ambiguous",
            title="Relato vago escalado",
            expected_status="NEEDS_HUMAN_TRIAGE",
            actual_status="NEEDS_HUMAN_TRIAGE",
            passed=True,
            attempt_count=4,
            max_attempts=4,
            browser_sessions_opened=4,
            early_exit=False,
            false_positive=False,
            input_tokens=3000,
            output_tokens=800,
            total_tokens=3800,
            llm_calls=12,
            latency_seconds=2.6,
        ),
    ]

    metrics = compute_benchmark_metrics(synthetic_results)

    assert metrics.total_scenarios == 8
    assert metrics.passed_scenarios == 5
    assert metrics.overall_accuracy == pytest.approx(5 / 8, abs=1e-4)

    assert metrics.real_bug_total == 2
    assert metrics.real_bug_confirmed == 1
    assert metrics.real_bug_confirmation_rate == 0.5

    assert metrics.duplicate_total == 2
    assert metrics.duplicate_predicted == 3
    assert metrics.duplicate_true_positives == 2
    assert metrics.duplicate_precision == pytest.approx(2 / 3, abs=1e-4)
    assert metrics.duplicate_early_exit_confirmed == 1
    assert metrics.duplicate_early_exit_rate == 0.5

    assert metrics.healthy_total == 2
    assert metrics.healthy_false_positives == 1
    assert metrics.healthy_false_positive_rate == 0.5

    assert metrics.vague_total == 2
    assert metrics.vague_safe_escalations == 1
    assert metrics.vague_safe_escalation_rate == 0.5

    assert metrics.avg_attempts == pytest.approx((1 + 4 + 0 + 1 + 2 + 1 + 0 + 4) / 8, abs=1e-2)
    assert metrics.total_input_tokens == 12000
    assert metrics.total_output_tokens == 3200
    assert metrics.total_tokens == 15200
    assert metrics.avg_input_tokens == 1500.0
    assert metrics.avg_output_tokens == 400.0
    assert metrics.avg_total_tokens == 1900.0
    assert metrics.avg_latency_seconds == pytest.approx(11.0 / 8, abs=1e-4)


def test_run_evals_cli_mock_mode_exports_json_and_markdown_without_repo_pollution(
    tmp_path: Path,
) -> None:
    scratch_dir = REPO_ROOT / "e2e" / ".scratch"
    reports_dir = REPO_ROOT / "data" / "reports"
    before_scratch = sorted(p.name for p in scratch_dir.iterdir())
    before_reports = sorted(p.name for p in reports_dir.iterdir())

    out_dir = tmp_path / "eval_out"
    exit_code = evals_main(
        [
            "--mode",
            "mock",
            "--output-dir",
            str(out_dir),
            "--no-dotenv",
            "--quiet",
        ]
    )
    assert exit_code == 0

    json_path = out_dir / "latest.json"
    md_path = out_dir / "latest.md"
    assert json_path.is_file()
    assert md_path.is_file()
    # No stray .tmp files left behind after atomic write.
    assert sorted(p.name for p in out_dir.iterdir()) == ["latest.json", "latest.md"]

    report = BenchmarkReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert report.mode == "mock"
    assert report.metrics.total_scenarios == 14
    assert report.metrics.passed_scenarios == 14
    assert report.metrics.overall_accuracy == 1.0
    assert report.metrics.real_bug_confirmation_rate == 1.0
    assert report.metrics.duplicate_precision == 1.0
    assert report.metrics.duplicate_early_exit_rate == 1.0
    assert report.metrics.healthy_false_positive_rate == 0.0
    assert report.metrics.vague_safe_escalation_rate == 1.0
    assert report.metrics.avg_attempts > 0.0
    assert report.metrics.avg_input_tokens > 0.0
    assert report.metrics.avg_output_tokens > 0.0
    assert report.metrics.avg_total_tokens == pytest.approx(
        report.metrics.avg_input_tokens + report.metrics.avg_output_tokens,
        abs=0.2,
    )
    assert report.metrics.avg_latency_seconds >= 0.0

    # Verify Early Exit strictly opened 0 browser sessions and 0 attempts for every duplicate.
    duplicate_rows = [row for row in report.results if row.category == "duplicate"]
    assert len(duplicate_rows) == 3
    for row in duplicate_rows:
        assert row.actual_status == "DUPLICATE"
        assert row.attempt_count == 0
        assert row.browser_sessions_opened == 0
        assert row.early_exit is True

    # Verify zero false positives on healthy flows.
    healthy_rows = [row for row in report.results if row.category == "healthy_false_report"]
    assert len(healthy_rows) == 3
    assert all(row.false_positive is False for row in healthy_rows)
    assert all(row.actual_status == "NEEDS_HUMAN_TRIAGE" for row in healthy_rows)

    # Verify Hard Limit (4/4) was exercised on vague scenarios.
    vague_rows = [row for row in report.results if row.category == "vague_ambiguous"]
    assert any(row.attempt_count == 4 for row in vague_rows)

    md_text = md_path.read_text(encoding="utf-8")
    assert "Modo de execução: `mock`" in md_text
    assert "100.0%" in md_text
    assert "0.0%" in md_text
    for row in report.results:
        assert f"`{row.id}`" in md_text

    # Confirm zero pollution of repo scratch/reports directories.
    assert sorted(p.name for p in scratch_dir.iterdir()) == before_scratch
    assert sorted(p.name for p in reports_dir.iterdir()) == before_reports


def test_run_evals_cli_live_mode_fails_fast_without_llm_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    exit_code = evals_main(
        [
            "--mode",
            "live",
            "--no-dotenv",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "GROQ_API_KEY" in captured.err
    assert not (tmp_path / "latest.json").exists()


def test_portfolio_preview_versioned_evals_and_readme_links_exist() -> None:
    preview_path = REPO_ROOT / "docs" / "assets" / "dashboard-preview.png"
    assert preview_path.is_file()
    header = preview_path.read_bytes()[:8]
    assert header == PNG_MAGIC_BYTES
    assert preview_path.stat().st_size > 10_000

    latest_json = DEFAULT_RESULTS_DIR / "latest.json"
    latest_md = DEFAULT_RESULTS_DIR / "latest.md"
    assert latest_json.is_file()
    assert latest_md.is_file()
    versioned_report = BenchmarkReport.model_validate_json(latest_json.read_text(encoding="utf-8"))
    assert versioned_report.mode == "mock"
    assert versioned_report.metrics.overall_accuracy == 1.0
    assert versioned_report.metrics.healthy_false_positive_rate == 0.0

    readme_path = REPO_ROOT / "README.md"
    assert readme_path.is_file()
    readme_text = readme_path.read_text(encoding="utf-8")
    for expected_ref in [
        "docs/assets/dashboard-preview.png",
        "```mermaid",
        "docker compose up --build factory-api",
        "evals/",
        "--mode live",
        "docs/PDD.md",
        "api/README.md",
        "target-app/README.md",
    ]:
        assert expected_ref in readme_text, (
            f"Referência obrigatória ausente no README.md: {expected_ref}"
        )
