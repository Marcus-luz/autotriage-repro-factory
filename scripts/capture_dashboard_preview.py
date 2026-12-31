"""Reproducible Playwright script to capture SaaS UI previews in docs/assets/.

Spins up the real FastAPI + compiled React SPA (frontend/dist/) on a free localhost port
backed by an isolated temporary directory and deterministic simulated executions (zero
LLM quota), renders an authentic Mini E-Commerce HTTP 500 failure screenshot as an
evidence artifact, and captures high-DPI screenshots of:
  1. docs/assets/landing-preview.png   (Landing Page SaaS em /)
  2. docs/assets/dashboard-preview.png (Sala de Investigação em /app/runs/:id com evidências)

Usage:
    uv run python scripts/capture_dashboard_preview.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import FastAPI
from playwright.sync_api import ConsoleMessage, Page, Response, expect, sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.main import create_app  # noqa: E402
from api.runner import ProgressReporter, QueuedJob  # noqa: E402
from orchestrator.state import (  # noqa: E402
    FactoryState,
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TriageResult,
    create_initial_state,
)

SERVER_HOST = "127.0.0.1"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "docs" / "assets" / "dashboard-preview.png"
DEFAULT_LANDING_OUTPUT_PATH = REPO_ROOT / "docs" / "assets" / "landing-preview.png"
TARGET_APP_CSS_PATH = REPO_ROOT / "target-app" / "frontend" / "styles.css"

SAMPLE_BUG2_SPEC_CODE = """from __future__ import annotations

import os
from playwright.sync_api import Page, expect


