"""Unit and E2E tests for Phase 2 MCP layer (FastMCP server + @playwright/mcp)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from tests.conftest import TargetAppServers

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_SERVERS_DIR = REPO_ROOT / "mcp-servers"


def _load_module(name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, file_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


triage_mcp = _load_module("triage_tools_mcp", MCP_SERVERS_DIR / "triage_tools_mcp.py")
playwright_mcp = _load_module("playwright_mcp", MCP_SERVERS_DIR / "playwright_mcp.py")


def _extract_payload(call_result: Any) -> dict[str, Any]:
    structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    data = getattr(call_result, "data", None)
    if hasattr(data, "model_dump"):
        return dict(data.model_dump())
    if isinstance(data, dict):
        return data
    text = _extract_text(call_result)
    parsed = json.loads(text)
    assert isinstance(parsed, dict)
    return parsed


def _extract_text(call_result: Any) -> str:
    parts: list[str] = []
    for block in getattr(call_result, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


def test_fastmcp_registers_all_four_tools() -> None:
    async def _run() -> list[str]:
        async with Client(triage_mcp.mcp) as client:
            tools = await client.list_tools()
            return sorted(tool.name for tool in tools)

    tool_names = asyncio.run(_run())
    assert tool_names == [
        "publish_triage_report",
        "run_repro_test_in_sandbox",
        "search_existing_issues",
        "write_scratch_test",
    ]


def test_search_existing_issues_detects_duplicates_and_avoids_false_positives() -> None:
    async def _search(query: str) -> dict[str, Any]:
        async with Client(triage_mcp.mcp) as client:
            result = await client.call_tool("search_existing_issues", {"query": query})
            return _extract_payload(result)

    # Scenario 4: duplicate report about negative total with DESC10 coupon
    dup_exact = asyncio.run(_search("cupom DESC10 deixando o total negativo no checkout"))
    assert dup_exact["total_issues_searched"] == 2
    assert dup_exact["potential_duplicate"] is True
    assert dup_exact["top_match_id"] == "ISSUE-001"
    assert dup_exact["matches"][0]["score"] >= 0.7
    assert "desc10" in dup_exact["matches"][0]["matched_terms"]
    assert dup_exact["matches"][0]["match_reason"]

    dup_short = asyncio.run(_search("total negativo com cupom"))
    assert dup_short["potential_duplicate"] is True
    assert dup_short["top_match_id"] == "ISSUE-001"

    # Match against ISSUE-002 (accent-insensitive)
    sort_match = asyncio.run(_search("filtro de ordenacao por preco ao recarregar produtos"))
    assert sort_match["potential_duplicate"] is True
    assert sort_match["top_match_id"] == "ISSUE-002"

    # Scenario 5: unrelated report about Pix button should not trigger duplicate
    unrelated = asyncio.run(_search("usuario diz que o botao de Pix sumiu"))
    assert unrelated["potential_duplicate"] is False
    assert unrelated["matches"] == []

    # Regression (AGENTS.md Rule 5): unrelated bug on /products mentioning
    # catalogo/produtos/vitrine must not falsely match ISSUE-002 (sort order F5 bug)
    unrelated_products_bug = asyncio.run(
        _search(
            "Ao abrir o catálogo de produtos (/products), digitar '%' na busca "
            "a vitrine quebra com erro HTTP 500."
        )
    )
    assert unrelated_products_bug["potential_duplicate"] is False


def test_write_scratch_test_writes_inside_sandbox_and_blocks_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))

    async def _write(filename: str, content: str) -> dict[str, Any]:
        async with Client(triage_mcp.mcp) as client:
            result = await client.call_tool(
                "write_scratch_test",
                {"filename": filename, "content": content},
            )
            return _extract_payload(result)

    created = asyncio.run(_write("test_valid_repro.py", "def test_example():\n    assert True\n"))
    written_file = Path(created["absolute_path"])
    assert created["filename"] == "test_valid_repro.py"
    assert written_file.is_file()
    assert written_file.resolve().parent == scratch_dir.resolve()
    assert created["bytes_written"] > 0

    blocked_names = [
        "../test_escape.py",
        "..\\test_escape.py",
        "subdir/test_escape.py",
        "subdir\\test_escape.py",
        "C:\\temp\\test_escape.py",
        "/tmp/test_escape.py",
        "not_a_test.py",
        "test_bad.spec.ts",
        ".gitkeep",
        "test_bad-name.py",
        "",
    ]
    for bad_name in blocked_names:
        with pytest.raises(ToolError):
            asyncio.run(_write(bad_name, "def test_bad():\n    assert False\n"))

    # Empty content must also be rejected
    with pytest.raises(ToolError):
        asyncio.run(_write("test_empty.py", "   \n\t  "))

    # Verify nothing escaped outside scratch_dir
    assert list(tmp_path.iterdir()) == [scratch_dir]


def test_run_repro_test_validates_filename_missing_file_and_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch_dir = tmp_path / "scratch"
    scratch_dir.mkdir()
    monkeypatch.setenv("E2E_SCRATCH_DIR", str(scratch_dir))

    async def _run_sandbox(filename: str, timeout_seconds: int = 45) -> dict[str, Any]:
        async with Client(triage_mcp.mcp) as client:
            result = await client.call_tool(
                "run_repro_test_in_sandbox",
                {
                    "test_filename": filename,
                    "timeout_seconds": timeout_seconds,
                },
            )
            return _extract_payload(result)

    with pytest.raises(ToolError):
        asyncio.run(_run_sandbox("../test_escape.py"))

    with pytest.raises(ToolError):
        asyncio.run(_run_sandbox("test_missing.py"))

    with pytest.raises(ToolError):
        asyncio.run(_run_sandbox("test_missing.py", timeout_seconds=0))


def test_publish_triage_report_is_safe_and_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "reports"
    monkeypatch.setenv("TRIAGE_REPORTS_DIR", str(reports_dir))

    async def _publish(
        report_id: str,
        status: str,
        summary: str,
        artifacts: dict[str, Any],
    ) -> dict[str, Any]:
        async with Client(triage_mcp.mcp) as client:
            result = await client.call_tool(
                "publish_triage_report",
                {
                    "report_id": report_id,
                    "status": status,
                    "summary": summary,
                    "artifacts": artifacts,
                },
            )
            return _extract_payload(result)

    artifacts = {
        "spec_path": "e2e/.scratch/test_bug1.py",
        "trace_path": "e2e/.scratch/artifacts/run1/trace.zip",
    }

    first = asyncio.run(
        _publish(
            report_id="../BUG 001/../../escape",
            status="CONFIRMED",
            summary="Cupom DESC10 aplicado duas vezes deixa total negativo.",
            artifacts=artifacts,
        )
    )
    assert first["sanitized_report_id"] == "BUG-001-escape"
    assert first["updated"] is True

    json_path = Path(first["json_path"])
    md_path = Path(first["markdown_path"])
    assert json_path.is_file()
    assert md_path.is_file()
    assert json_path.resolve().parent == reports_dir.resolve()
    assert md_path.resolve().parent == reports_dir.resolve()

    first_json_text = json_path.read_text(encoding="utf-8")
    first_md_text = md_path.read_text(encoding="utf-8")
    parsed_first = json.loads(first_json_text)
    assert parsed_first["status"] == "CONFIRMED"
    assert parsed_first["artifacts"] == artifacts
    assert "CONFIRMED" in first_md_text
    assert "Cupom DESC10" in first_md_text

    # Second identical call must be idempotent (no duplicate files, unchanged JSON)
    second = asyncio.run(
        _publish(
            report_id="../BUG 001/../../escape",
            status="CONFIRMED",
            summary="Cupom DESC10 aplicado duas vezes deixa total negativo.",
            artifacts=artifacts,
        )
    )
    assert second["updated"] is False
    assert second["json_path"] == first["json_path"]
    assert second["markdown_path"] == first["markdown_path"]
    assert json_path.read_text(encoding="utf-8") == first_json_text
    assert sorted(p.name for p in reports_dir.iterdir()) == [
        "BUG-001-escape.json",
        "BUG-001-escape.md",
    ]

    # Updating status overwrites the same pair of files and preserves created_at
    third = asyncio.run(
        _publish(
            report_id="../BUG 001/../../escape",
            status="DUPLICATE",
            summary="Marcado como duplicata da ISSUE-001.",
            artifacts=artifacts,
        )
    )
    assert third["updated"] is True
    parsed_third = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed_third["status"] == "DUPLICATE"
    assert parsed_third["created_at"] == parsed_first["created_at"]
    assert len(list(reports_dir.iterdir())) == 2

    # Punctuation-only report_id must be rejected
    with pytest.raises(ToolError):
        asyncio.run(
            _publish(
                report_id="../../../",
                status="CONFIRMED",
                summary="Inválido",
                artifacts={},
            )
        )


def test_playwright_mcp_command_uses_non_interactive_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PLAYWRIGHT_MCP_BIN", raising=False)
    spec = playwright_mcp.build_playwright_mcp_command(
        headless=True,
        isolated=True,
        browser="chromium",
    )
    assert "-y" in spec.args
    assert "@playwright/mcp@latest" in spec.args
    assert "--headless" in spec.args
    assert "--isolated" in spec.args
    assert "--browser" in spec.args
    assert "chromium" in spec.args
    assert spec.env["NPM_CONFIG_YES"] == "true"


@pytest.mark.e2e
def test_playwright_mcp_captures_real_accessibility_snapshot(
    target_app_servers: TargetAppServers,
) -> None:
    transport = playwright_mcp.create_playwright_mcp_transport(
        headless=True,
        isolated=True,
    )

    async def _run() -> tuple[list[str], str, str]:
        async with Client(transport) as client:
            tools = await client.list_tools()
            tool_names = [tool.name for tool in tools]

            nav_products = await client.call_tool(
                "browser_navigate",
                {"url": f"{target_app_servers.frontend_url}/products"},
            )
            snap_products = await client.call_tool("browser_snapshot", {})
            products_text = f"{_extract_text(nav_products)}\n{_extract_text(snap_products)}"

            nav_cart = await client.call_tool(
                "browser_navigate",
                {"url": f"{target_app_servers.frontend_url}/cart"},
            )
            snap_cart = await client.call_tool("browser_snapshot", {})
            cart_text = f"{_extract_text(nav_cart)}\n{_extract_text(snap_cart)}"
            return tool_names, products_text, cart_text

    tool_names, products_snapshot, cart_snapshot = asyncio.run(_run())

    assert "browser_navigate" in tool_names
    assert "browser_snapshot" in tool_names
    assert "Catálogo de Produtos" in products_snapshot
    assert "Buscar produtos" in products_snapshot
    assert "Cabo USB-C Trançado 2m" in products_snapshot
    assert "Seu Carrinho" in cart_snapshot


@pytest.mark.e2e
def test_sandbox_runner_reproduces_bug1_and_generates_artifacts(
    target_app_servers: TargetAppServers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TARGET_APP_DB_PATH", str(target_app_servers.db_path))
    monkeypatch.delenv("E2E_SCRATCH_DIR", raising=False)

    scratch_filename = "test_phase2_smoke_bug1_repro.py"
    repro_test_code = """from __future__ import annotations

