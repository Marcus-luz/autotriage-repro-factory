"""Permanent real-browser E2E tests for Phase 1 target-app using pytest-playwright."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytest
from playwright.sync_api import ConsoleMessage, Page, Request, Response, expect

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "target-app" / "backend"
FRONTEND_DIR = REPO_ROOT / "target-app" / "frontend"
RESET_SEED_SCRIPT = BACKEND_DIR / "reset_seed.py"
FRONTEND_SERVE_SCRIPT = FRONTEND_DIR / "serve.py"
FRONTEND_HOST = "127.0.0.1"
FRONTEND_PORT = 3000
STARTUP_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class TargetAppServers:
    """Running target-app server coordinates and isolated database path."""

    backend_url: str
    frontend_url: str
    db_path: Path


@dataclass
class BrowserErrorTracker:
    """Collects browser console errors, CORS errors, and uncaught page exceptions."""

    console_errors: list[str] = field(default_factory=list)
    cors_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)

    def handle_console(self, message: ConsoleMessage) -> None:
        text = message.text
        location = message.location
        resource_url = location.get("url") if isinstance(location, dict) else None
        formatted = f"{text} [{resource_url}]" if resource_url else text

        lowered = text.lower()
        if "cors" in lowered or "access-control-allow-origin" in lowered:
            self.cors_errors.append(formatted)
        if message.type == "error":
            self.console_errors.append(formatted)

    def handle_pageerror(self, error: Exception) -> None:
        self.page_errors.append(str(error))

    def assert_clean(self, *, allow_bug2_500: bool = False) -> None:
        assert not self.page_errors, f"Uncaught JS page errors: {self.page_errors}"
        assert not self.cors_errors, f"Unexpected CORS console errors: {self.cors_errors}"

        if not allow_bug2_500:
            unexpected = list(self.console_errors)
        else:
            unexpected = [
                msg for msg in self.console_errors if not _is_expected_bug2_console_error(msg)
            ]

        assert not unexpected, f"Unexpected browser console errors: {unexpected}"


def _is_expected_bug2_console_error(message: str) -> bool:
    """Allow only the intentional HTTP 500 error logs triggered by Bug 2 on /products."""
    lowered = message.lower()
    is_chromium_500 = "failed to load resource" in lowered and "status of 500" in lowered
    is_app_js_500 = "erro http 500 ao buscar produtos:" in lowered
    return is_chromium_500 or is_app_js_500


def _find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _run_reset_seed(db_path: Path) -> None:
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
    """Start isolated target-app backend and frontend servers for the E2E session."""
    session_dir = tmp_path_factory.mktemp("target_app_e2e")
    db_path = session_dir / "e2e_ecommerce.db"
    backend_log_path = session_dir / "backend.log"
    frontend_log_path = session_dir / "frontend.log"

    _run_reset_seed(db_path)

    backend_port = _find_free_port()
    backend_url = f"http://127.0.0.1:{backend_port}"
    frontend_url = f"http://{FRONTEND_HOST}:{FRONTEND_PORT}"

    backend_env = os.environ.copy()
    backend_env["TARGET_APP_DB_PATH"] = str(db_path)

    frontend_env = os.environ.copy()
    frontend_env["TARGET_APP_FRONTEND_HOST"] = FRONTEND_HOST
    frontend_env["TARGET_APP_FRONTEND_PORT"] = str(FRONTEND_PORT)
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
                    "127.0.0.1",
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
                label="target-app backend",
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
                label=f"target-app frontend (port {FRONTEND_PORT})",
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


@pytest.fixture()
def browser_env(
    page: Page,
    target_app_servers: TargetAppServers,
) -> tuple[Page, TargetAppServers, BrowserErrorTracker]:
    """Reset isolated SQLite state and attach console/pageerror listeners for each test."""
    _run_reset_seed(target_app_servers.db_path)

    tracker = BrowserErrorTracker()
    page.on("console", tracker.handle_console)
    page.on("pageerror", tracker.handle_pageerror)
    return page, target_app_servers, tracker


def _is_products_response(response: Response, backend_url: str, query: str | None = None) -> bool:
    if not response.url.startswith(f"{backend_url}/api/products"):
        return False
    if query is None:
        return "?" not in response.url
    return f"q={query}" in response.url


@pytest.mark.e2e
def test_products_catalog_search_and_bug2_http_500(
    browser_env: tuple[Page, TargetAppServers, BrowserErrorTracker],
) -> None:
    page, servers, tracker = browser_env

    with page.expect_response(
        lambda resp: _is_products_response(resp, servers.backend_url, query=None)
    ) as initial_load:
        page.goto(f"{servers.frontend_url}/products")
    assert initial_load.value.status == 200

    expect(page.get_by_role("heading", name="Catálogo de Produtos")).to_be_visible()
    expect(page.get_by_role("article")).to_have_count(6)

    search_input = page.get_by_label("Buscar produtos")
    search_button = page.get_by_role("button", name="Buscar", exact=True)

    search_input.fill("Cabo")
    with page.expect_response(
        lambda resp: _is_products_response(resp, servers.backend_url, query="Cabo")
    ) as cabo_search:
        search_button.click()
    assert cabo_search.value.status == 200
    expect(page.get_by_role("article")).to_have_count(1)
    expect(page.get_by_role("heading", name="Cabo USB-C Trançado 2m")).to_be_visible()

    # Bug 2: searching for '%' returns HTTP 500 from /api/products.
    search_input.fill("%")
    with page.expect_response(
        lambda resp: _is_products_response(resp, servers.backend_url, query="%25")
    ) as bug2_search:
        search_button.click()
    assert bug2_search.value.status == 500
    expect(page.get_by_role("alert")).to_contain_text("HTTP 500")

    tracker.assert_clean(allow_bug2_500=True)


@pytest.mark.e2e
def test_cart_initial_item_and_bug1_cumulative_coupon_negative_total(
    browser_env: tuple[Page, TargetAppServers, BrowserErrorTracker],
) -> None:
    page, servers, tracker = browser_env

    page.goto(f"{servers.frontend_url}/cart")

    expect(page.get_by_role("heading", name="Seu Carrinho")).to_be_visible()
    cart_items = page.get_by_role("list", name="Itens no carrinho")
    expect(cart_items).to_contain_text("Cabo USB-C Trançado 2m")
    expect(cart_items).to_contain_text("R$ 15,00")

    summary = page.get_by_role("complementary", name="Resumo do carrinho")
    expect(summary).to_contain_text("R$ 15,00")

    # Bug 1: applying DESC10 twice accumulates discounts and yields a negative total (-R$ 5,00).
    for expected_total, expected_coupons in [("R$ 5,00", 1), ("-R$ 5,00", 2)]:
        page.get_by_label("Cupom de desconto", exact=True).fill("DESC10")
        with page.expect_response(
            lambda resp: (
                resp.url == f"{servers.backend_url}/api/cart/coupon"
                and resp.request.method == "POST"
            )
        ) as coupon_resp:
            page.get_by_role("button", name="Aplicar Cupom").click()
        assert coupon_resp.value.status == 200
        expect(page.locator("#cart-total")).to_have_text(expected_total)
        expect(
            page.get_by_role("list", name="Cupons aplicados").get_by_role("listitem")
        ).to_have_count(expected_coupons)

    expect(summary).to_contain_text("-R$ 5,00")
    tracker.assert_clean()


@pytest.mark.e2e
def test_profile_address_edit_and_bug3_confirm_button_noop(
    browser_env: tuple[Page, TargetAppServers, BrowserErrorTracker],
) -> None:
    page, servers, tracker = browser_env

    with page.expect_response(
        lambda resp: resp.url == f"{servers.backend_url}/api/profile"
    ) as initial_profile:
        page.goto(f"{servers.frontend_url}/profile")
    assert initial_profile.value.status == 200

    expect(page.get_by_role("heading", name="Perfil do Usuário")).to_be_visible()
    street_input = page.get_by_label("Rua")
    number_input = page.get_by_label("Número")
    expect(street_input).to_have_value("Rua das Flores")

    profile_requests_after_load: list[str] = []

    def track_profile_request(request: Request) -> None:
        if "/api/profile" in request.url:
            profile_requests_after_load.append(f"{request.method} {request.url}")

    page.on("request", track_profile_request)

    street_input.fill("Av. Paulista")
    number_input.fill("1000")
    page.get_by_role("button", name="Confirmar Endereço").click()
    page.wait_for_timeout(500)

    # Bug 3: button has no handler, dispatches zero requests to /api/profile, and shows no feedback.
    assert profile_requests_after_load == [], (
        f"Expected zero requests to /api/profile after click, got: {profile_requests_after_load}"
    )
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(page.locator("#global-status")).to_have_text("")
    expect(page.get_by_role("main")).not_to_contain_text(
        re.compile(r"salvo|atualizado|sucesso|confirmado", re.IGNORECASE)
    )

    tracker.assert_clean()


@pytest.mark.e2e
def test_checkout_pix_healthy_flow_clears_cart(
    browser_env: tuple[Page, TargetAppServers, BrowserErrorTracker],
) -> None:
    page, servers, tracker = browser_env

    page.goto(f"{servers.frontend_url}/checkout")

    expect(page.get_by_role("heading", name="Checkout")).to_be_visible()
    summary = page.get_by_role("complementary", name="Resumo do pedido no checkout")
    expect(summary).to_contain_text("Cabo USB-C Trançado 2m")
    expect(summary).to_contain_text("R$ 15,00")

    pix_radio = page.get_by_role("radio", name=re.compile(r"Pix", re.IGNORECASE))
    expect(pix_radio).to_be_checked()

    with page.expect_response(
        lambda resp: (
            resp.url == f"{servers.backend_url}/api/checkout" and resp.request.method == "POST"
        )
    ) as checkout_resp:
        page.get_by_role("button", name="Pagar com Pix").click()
    assert checkout_resp.value.status == 201

    expect(
        page.get_by_role("heading", name=re.compile(r"Pedido #\d+ confirmado com sucesso!"))
    ).to_be_visible()
    expect(page.get_by_role("heading", name="Código Pix Copia e Cola")).to_be_visible()
    expect(page.locator("#pix-code")).to_contain_text("BR.GOV.BCB.PIX")
    expect(page.get_by_role("button", name="Copiar código Pix")).to_be_visible()

    # Cart badge and /cart route should reflect an empty cart after checkout.
    cart_nav_link = page.get_by_role("link", name="Carrinho", exact=True)
    expect(cart_nav_link).to_be_visible()
    cart_nav_link.click()
    expect(page.get_by_text("Seu carrinho está vazio.")).to_be_visible()

    tracker.assert_clean()
