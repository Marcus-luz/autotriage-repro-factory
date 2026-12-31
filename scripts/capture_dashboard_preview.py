"""Reproducible Playwright script to capture docs/assets/dashboard-preview.png (Phase 6).

Spins up the real FastAPI + Dashboard application on a free localhost port backed by an
isolated temporary directory and deterministic simulated executions (zero LLM quota),
renders an authentic Mini E-Commerce HTTP 500 failure screenshot as an evidence artifact,
and captures a high-DPI full-page screenshot of the Dashboard in a CONFIRMED state with
all three terminal verdicts visible in Recent History.

Usage:
    uv run python scripts/capture_dashboard_preview.py
"""

from __future__ import annotations

import argparse
import json
import os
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


def _render_target_app_failure_png(output_path: Path) -> None:
    """Render an authentic Mini E-Commerce /products HTTP 500 failure screenshot."""
    css_text = TARGET_APP_CSS_PATH.read_text(encoding="utf-8")
    html = f"""<!doctype html>
<html lang="pt-BR">
  <head>
    <meta charset="UTF-8" />
    <title>AutoTriage Store — Catálogo de Produtos</title>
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
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-gpu"])
        try:
            page = browser.new_page(viewport={"width": 960, "height": 440}, device_scale_factor=2)
            page.set_content(html, wait_until="load")
            page.screenshot(path=str(output_path), full_page=False)
        finally:
            browser.close()


def _write_confirmed_artifacts(
    *,
    report_id: str,
    reports_dir: Path,
    scratch_dir: Path,
    failure_png_source: Path,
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
    video_path.write_bytes(b"\x1a\x45\xdf\xa3playwright-sandbox-video-preview" * 128)

    md_content = (
        f"# Triage Report — {report_id}\n\n"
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
    """ASGI app factory launched by uvicorn for deterministic Dashboard screenshot capture."""
    reports_dir = Path(os.environ["TRIAGE_REPORTS_DIR"]).resolve()
    scratch_dir = Path(os.environ["E2E_SCRATCH_DIR"]).resolve()
    db_path = Path(os.environ["FACTORY_DB_PATH"]).resolve()
    failure_png_source = Path(os.environ["PREVIEW_FAILURE_PNG_PATH"]).resolve()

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

        # Default: Bug 2 — '%' HTTP 500 -> CONFIRMED with rich artifacts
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


def _post_and_wait_terminal(base_url: str, raw_report: str) -> dict[str, Any]:
    payload = json.dumps({"raw_report": raw_report}).encode("utf-8")
    req = Request(
        f"{base_url}/api/v1/reports",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=5) as resp:
        created = json.loads(resp.read().decode("utf-8"))
    report_id = created["report_id"]

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        with urlopen(f"{base_url}/api/v1/reports/{report_id}", timeout=5) as resp:
            detail = json.loads(resp.read().decode("utf-8"))
        if detail.get("is_terminal"):
            return dict(detail)
        time.sleep(0.05)
    raise TimeoutError(f"Relatório {report_id} não concluiu a tempo.")


def capture_preview(output_path: Path = DEFAULT_OUTPUT_PATH) -> Path:
    """Capture a crisp, portfolio-ready PNG preview of the Observability Dashboard."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="autotriage_preview_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        failure_png = tmp_root / "target_app_bug2_500.png"
        _render_target_app_failure_png(failure_png)

        port = _find_free_port()
        base_url = f"http://{SERVER_HOST}:{port}"
        log_path = tmp_root / "preview_server.log"

        env = os.environ.copy()
        env["FACTORY_DB_PATH"] = str(tmp_root / "preview.db")
        env["TRIAGE_REPORTS_DIR"] = str(tmp_root / "reports")
        env["E2E_SCRATCH_DIR"] = str(tmp_root / "scratch")
        env["TARGET_APP_URL"] = "http://127.0.0.1:3000"
        env["PREVIEW_FAILURE_PNG_PATH"] = str(failure_png)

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

                # Seed 2 contrasting terminal outcomes in Recent History first
                _post_and_wait_terminal(
                    base_url,
                    "Fui pagar com Pix em /checkout e o botão sumiu da tela.",
                )
                _post_and_wait_terminal(
                    base_url,
                    "No checkout, aplicar o cupom DESC10 duas vezes deixa o total negativo.",
                )

                # Open Dashboard in Chromium, trigger Preset 2 live, and capture full page
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True, args=["--disable-gpu"])
                    try:
                        page: Page = browser.new_page(
                            viewport={"width": 1440, "height": 960},
                            device_scale_factor=1.5,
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

                        page.goto(f"{base_url}/?poll_ms=150", wait_until="networkidle")
                        expect(page.locator("#health-status")).to_have_text("ONLINE")
                        expect(page.locator(".preset-card")).to_have_count(5)

                        preset2 = page.locator(
                            '.preset-card[data-preset-id="bug2-search-percent-500"]'
                        )
                        preset2.click()
                        page.get_by_role("button", name="Enviar para a Fábrica").click()

                        expect(page.locator("#current-status-badge")).to_have_text(
                            "CONFIRMED",
                            timeout=10000,
                        )
                        expect(page.locator("#history-list .history-btn")).to_have_count(3)
                        expect(page.locator("#code-test-spec")).to_contain_text(
                            "def test_bug2_percent_search_should_not_return_http_500"
                        )
                        expect(page.locator("#code-report-md")).to_contain_text("# Triage Report")
                        expect(page.locator("#evidence-screenshot")).to_be_visible()
                        page.wait_for_function(
                            "() => { const img = document.getElementById('evidence-screenshot');"
                            " return Boolean(img && img.complete && img.naturalWidth > 100); }"
                        )

                        assert not console_errors, f"Erros de console: {console_errors}"
                        assert not page_errors, f"Erros de JS: {page_errors}"
                        assert not http_errors, f"Erros HTTP: {http_errors}"

                        page.screenshot(path=str(output_path), full_page=True)
                    finally:
                        browser.close()
            finally:
                _terminate_process(proc)

    return output_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gera a captura reprodutível do Dashboard em docs/assets/dashboard-preview.png."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Caminho de saída do PNG (padrão: {DEFAULT_OUTPUT_PATH}).",
    )
    args = parser.parse_args(argv)
    written = capture_preview(args.output)
    size_kb = written.stat().st_size / 1024
    print(f"Preview do Dashboard salvo em: {written} ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
