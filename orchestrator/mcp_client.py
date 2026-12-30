"""MCP client abstractions reusing Phase 2 FastMCP and @playwright/mcp modules."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

from fastmcp import Client

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_SERVERS_DIR = REPO_ROOT / "mcp-servers"

# Explicitly forbidden in browser repro sessions to uphold the no-Vision-LLM invariant.
FORBIDDEN_BROWSER_TOOLS: frozenset[str] = frozenset({"browser_take_screenshot"})


def _load_mcp_module(module_name: str, filename: str) -> ModuleType:
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing

    file_path = MCP_SERVERS_DIR / filename
    if not file_path.is_file():
        raise FileNotFoundError(f"Módulo MCP não encontrado: {file_path}")

    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Não foi possível carregar especificação do módulo: {file_path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def load_triage_tools_module() -> ModuleType:
    """Load mcp-servers/triage_tools_mcp.py with module caching."""
    return _load_mcp_module("triage_tools_mcp", "triage_tools_mcp.py")


@lru_cache(maxsize=1)
def load_playwright_mcp_module() -> ModuleType:
    """Load mcp-servers/playwright_mcp.py with module caching."""
    return _load_mcp_module("playwright_mcp", "playwright_mcp.py")


def extract_mcp_text(call_result: Any) -> str:
    """Extract strictly text blocks from a FastMCP call_tool result (never base64 images)."""
    parts: list[str] = []
    for block in getattr(call_result, "content", []) or []:
        block_type = getattr(block, "type", None)
        if block_type == "image":
            continue
        text = getattr(block, "text", None)
        if isinstance(text, str) and text.strip():
            parts.append(text)
    return "\n".join(parts)


def extract_mcp_payload(call_result: Any) -> dict[str, Any]:
    """Extract a structured dictionary payload from a FastMCP tool result."""
    structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    data = getattr(call_result, "data", None)
    if hasattr(data, "model_dump"):
        return dict(data.model_dump())
    if isinstance(data, dict):
        return data
    text = extract_mcp_text(call_result)
    if not text:
        return {}
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError(f"Payload MCP inesperado (esperado dict): {type(parsed).__name__}")
    return parsed


class TriageMCPClient(Protocol):
    """Protocol for calling the 4 deterministic triage/sandbox MCP tools."""

    async def search_existing_issues(self, query: str) -> dict[str, Any]: ...

    async def write_scratch_test(self, filename: str, content: str) -> dict[str, Any]: ...

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]: ...

    async def publish_triage_report(
        self,
        report_id: str,
        status: str,
        summary: str,
        artifacts: dict[str, Any],
    ) -> dict[str, Any]: ...


class FastMCPTriageClient:
    """In-process FastMCP client backed by mcp-servers/triage_tools_mcp.py."""

    def __init__(self, mcp_server: Any | None = None) -> None:
        self._mcp_server = mcp_server

    def _get_server(self) -> Any:
        if self._mcp_server is not None:
            return self._mcp_server
        return load_triage_tools_module().mcp

    async def _call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with Client(self._get_server()) as client:
            result = await client.call_tool(tool_name, arguments)
            return extract_mcp_payload(result)

    async def search_existing_issues(self, query: str) -> dict[str, Any]:
        return await self._call("search_existing_issues", {"query": query})

    async def write_scratch_test(self, filename: str, content: str) -> dict[str, Any]:
        return await self._call(
            "write_scratch_test",
            {"filename": filename, "content": content},
        )

    async def run_repro_test_in_sandbox(
        self,
        test_filename: str,
        *,
        timeout_seconds: int = 45,
        target_url: str | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {
            "test_filename": test_filename,
            "timeout_seconds": timeout_seconds,
        }
        if target_url is not None:
            args["target_url"] = target_url
        return await self._call("run_repro_test_in_sandbox", args)

    async def publish_triage_report(
        self,
        report_id: str,
        status: str,
        summary: str,
        artifacts: dict[str, Any],
    ) -> dict[str, Any]:
        return await self._call(
            "publish_triage_report",
            {
                "report_id": report_id,
                "status": status,
                "summary": summary,
                "artifacts": artifacts,
            },
        )


class BrowserMCPSession(Protocol):
    """Protocol for an active Accessibility-Snapshot browser MCP session."""

    async def list_tools(self) -> list[str]: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str: ...


class BrowserMCPClient(Protocol):
    """Protocol for opening isolated browser MCP sessions."""

    def session(self) -> AbstractAsyncContextManager[BrowserMCPSession]: ...


class _PlaywrightMCPSessionAdapter:
    """Thin text-only wrapper over a live fastmcp.Client connected to @playwright/mcp."""

    def __init__(self, client: Client[Any]) -> None:
        self._client = client

    async def list_tools(self) -> list[str]:
        tools = await self._client.list_tools()
        return [tool.name for tool in tools if tool.name not in FORBIDDEN_BROWSER_TOOLS]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        if name in FORBIDDEN_BROWSER_TOOLS:
            raise ValueError(
                f"Ferramenta '{name}' bloqueada: navegação usa apenas Accessibility Snapshots."
            )
        result = await self._client.call_tool(name, arguments)
        return extract_mcp_text(result)


class PlaywrightMCPClient:
    """Stdio FastMCP client reusing mcp-servers/playwright_mcp.py for Windows compatibility."""

    def __init__(
        self,
        *,
        headless: bool | None = None,
        isolated: bool = True,
        browser: str | None = None,
        executable_path: str | None = None,
    ) -> None:
        if headless is None:
            env_headless = os.environ.get("PLAYWRIGHT_HEADLESS", "true").strip().lower()
            headless = env_headless not in {"0", "false", "no"}
        self._headless = headless
        self._isolated = isolated
        self._browser = browser
        self._executable_path = executable_path

    @asynccontextmanager
    async def session(self) -> AsyncIterator[BrowserMCPSession]:
        playwright_mod = load_playwright_mcp_module()
        transport = playwright_mod.create_playwright_mcp_transport(
            headless=self._headless,
            isolated=self._isolated,
            browser=self._browser,
            executable_path=self._executable_path,
        )
        async with Client(transport) as client:
            yield _PlaywrightMCPSessionAdapter(client)