import os
from playwright.sync_api import Page, expect


def test_bug1_desc10_should_not_allow_negative_total(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/cart")

    expect(page.get_by_role("heading", name="Seu Carrinho")).to_be_visible()

    for expected_coupons in (1, 2):
        page.get_by_label("Cupom de desconto", exact=True).fill("DESC10")
        with page.expect_response(
            lambda resp: resp.url.endswith("/api/cart/coupon") and resp.request.method == "POST"
        ):
            page.get_by_role("button", name="Aplicar Cupom").click()
        expect(
            page.get_by_role("list", name="Cupons aplicados").get_by_role("listitem")
        ).to_have_count(expected_coupons)

    # Expected healthy behavior: total must never become negative after applying coupons.
    # Fails against seeded Bug 1 (-R$ 5,00), proving the bug and retaining artifacts.
    total_text = page.locator("#cart-total").inner_text().strip()
    assert not total_text.startswith("-"), f"Total negativo inesperado no carrinho: {total_text}"
"""

    written_path: Path | None = None
    artifacts_dir: Path | None = None

    async def _execute_sandbox_flow() -> tuple[dict[str, Any], dict[str, Any]]:
        async with Client(triage_mcp.mcp) as client:
            write_res = await client.call_tool(
                "write_scratch_test",
                {"filename": scratch_filename, "content": repro_test_code},
            )
            run_res = await client.call_tool(
                "run_repro_test_in_sandbox",
                {
                    "test_filename": scratch_filename,
                    "timeout_seconds": 45,
                    "target_url": target_app_servers.frontend_url,
                },
            )
            return _extract_payload(write_res), _extract_payload(run_res)

    try:
        write_payload, run_payload = asyncio.run(_execute_sandbox_flow())
        written_path = Path(write_payload["absolute_path"])
        artifacts_dir = Path(run_payload["artifacts_dir"])

        assert written_path.is_file()
        assert written_path.parent == (REPO_ROOT / "e2e" / ".scratch").resolve()

        assert run_payload["timed_out"] is False
        assert run_payload["exit_code"] != 0
        assert run_payload["target_url"] == target_app_servers.frontend_url
        assert artifacts_dir.is_dir()

        trace_path = run_payload["trace_path"]
        video_path = run_payload["video_path"]
        screenshot_path = run_payload["screenshot_path"]

        assert trace_path is not None and Path(trace_path).is_file()
        assert video_path is not None and Path(video_path).is_file()
        assert screenshot_path is not None and Path(screenshot_path).is_file()
        assert Path(trace_path).resolve().is_relative_to(artifacts_dir.resolve())
        assert Path(video_path).resolve().is_relative_to(artifacts_dir.resolve())
        assert Path(screenshot_path).resolve().is_relative_to(artifacts_dir.resolve())
    finally:
        if written_path is not None and written_path.exists():
            written_path.unlink(missing_ok=True)
        if artifacts_dir is not None and artifacts_dir.exists():
            shutil.rmtree(artifacts_dir, ignore_errors=True)
