"""Sanity tests for Phase 0 repository foundation and governance artifacts."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_required_directories_exist() -> None:
    expected_dirs = [
        ".github/workflows",
        "target-app/backend",
        "target-app/frontend",
        "mcp-servers",
        "orchestrator",
        "orchestrator/agents",
        "api",
        "e2e/.scratch",
        "evals",
        "frontend",
        "frontend/src",
        "data",
        "docs",
        "tests",
    ]
    for relative_dir in expected_dirs:
        target = REPO_ROOT / relative_dir
        assert target.is_dir(), f"Expected directory missing: {relative_dir}"


def test_governance_and_config_files_exist() -> None:
    for relative_file in [
        "AGENTS.md",
        "docs/PDD.md",
        ".env.example",
        ".gitignore",
        "pyproject.toml",
        "e2e/.scratch/.gitkeep",
    ]:
        assert (REPO_ROOT / relative_file).is_file(), f"Missing file: {relative_file}"


def test_env_example_contains_hard_limit_and_free_tier_vars() -> None:
    env_text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for expected_key in [
        "GROQ_API_KEY=",
        "GEMINI_API_KEY=",
        "MAX_REPRO_ATTEMPTS=4",
        "SANDBOX_TEST_TIMEOUT_SECONDS=45",
        "MOCK_BACKLOG_PATH=",
        "E2E_SCRATCH_DIR=",
    ]:
        assert expected_key in env_text, f"Missing expected entry in .env.example: {expected_key}"


def test_gitignore_protects_env_and_scratch_sandbox() -> None:
    content = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    gitignore_lines = [line.strip() for line in content.splitlines()]
    assert ".env" in gitignore_lines
    assert "e2e/.scratch/*" in gitignore_lines
    assert "!e2e/.scratch/.gitkeep" in gitignore_lines


def test_pyproject_toml_configures_ruff_and_pytest() -> None:
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        config = tomllib.load(fh)

    assert config["project"]["name"] == "autotriage-repro-factory"
    assert config["project"]["requires-python"] == ">=3.11"
    assert "ruff" in config["tool"]
    assert "pytest" in config["tool"]


def test_mock_backlog_has_two_valid_issues() -> None:
    backlog_path = REPO_ROOT / "data/mock_backlog.json"
    data = json.loads(backlog_path.read_text(encoding="utf-8"))

    assert data["schema_version"] == "1.0"
    issues = data["issues"]
    assert isinstance(issues, list)
    assert len(issues) == 2

    required_fields = {
        "id",
        "title",
        "description",
        "status",
        "severity",
        "target_route",
        "component",
        "labels",
        "created_at",
    }
    valid_severities = {"low", "medium", "high", "critical"}
    seen_ids: set[str] = set()

    for issue in issues:
        assert required_fields.issubset(issue.keys())
        assert issue["severity"] in valid_severities
        assert issue["id"] not in seen_ids
        seen_ids.add(issue["id"])

    assert any("DESC10" in issue["title"] for issue in issues)