def test_bug2_percent_search_should_not_return_http_500(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/products")

    page.get_by_label("Buscar produtos").fill("%")
    with page.expect_response(lambda r: "/api/products" in r.url) as resp_info:
        page.get_by_role("button", name="Buscar").click()

    assert resp_info.value.status == 200, (
        f"Esperado HTTP 200 na busca por '%', mas API retornou HTTP {resp_info.value.status}"
    )
    expect(page.locator("[role='alert'].alert-error")).to_have_count(0)
"""


def _find_free_port(host: str = SERVER_HOST) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _wait_for_http_200(
    url: str,
    proc: subprocess.Popen[bytes],
    log_path: Path,
    timeout: float = 15.0,
) -> None:
    deadline = time.monotonic() + timeout
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"Servidor preview encerrou cedo ({proc.returncode}):\n{tail}")
        try:
            with urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
                last_err = f"HTTP {resp.status}"
        except (HTTPError, URLError, OSError) as exc:
            last_err = str(exc)
        time.sleep(0.15)
    raise TimeoutError(f"Timeout aguardando {url}: {last_err}")


def _terminate_process(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _render_target_app_failure_media(output_png_path: Path, output_webm_path: Path) -> None:
    """Render an authentic Mini E-Commerce /products HTTP 500 PNG and playable WebM video."""
    css_text = TARGET_APP_CSS_PATH.read_text(encoding="utf-8")
    html = f"""<!doctype html>
<html lang="pt-BR">
  <head>
    <meta charset="UTF-8" />
    <title>AutoTriage Store: Catálogo de Produtos</title>
    <style>{css_text}</style>
  </head>
  <body>
    <header class="site-header">
      <div class="container header-inner">
        <a class="brand" href="/products">AutoTriage Store</a>
        <nav class="main-nav" aria-label="Navegação principal">
          <a class="nav-link" aria-current="page" href="/products">Catálogo</a>
          <a class="nav-link" href="/cart">Carrinho (1)</a>
          <a class="nav-link" href="/profile">Perfil</a>
          <a class="nav-link" href="/checkout">Checkout</a>
        </nav>
      </div>
    </header>
    <main class="main-content">
      <div class="container">
        <section>
          <div class="page-header">
            <h1>Catálogo de Produtos</h1>
            <p class="page-subtitle">Busque itens disponíveis e adicione ao seu carrinho.</p>
          </div>
          <form class="card toolbar">
            <div class="field">
              <label for="product-search">Buscar produtos</label>
              <input id="product-search" type="search" value="%" />
            </div>
            <div class="field" style="max-width: 220px;">
              <label for="product-sort">Ordenar por</label>
              <select id="product-sort"><option selected>Relevância</option></select>
            </div>
            <button type="button" class="btn btn-primary">Buscar</button>
            <button type="button" class="btn btn-secondary">Limpar busca</button>
          </form>
          <div role="alert" class="alert alert-error">
            Erro interno do servidor (HTTP 500): Internal Server Error: falha ao processar filtro de
            busca com caracteres especiais no banco de dados.
          </div>
        </section>
      </div>
    </main>
  </body>
</html>
"""
    video_dir = output_webm_path.parent / "_video_capture"
    video_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-gpu", "--disable-dev-shm-usage"],
        )
        try:
            context = browser.new_context(
                viewport={"width": 960, "height": 540},
                device_scale_factor=2,
                record_video_dir=str(video_dir),
                record_video_size={"width": 960, "height": 540},
            )
            page = context.new_page()
            page.set_content(html, wait_until="load")
            page.wait_for_timeout(350)
            page.screenshot(path=str(output_png_path), full_page=False)
            video = page.video
            context.close()
            if video is not None:
                recorded_path = Path(video.path())
                output_webm_path.write_bytes(recorded_path.read_bytes())
        finally:
            browser.close()


def _render_target_app_failure_png(output_path: Path) -> None:
    """Backwards-compatible helper rendering only the failure screenshot PNG."""
    dummy_webm = output_path.with_suffix(".webm")
    _render_target_app_failure_media(output_path, dummy_webm)


def _write_confirmed_artifacts(
    *,
    report_id: str,
    reports_dir: Path,
    scratch_dir: Path,
    failure_png_source: Path,
    failure_webm_source: Path | None = None,
) -> dict[str, str]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    spec_path = scratch_dir / "test_repro_bug2_percent_500_a1.py"
    spec_path.write_text(SAMPLE_BUG2_SPEC_CODE.strip() + "\n", encoding="utf-8")

    run_dir = scratch_dir / "artifacts" / "run_preview_bug2"
    run_dir.mkdir(parents=True, exist_ok=True)

    screenshot_path = run_dir / "failure_bug2_percent_500.png"
    screenshot_path.write_bytes(failure_png_source.read_bytes())

    trace_path = run_dir / "trace.zip"
    trace_path.write_bytes(b"PK\x03\x04playwright-sandbox-trace-preview" * 64)

    video_path = run_dir / "video_bug2_percent_500.webm"
    if failure_webm_source is not None and failure_webm_source.is_file():
        video_path.write_bytes(failure_webm_source.read_bytes())
    else:
        video_path.write_bytes(b"\x1a\x45\xdf\xa3playwright-sandbox-video-preview" * 128)

    md_content = (
        f"# Triage Report: {report_id}\n\n"
        f"- **Report ID:** `{report_id}`\n"
        "- **Status:** `CONFIRMED`\n"
        "- **Severity:** `high`\n"
        "- **Target Route:** `/products`\n"
        "- **Attempts:** `1 / 4`\n\n"
        "## Summary\n\n"
        "Bug confirmado de forma reproduzível após 1 tentativa (exit_code=1). "
        "GET /api/products?q=%25 retornou HTTP 500 Internal Server Error e exibiu alerta "
        "de falha no catálogo.\n\n"
        "## QA Judge Verdict (Isolated Context)\n\n"
        "- **Decision:** `CONFIRMED`\n"
        "- **Evidence:** `test_repro_bug2_percent_500_a1.py` falhou na asserção de status "
        "HTTP 200 com `trace.zip`, vídeo `.webm` e screenshot retidos em falha.\n"
    )
    md_path = reports_dir / f"{report_id}.md"
    md_path.write_text(md_content, encoding="utf-8")

    json_path = reports_dir / f"{report_id}.json"
    json_path.write_text(
        json.dumps(
            {
                "report_id": report_id,
                "status": "CONFIRMED",
                "severity": "high",
                "target_route": "/products",
                "attempt_count": 1,
                "test_exit_code": 1,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    return {
        "spec_path": str(spec_path),
        "screenshot_path": str(screenshot_path),
        "trace_path": str(trace_path),
        "video_path": str(video_path),
        "md_path": str(md_path),
        "json_path": str(json_path),
    }


def create_preview_app() -> FastAPI:
    """ASGI app factory launched by uvicorn for deterministic SPA preview capture."""
    reports_dir = Path(os.environ["TRIAGE_REPORTS_DIR"]).resolve()
    scratch_dir = Path(os.environ["E2E_SCRATCH_DIR"]).resolve()
    db_path = Path(os.environ["FACTORY_DB_PATH"]).resolve()
    failure_png_source = Path(os.environ["PREVIEW_FAILURE_PNG_PATH"]).resolve()
    raw_webm = os.environ.get("PREVIEW_FAILURE_WEBM_PATH", "").strip()
    failure_webm_source = Path(raw_webm).resolve() if raw_webm else None

    async def _preview_runner(job: QueuedJob, reporter: ProgressReporter) -> FactoryState:
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )
        await reporter.report_stage(
            status="TRIAGING",
            stage="triage",
            message="Triage Agent consultando backlog via FastMCP (search_existing_issues).",
            state=state,
        )

        lowered = job.raw_report.lower()
        if "desc10" in lowered and "checkout" in lowered:
            state["triage"] = TriageResult(
                is_duplicate=True,
                duplicate_of_id="ISSUE-001",
                severity="high",
                target_route="/checkout",
                hypothesis="Relato duplicado da ISSUE-001 (cupom DESC10 cumulativo no checkout).",
            )
            state["input_tokens"] = 310
            state["output_tokens"] = 75
            state["total_tokens"] = 385
            state["llm_calls"] = [
                LLMCallMetadata(
                    agent="triage",
                    provider="groq",
                    model="llama-3.3-70b-versatile",
                    input_tokens=310,
                    output_tokens=75,
                    total_tokens=385,
                )
            ]
            state["final_status"] = "DUPLICATE"
            return state

        if "pix" in lowered:
            state["triage"] = TriageResult(
                is_duplicate=False,
                severity="medium",
                target_route="/checkout",
                hypothesis="Verificar disponibilidade do botão 'Pagar com Pix' no checkout.",
            )
            state["attempt_count"] = 4
            state["attempts"] = [
                ReproAttempt(
                    attempt_number=idx,
                    reproduced=False,
                    steps_executed=["goto /checkout", "click Pagar com Pix"],
                    observed_behavior="Botão Pix visível e pedido criado (HTTP 201).",
                )
                for idx in range(1, 5)
            ]
            state["qa_verdict"] = QAVerdict(
                decision="ESCALATE",
                reason=(
                    "Fluxo Pix validado como saudável (exit_code=0); Hard Limit 4/4 "
                    "impediu falso positivo."
                ),
            )
            state["input_tokens"] = 6020
            state["output_tokens"] = 1525
            state["total_tokens"] = 7545
            state["final_status"] = "needs-human-triage"
            return state

        # Default: Bug 2 ('%' HTTP 500) -> CONFIRMED with rich artifacts
        state["triage"] = TriageResult(
            is_duplicate=False,
            severity="high",
            target_route="/products",
            hypothesis="Caractere '%' na busca de /products dispara erro interno HTTP 500.",
        )
        await reporter.report_stage(
            status="REPRODUCING",
            stage="repro",
            message="Repro Agent navegando em /products via Accessibility Snapshots (sem Vision).",
            state=state,
        )

        paths = _write_confirmed_artifacts(
            report_id=job.report_id,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
            failure_png_source=failure_png_source,
            failure_webm_source=failure_webm_source,
        )
        state["attempt_count"] = 1
        state["attempts"] = [
            ReproAttempt(
                attempt_number=1,
                reproduced=True,
                steps_executed=[
                    "browser_navigate -> /products",
                    "browser_type -> textbox 'Buscar produtos' = '%'",
                    "browser_click -> button 'Buscar'",
                ],
                console_errors=["Erro HTTP 500 ao buscar produtos"],
                network_errors=["GET /api/products?q=%25 => 500 Internal Server Error"],
                observed_behavior=(
                    "Alerta HTTP 500 exibido na vitrine após pesquisar '%' "
                    "(GET /api/products?q=%25)."
                ),
                final_url="http://127.0.0.1:3000/products",
            )
        ]
        await reporter.report_stage(
            status="WRITING_TEST",
            stage="test_writer",
            message="Test Writer Agent gravou e executou spec em e2e/.scratch/ (timeout 45s).",
            state=state,
        )

        state["generated_spec_path"] = paths["spec_path"]
        state["screenshot_path"] = paths["screenshot_path"]
        state["trace_path"] = paths["trace_path"]
        state["video_path"] = paths["video_path"]
        state["published_report_md"] = paths["md_path"]
        state["published_report_json"] = paths["json_path"]
        state["test_exit_code"] = 1

        await reporter.report_stage(
            status="JUDGING",
            stage="qa_judge",
            message="Independent QA Judge auditando raw_report + spec + logs em contexto isolado.",
            state=state,
        )
        state["qa_verdict"] = QAVerdict(
            decision="CONFIRMED",
            reason=(
                "O teste falhou determinísticamente na asserção de HTTP 200 ao buscar '%' em "
                "/products (API retornou HTTP 500), com trace.zip, vídeo e screenshot retidos."
            ),
        )
        state["final_status"] = "CONFIRMED"
        state["input_tokens"] = 1730
        state["output_tokens"] = 445
        state["total_tokens"] = 2175
        state["llm_calls"] = [
            LLMCallMetadata(
                agent=name,
                provider="groq",
                model="llama-3.3-70b-versatile",
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
            )
            for name, in_tok, out_tok in [
                ("triage", 310, 75),
                ("repro", 460, 95),
                ("test_writer", 520, 190),
                ("qa_judge", 440, 85),
            ]
        ]
        return state

    return create_app(
        db_path=db_path,
        runner=_preview_runner,
        reports_dir=reports_dir,
        scratch_dir=scratch_dir,
    )


def _post_and_wait_terminal(
    base_url: str,
    raw_report: str,
    *,
    tenant_id: str = "default",
) -> dict[str, Any]:
    payload = json.dumps({"raw_report": raw_report}).encode("utf-8")
    req = Request(
        f"{base_url}/api/v1/reports",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Tenant-ID": tenant_id,
        },
        method="POST",
    )
    with urlopen(req, timeout=5) as resp:
        created = json.loads(resp.read().decode("utf-8"))
    report_id = created["report_id"]

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        detail_req = Request(
            f"{base_url}/api/v1/reports/{report_id}",
            headers={"X-Tenant-ID": tenant_id},
            method="GET",
        )
        with urlopen(detail_req, timeout=5) as resp:
            detail = json.loads(resp.read().decode("utf-8"))
        if detail.get("is_terminal"):
            return dict(detail)
        time.sleep(0.05)
    raise TimeoutError(f"Relatório {report_id} não concluiu a tempo.")


def capture_preview(
    output_path: Path = DEFAULT_OUTPUT_PATH,
    landing_output_path: Path = DEFAULT_LANDING_OUTPUT_PATH,
) -> tuple[Path, Path]:
    """Capture crisp, portfolio-ready PNG previews of the Landing Page and Investigation Room."""
    frontend_index = REPO_ROOT / "frontend" / "dist" / "index.html"
    if not frontend_index.is_file():
        raise FileNotFoundError(
            "frontend/dist/index.html não encontrado. Execute 'npm run build' em frontend/ antes."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    landing_output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="autotriage_preview_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        failure_png = tmp_root / "target_app_bug2_500.png"
        failure_webm = tmp_root / "target_app_bug2_500.webm"
        _render_target_app_failure_media(failure_png, failure_webm)

        port = _find_free_port()
        base_url = f"http://{SERVER_HOST}:{port}"
        log_path = tmp_root / "preview_server.log"

        env = os.environ.copy()
        env["FACTORY_DB_PATH"] = str(tmp_root / "preview.db")
        env["TRIAGE_REPORTS_DIR"] = str(tmp_root / "reports")
        env["E2E_SCRATCH_DIR"] = str(tmp_root / "scratch")
        env["TARGET_APP_URL"] = "http://127.0.0.1:3000"
        env["PREVIEW_FAILURE_PNG_PATH"] = str(failure_png)
        env["PREVIEW_FAILURE_WEBM_PATH"] = str(failure_webm)

        proc: subprocess.Popen[bytes] | None = None
        with log_path.open("wb") as log_handle:
            try:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "scripts.capture_dashboard_preview:create_preview_app",
                        "--factory",
                        "--host",
                        SERVER_HOST,
                        "--port",
                        str(port),
                        "--log-level",
                        "warning",
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                )
                _wait_for_http_200(f"{base_url}/health", proc, log_path)

                # Seed multi-tenant runs across workspaces for realistic SaaS state
                _post_and_wait_terminal(
                    base_url,
                    "Fui pagar com Pix em /checkout e o botão sumiu da tela.",
                    tenant_id="default",
                )
                _post_and_wait_terminal(
                    base_url,
                    "No checkout, aplicar o cupom DESC10 duas vezes deixa o total negativo.",
                    tenant_id="fintech-sandbox",
                )
                _post_and_wait_terminal(
                    base_url,
                    "Ao pesquisar '%' em /products a vitrine retorna HTTP 500.",
                    tenant_id="demo-qa",
                )

                with sync_playwright() as p:
                    browser = p.chromium.launch(
                        headless=True,
                        args=["--disable-gpu", "--disable-dev-shm-usage"],
                    )
                    try:
                        page: Page = browser.new_page(
                            viewport={"width": 1440, "height": 960},
                            device_scale_factor=2,
                        )
                        console_errors: list[str] = []
                        page_errors: list[str] = []
                        http_errors: list[str] = []

                        def _on_console(msg: ConsoleMessage) -> None:
                            if msg.type == "error":
                                console_errors.append(msg.text)

                        def _on_pageerror(err: Exception) -> None:
                            page_errors.append(str(err))

                        def _on_response(resp: Response) -> None:
                            if resp.status >= 400:
                                http_errors.append(f"{resp.status} {resp.url}")

                        page.on("console", _on_console)
                        page.on("pageerror", _on_pageerror)
                        page.on("response", _on_response)

                        # 1. Capture Landing Page (/) with Hero + live Benchmark strip
                        page.goto(f"{base_url}/", wait_until="networkidle")
                        expect(
                            page.get_by_role(
                                "heading", name=re.compile(r"Transforme relatos vagos de bugs")
                            )
                        ).to_be_visible()
                        expect(
                            page.locator('svg[data-brand-logo="autotriage"]').first
                        ).to_be_visible()
                        expect(page.get_by_text("API LIVE", exact=False)).to_be_visible()
                        page.evaluate("() => document.fonts.ready")
                        page.set_viewport_size({"width": 1440, "height": 1360})
                        page.wait_for_timeout(200)
                        page.screenshot(path=str(landing_output_path), full_page=False)

                        # 2. Submit Preset 2 in /app/new and capture Investigation Room
                        page.set_viewport_size({"width": 1440, "height": 960})
                        page.goto(f"{base_url}/app/new", wait_until="networkidle")
                        expect(
                            page.locator('svg[data-brand-logo="autotriage"]').first
                        ).to_be_visible()
                        expect(page.locator('[data-testid^="preset-card-"]')).to_have_count(5)

                        page.get_by_test_id("preset-card-bug2-search-percent-500").click()
                        page.get_by_test_id("submit-investigation-btn").click()

                        expect(page).to_have_url(re.compile(r"/app/runs/REP-"))
                        expect(
                            page.get_by_text("Veredito: Bug Confirmado com Prova Reproduzível")
                        ).to_be_visible(timeout=15000)

                        # Switch to Visual Evidence tab so screenshot + diagnostic bundle shine
                        page.get_by_role("tab", name="Evidências Visuais").click()
                        expect(page.get_by_test_id("evidence-screenshot-img")).to_be_visible(
                            timeout=10000
                        )
                        page.wait_for_function(
                            "() => { const img = document.querySelector("
                            "'[data-testid=\"evidence-screenshot-img\"]');"
                            " const vid = document.querySelector('video');"
                            " const imgOk = Boolean(img && img.complete && img.naturalWidth > 100);"
                            " const vidOk = !vid || vid.readyState >= 1;"
                            " return imgOk && vidOk; }"
                        )
                        page.wait_for_timeout(300)

                        assert not console_errors, f"Erros de console: {console_errors}"
                        assert not page_errors, f"Erros de JS: {page_errors}"
                        assert not http_errors, f"Erros HTTP: {http_errors}"

                        page.screenshot(path=str(output_path), full_page=True)
                    finally:
                        browser.close()
            finally:
                _terminate_process(proc)

    return output_path, landing_output_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gera capturas reprodutíveis da SPA em docs/assets/."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Saída do preview da Sala de Investigação (padrão: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--landing-output",
        type=Path,
        default=DEFAULT_LANDING_OUTPUT_PATH,
        help=f"Saída do preview da Landing Page (padrão: {DEFAULT_LANDING_OUTPUT_PATH}).",
    )
    args = parser.parse_args(argv)
    dashboard_written, landing_written = capture_preview(args.output, args.landing_output)
    print(
        f"Preview da Sala de Investigação salvo em: {dashboard_written} "
        f"({dashboard_written.stat().st_size / 1024:.1f} KB)"
    )
    print(
        f"Preview da Landing Page salvo em: {landing_written} "
        f"({landing_written.stat().st_size / 1024:.1f} KB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
