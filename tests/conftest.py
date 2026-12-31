"""Shared pytest fixtures for running isolated target-app servers across E2E tests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytest

_PLAYWRIGHT_SYNC_FIXTURES: frozenset[str] = frozenset({"playwright", "browser", "context", "page"})


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict[str, Any]) -> dict[str, Any]:
    """Ensure Chromium runs with --disable-dev-shm-usage in containerized CI/local runs."""
    existing = list(browser_type_launch_args.get("args") or [])
    if "--disable-dev-shm-usage" not in existing:
        existing.append("--disable-dev-shm-usage")
    return {**browser_type_launch_args, "args": existing}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run sync pytest-playwright fixture tests last so sync_playwright's session loop
    never collides with tests that invoke asyncio.run() directly."""
    non_pw: list[pytest.Item] = []
    pw_items: list[pytest.Item] = []
    for item in items:
        fixture_names = set(getattr(item, "fixturenames", ()))
        if fixture_names & _PLAYWRIGHT_SYNC_FIXTURES:
            pw_items.append(item)
        else:
            non_pw.append(item)
    items[:] = [*non_pw, *pw_items]


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "target-app" / "backend"
FRONTEND_DIR = REPO_ROOT / "target-app" / "frontend"
RESET_SEED_SCRIPT = BACKEND_DIR / "reset_seed.py"
FRONTEND_SERVE_SCRIPT = FRONTEND_DIR / "serve.py"
SERVER_HOST = "127.0.0.1"
STARTUP_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class TargetAppServers:
    """Running target-app server coordinates and isolated database path."""

    backend_url: str
    frontend_url: str
    db_path: Path


def _find_free_port(host: str = SERVER_HOST) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def run_reset_seed(db_path: Path) -> None:
    """Reset the SQLite database at db_path to the deterministic target-app seed."""
    env = os.environ.copy()
    env["TARGET_APP_DB_PATH"] = str(db_path)
    subprocess.run(
        [sys.executable, str(RESET_SEED_SCRIPT)],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _read_log_tail(log_path: Path, max_chars: int = 2000) -> str:
    if not log_path.exists():
        return ""
    content = log_path.read_text(encoding="utf-8", errors="replace")
    return content[-max_chars:]


def _wait_for_http_200(
    url: str,
    proc: subprocess.Popen[bytes],
    label: str,
    log_path: Path,
    timeout: float = STARTUP_TIMEOUT_SECONDS,
) -> None:
    deadline = time.monotonic() + timeout
    last_error = ""

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log_tail = _read_log_tail(log_path)
            raise RuntimeError(
                f"{label} exited early with code {proc.returncode} while waiting for {url}.\n"
                f"Log output:\n{log_tail}"
            )
        try:
            with urlopen(url, timeout=1.5) as response:
                if response.status == 200:
                    return
                last_error = f"HTTP {response.status}"
        except (HTTPError, URLError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.2)

    log_tail = _read_log_tail(log_path)
    raise TimeoutError(
        f"Timed out after {timeout:.1f}s waiting for {label} at {url} ({last_error}).\n"
        f"Log output:\n{log_tail}"
    )


def _terminate_process(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


@pytest.fixture(scope="session")
def target_app_servers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TargetAppServers]:
    """Start isolated target-app backend and frontend servers on free ports for the session."""
    session_dir = tmp_path_factory.mktemp("target_app_e2e")
    db_path = session_dir / "e2e_ecommerce.db"
    backend_log_path = session_dir / "backend.log"
    frontend_log_path = session_dir / "frontend.log"

    run_reset_seed(db_path)

    backend_port = _find_free_port()
    frontend_port = _find_free_port()
    while frontend_port == backend_port:
        frontend_port = _find_free_port()

    backend_url = f"http://{SERVER_HOST}:{backend_port}"
    frontend_url = f"http://{SERVER_HOST}:{frontend_port}"

    backend_env = os.environ.copy()
    backend_env["TARGET_APP_DB_PATH"] = str(db_path)
    backend_env["TARGET_APP_CORS_ORIGINS"] = frontend_url

    frontend_env = os.environ.copy()
    frontend_env["TARGET_APP_FRONTEND_HOST"] = SERVER_HOST
    frontend_env["TARGET_APP_FRONTEND_PORT"] = str(frontend_port)
    frontend_env["TARGET_APP_API_URL"] = backend_url
    frontend_env["TARGET_APP_FRONTEND_QUIET"] = "1"

    backend_proc: subprocess.Popen[bytes] | None = None
    frontend_proc: subprocess.Popen[bytes] | None = None

    with (
        backend_log_path.open("wb") as backend_log,
        frontend_log_path.open("wb") as frontend_log,
    ):
        try:
            backend_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "main:app",
                    "--app-dir",
                    str(BACKEND_DIR),
                    "--host",
                    SERVER_HOST,
                    "--port",
                    str(backend_port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(REPO_ROOT),
                env=backend_env,
                stdout=backend_log,
                stderr=subprocess.STDOUT,
            )
            _wait_for_http_200(
                f"{backend_url}/health",
                backend_proc,
                label=f"target-app backend (port {backend_port})",
                log_path=backend_log_path,
            )

            frontend_proc = subprocess.Popen(
                [sys.executable, str(FRONTEND_SERVE_SCRIPT)],
                cwd=str(REPO_ROOT),
                env=frontend_env,
                stdout=frontend_log,
                stderr=subprocess.STDOUT,
            )
            _wait_for_http_200(
                f"{frontend_url}/config.js",
                frontend_proc,
                label=f"target-app frontend (port {frontend_port})",
                log_path=frontend_log_path,
            )

            yield TargetAppServers(
                backend_url=backend_url,
                frontend_url=frontend_url,
                db_path=db_path,
            )
        finally:
            _terminate_process(frontend_proc)
            _terminate_process(backend_proc)
