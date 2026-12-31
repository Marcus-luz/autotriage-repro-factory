"""Windows-compatible stdio configuration helper for the official @playwright/mcp server."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from fastmcp.client.transports import StdioTransport

DEFAULT_PLAYWRIGHT_MCP_CONFIG_PATH = Path(__file__).resolve().parent / "playwright-mcp.config.json"


@dataclass(frozen=True)
class PlaywrightMCPCommand:
    """Resolved command, arguments, and environment for launching @playwright/mcp via stdio."""

    command: str
    args: list[str]
    env: dict[str, str]


def _default_playwright_cache_dir() -> Path | None:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom and custom != "0":
        return Path(custom)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        return Path(local_app_data) / "ms-playwright" if local_app_data else None
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def _discover_installed_chromium_executable() -> str | None:
    explicit = os.environ.get("PLAYWRIGHT_MCP_EXECUTABLE_PATH", "").strip()
    if explicit:
        return explicit

    cache_dir = _default_playwright_cache_dir()
    if cache_dir is None or not cache_dir.is_dir():
        return None

    if sys.platform == "win32":
        patterns = ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe")
    elif sys.platform == "darwin":
        mac_app = "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        patterns = (
            f"chromium-*/chrome-mac-arm64/{mac_app}",
            f"chromium-*/chrome-mac-x64/{mac_app}",
            "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        )
    else:
        patterns = ("chromium-*/chrome-linux64/chrome", "chromium-*/chrome-linux/chrome")

    candidates: list[Path] = []
    for pattern in patterns:
        candidates.extend(path for path in cache_dir.glob(pattern) if path.is_file())

    if not candidates:
        return None
    # Pick the newest revision folder (e.g., chromium-1260 over older revisions).
    candidates.sort(key=lambda path: path.as_posix(), reverse=True)
    return str(candidates[0])


def build_playwright_mcp_command(
    *,
    headless: bool = True,
    isolated: bool = True,
    browser: str | None = None,
    executable_path: str | None = None,
) -> PlaywrightMCPCommand:
    """Build a non-interactive stdio launch spec for @playwright/mcp compatible with Windows."""
    server_args: list[str] = []
    if headless:
        server_args.append("--headless")
    if isolated:
        server_args.append("--isolated")

    resolved_browser = (
        browser.strip()
        if isinstance(browser, str) and browser.strip()
        else os.environ.get("PLAYWRIGHT_MCP_BROWSER", "chromium").strip()
    )
    if resolved_browser:
        server_args.extend(["--browser", resolved_browser])

    resolved_exec = (
        executable_path.strip()
        if isinstance(executable_path, str) and executable_path.strip()
        else (
            _discover_installed_chromium_executable()
            if resolved_browser == "chromium"
            else os.environ.get("PLAYWRIGHT_MCP_EXECUTABLE_PATH", "").strip() or None
        )
    )
    if resolved_exec:
        server_args.extend(["--executable-path", resolved_exec])

    configured_config = os.environ.get("PLAYWRIGHT_MCP_CONFIG", "").strip()
    config_path = (
        Path(configured_config) if configured_config else DEFAULT_PLAYWRIGHT_MCP_CONFIG_PATH
    )
    if resolved_browser == "chromium" and config_path.is_file():
        server_args.extend(["--config", str(config_path)])

    env = dict(os.environ)
    env.setdefault("NPM_CONFIG_UPDATE_NOTIFIER", "false")
    env.setdefault("NPM_CONFIG_YES", "true")
    env.setdefault("CI", "1")

    # Prefer pre-installed @playwright/mcp binary when explicitly configured (e.g., Docker image).
    configured_bin = os.environ.get("PLAYWRIGHT_MCP_BIN", "").strip()
    if configured_bin:
        resolved_bin = shutil.which(configured_bin) or configured_bin
        if sys.platform == "win32" and not resolved_bin.lower().endswith(".exe"):
            comspec = os.environ.get("COMSPEC", "cmd.exe")
            bin_name = Path(resolved_bin).name
            safe_bin = (
                bin_name if (" " in resolved_bin and shutil.which(bin_name)) else resolved_bin
            )
            return PlaywrightMCPCommand(
                command=comspec,
                args=["/c", safe_bin, *server_args],
                env=env,
            )
        return PlaywrightMCPCommand(command=resolved_bin, args=server_args, env=env)

    mcp_args = ["-y", "@playwright/mcp@latest", *server_args]

    if sys.platform == "win32":
        npx_path = shutil.which("npx.cmd") or shutil.which("npx")
        if npx_path and npx_path.lower().endswith(".exe"):
            return PlaywrightMCPCommand(command=npx_path, args=mcp_args, env=env)
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        # Avoid spaces in the executable token passed to cmd.exe /c so cmd.exe never
        # strips outer quotes when subsequent arguments (e.g. --config) also contain spaces.
        npx_entry = "npx.cmd" if (npx_path and " " in npx_path) else (npx_path or "npx")
        return PlaywrightMCPCommand(
            command=comspec,
            args=["/c", npx_entry, *mcp_args],
            env=env,
        )

    npx_path = shutil.which("npx") or "npx"
    return PlaywrightMCPCommand(command=npx_path, args=mcp_args, env=env)


def create_playwright_mcp_transport(
    *,
    headless: bool = True,
    isolated: bool = True,
    browser: str | None = None,
    executable_path: str | None = None,
) -> StdioTransport:
    """Create a FastMCP StdioTransport connected to the official @playwright/mcp server."""
    spec = build_playwright_mcp_command(
        headless=headless,
        isolated=isolated,
        browser=browser,
        executable_path=executable_path,
    )
    return StdioTransport(command=spec.command, args=spec.args, env=spec.env)
