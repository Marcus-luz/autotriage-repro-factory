"""Cloud Demo Mode: idempotent multi-tenant auto-seed and deterministic async runner."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from api.artifacts import collect_state_artifacts, resolve_reports_dir, resolve_scratch_dir
from api.runner import ProgressReporter, QueuedJob
from api.schemas import ReportStatus, StageEvent
from api.store import ReportStore
from orchestrator.state import (
    FactoryState,
    LLMCallMetadata,
    QAVerdict,
    ReproAttempt,
    TriageResult,
    create_initial_state,
)

DEMO_ASSETS_DIR = Path(__file__).resolve().parent / "demo_assets"
DEFAULT_CLOUD_DEMO_STEP_DELAY_SECONDS = 0.45

# Valid 1x1 PNG fallback used only if static demo PNG asset is absent on disk.
_FALLBACK_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

_BUG1_SPEC_CODE = """from __future__ import annotations

import os
from playwright.sync_api import Page, expect


def test_repro_bug1_coupon_desc10_cumulative(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/cart")

    coupon_input = page.get_by_label("Cupom de desconto")
    apply_btn = page.get_by_role("button", name="Aplicar Cupom")

    coupon_input.fill("DESC10")
    apply_btn.click()
    coupon_input.fill("DESC10")
    apply_btn.click()

    total_text = page.get_by_test_id("cart-total").inner_text()
    assert "-" not in total_text, f"Total do carrinho ficou negativo: {total_text}"
    expect(page.get_by_text("-R$ 5,00")).to_have_count(0)
"""

_BUG3_SPEC_CODE = """from __future__ import annotations

import os
from playwright.sync_api import Page, expect


def test_repro_bug3_confirm_address_noop(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/profile")

    page.get_by_label("Rua").fill("Av. Paulista")
    page.get_by_label("Número").fill("1000")
    page.get_by_role("button", name="Confirmar Endereço").click()

    expect(page.get_by_role("status")).to_contain_text("Endereço atualizado")
"""

_PIX5_SPEC_CODE = """from __future__ import annotations

import os
from playwright.sync_api import Page, expect


def test_verify_pix_payment_button_visible(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/checkout")

    pix_button = page.get_by_role("button", name="Pagar com Pix")
    expect(pix_button).to_be_visible()
    pix_button.click()
    expect(page.get_by_text("Pix Copia e Cola")).to_be_visible()
"""


def is_public_demo_mode(explicit: bool | None = None) -> bool:
    """Return True when PUBLIC_DEMO_MODE is enabled via explicit flag or env var."""
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("PUBLIC_DEMO_MODE", "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def resolve_cloud_demo_step_delay(explicit: float | None = None) -> float:
    """Resolve simulated per-stage delay for realistic async polling in Cloud Demo Mode."""
    if explicit is not None:
        return max(0.0, float(explicit))
    raw = os.environ.get("CLOUD_DEMO_STEP_DELAY_SECONDS", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    if "PYTEST_CURRENT_TEST" in os.environ:
        return 0.02
    return DEFAULT_CLOUD_DEMO_STEP_DELAY_SECONDS


def _slugify_report_id(report_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", report_id).strip("_").lower()
    return cleaned[:48].strip("_") or "demo_report"


def _load_demo_png_bytes(filename: str) -> bytes:
    asset_path = DEMO_ASSETS_DIR / filename
    if asset_path.is_file():
        return asset_path.read_bytes()
    fallback_path = DEMO_ASSETS_DIR / "bug2_percent_500.png"
    if fallback_path.is_file():
        return fallback_path.read_bytes()
    return _FALLBACK_PNG_BYTES


def _load_bug2_spec_code() -> str:
    spec_asset = DEMO_ASSETS_DIR / "test_repro_bug2_percent_500.py"
    if spec_asset.is_file():
        return spec_asset.read_text(encoding="utf-8")
    return (
        "from __future__ import annotations\n\n"
        "import os\n"
        "from playwright.sync_api import Page, expect\n\n\n"
        "def test_repro_bug2_percent_search_returns_500(page: Page) -> None:\n"
        '    base_url = os.environ["TARGET_APP_URL"].rstrip("/")\n'
        '    page.goto(f"{base_url}/products")\n'
        '    page.get_by_label("Buscar produtos").fill("%")\n'
        '    with page.expect_response(lambda r: "/api/products" in r.url) as resp_info:\n'
        '        page.get_by_role("button", name="Buscar").click()\n'
        "    assert resp_info.value.status == 200\n"
        "    expect(page.locator(\"[role='alert'].alert-error\")).to_have_count(0)\n"
    )


def _write_minimal_trace_zip(
    trace_path: Path,
    *,
    report_id: str,
    target_route: str,
    summary: str,
) -> None:
    """Write a valid lightweight ZIP archive simulating a retained Playwright trace."""
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "report_id": report_id,
        "execution_mode": "cloud_demo",
        "target_route": target_route,
        "summary": summary,
        "captured_at": datetime.now(UTC).isoformat(),
    }
    with zipfile.ZipFile(trace_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("trace.metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        zf.writestr(
            "trace.network",
            json.dumps(
                {
                    "type": "resource-snapshot",
                    "route": target_route,
                    "note": "Artefato leve deterministico do Cloud Demo Sandbox.",
                },
                ensure_ascii=False,
            )
            + "\n",
        )


def _materialize_report_artifacts(
    *,
    report_id: str,
    status: ReportStatus,
    severity: str,
    target_route: str,
    attempt_count: int,
    max_attempts: int,
    summary: str,
    qa_reason: str | None,
    test_exit_code: int | None,
    spec_code: str | None,
    png_asset_name: str | None,
    reports_dir: Path | None,
    scratch_dir: Path | None,
) -> dict[str, str]:
    """Write verified report and scratch artifacts strictly inside allowed artifact roots."""
    resolved_reports_dir = resolve_reports_dir(reports_dir)
    resolved_scratch_dir = resolve_scratch_dir(scratch_dir)
    resolved_reports_dir.mkdir(parents=True, exist_ok=True)
    resolved_scratch_dir.mkdir(parents=True, exist_ok=True)

    slug = _slugify_report_id(report_id)
    result: dict[str, str] = {}

    md_lines = [
        f"# Triage Report: {report_id}",
        "",
        f"- **Report ID:** `{report_id}`",
        f"- **Status:** `{status}`",
        f"- **Severity:** `{severity}`",
        f"- **Target Route:** `{target_route}`",
        f"- **Attempts:** `{attempt_count} / {max_attempts}`",
        "- **Execution Mode:** `cloud_demo`",
        "",
        "## Summary",
        "",
        summary,
        "",
    ]
    if qa_reason:
        md_lines.extend(
            [
                "## QA Judge Verdict (Isolated Context)",
                "",
                f"- **Decision:** `{status}`",
                f"- **Reasoning:** {qa_reason}",
                "",
            ]
        )
    md_path = resolved_reports_dir / f"{report_id}.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    result["published_report_md"] = str(md_path)

    json_payload = {
        "report_id": report_id,
        "status": status,
        "severity": severity,
        "target_route": target_route,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts,
        "test_exit_code": test_exit_code,
        "execution_mode": "cloud_demo",
        "summary": summary,
        "qa_reason": qa_reason,
    }
    json_path = resolved_reports_dir / f"{report_id}.json"
    json_path.write_text(
        json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    result["published_report_json"] = str(json_path)

    if spec_code:
        spec_path = resolved_scratch_dir / f"test_repro_{slug}_a1.py"
        spec_path.write_text(spec_code.strip() + "\n", encoding="utf-8")
        result["generated_spec_path"] = str(spec_path)

    if png_asset_name:
        run_dir = resolved_scratch_dir / "artifacts" / f"run_{slug}"
        run_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = run_dir / f"failure_{slug}.png"
        screenshot_path.write_bytes(_load_demo_png_bytes(png_asset_name))
        result["screenshot_path"] = str(screenshot_path)

        trace_path = run_dir / "trace.zip"
        _write_minimal_trace_zip(
            trace_path,
            report_id=report_id,
            target_route=target_route,
            summary=summary,
        )
        result["trace_path"] = str(trace_path)

    return result


@dataclass(frozen=True)
class _ScenarioProfile:
    kind: str
    status: ReportStatus
    severity: str
    target_route: str
    hypothesis: str
    duplicate_of_id: str | None
    repro_steps: tuple[str, ...]
    console_errors: tuple[str, ...]
    network_errors: tuple[str, ...]
    observed_behavior: str
    qa_decision: str | None
    qa_reason: str | None
    summary: str
    spec_code: str | None
    png_asset_name: str | None
    test_exit_code: int | None
    input_tokens: int
    output_tokens: int
    llm_calls: tuple[tuple[str, int, int], ...]


def _classify_demo_scenario(raw_report: str) -> _ScenarioProfile:
    lowered = raw_report.lower()

    if (
        "duplicad" in lowered
        or "issue-001" in lowered
        or ("desc10" in lowered and "checkout" in lowered)
    ):
        return _ScenarioProfile(
            kind="duplicate",
            status="DUPLICATE",
            severity="high",
            target_route="/checkout",
            hypothesis=(
                "Relato corresponde diretamente a ISSUE-001 (cupom DESC10 cumulativo no checkout)."
            ),
            duplicate_of_id="ISSUE-001",
            repro_steps=(),
            console_errors=(),
            network_errors=(),
            observed_behavior="",
            qa_decision=None,
            qa_reason=None,
            summary=(
                "Early Exit concluido sem abrir navegador: relato classificado como duplicata "
                "da issue conhecida ISSUE-001 no backlog."
            ),
            spec_code=None,
            png_asset_name=None,
            test_exit_code=None,
            input_tokens=310,
            output_tokens=75,
            llm_calls=(("triage", 310, 75),),
        )

    if "issue-002" in lowered or (
        "ordena" in lowered and ("preço" in lowered or "preco" in lowered)
    ):
        return _ScenarioProfile(
            kind="duplicate",
            status="DUPLICATE",
            severity="medium",
            target_route="/products",
            hypothesis="Relato corresponde a ISSUE-002 (ordenacao por preco no catalogo).",
            duplicate_of_id="ISSUE-002",
            repro_steps=(),
            console_errors=(),
            network_errors=(),
            observed_behavior="",
            qa_decision=None,
            qa_reason=None,
            summary=(
                "Early Exit concluido sem abrir navegador: relato classificado como duplicata "
                "da issue conhecida ISSUE-002 no backlog."
            ),
            spec_code=None,
            png_asset_name=None,
            test_exit_code=None,
            input_tokens=295,
            output_tokens=70,
            llm_calls=(("triage", 295, 70),),
        )

    is_vague = (
        "pix" in lowered
        or "sumiu" in lowered
        or "vago" in lowered
        or "estranho" in lowered
        or "lento" in lowered
        or (len(lowered.strip()) < 24 and "%" not in lowered and "500" not in lowered)
    )
    if is_vague:
        return _ScenarioProfile(
            kind="escalate",
            status="NEEDS_HUMAN_TRIAGE",
            severity="medium",
            target_route="/checkout",
            hypothesis=(
                "Verificar se o fluxo relatado apresenta falha reproduzivel ou falso positivo."
            ),
            duplicate_of_id=None,
            repro_steps=(
                "browser_navigate -> /checkout",
                "browser_snapshot -> verificar controles de pagamento",
                "browser_click -> button 'Pagar com Pix'",
            ),
            console_errors=(),
            network_errors=(),
            observed_behavior=(
                "Botao 'Pagar com Pix' visivel e funcional; codigo Pix Copia e Cola gerado "
                "com HTTP 201 sem erros de console."
            ),
            qa_decision="ESCALATE",
            qa_reason=(
                "O teste de verificacao passou com exit_code=0 em todas as tentativas ate o "
                "Hard Limit. Fluxo saudavel confirmado e escalado para evitar falso positivo."
            ),
            summary=(
                "Fluxo validado como saudavel (exit_code=0). Hard Limit 4/4 acionado e ticket "
                "escalado com seguranca para NEEDS_HUMAN_TRIAGE."
            ),
            spec_code=_PIX5_SPEC_CODE,
            png_asset_name=None,
            test_exit_code=0,
            input_tokens=4820,
            output_tokens=1180,
            llm_calls=(
                ("triage", 320, 80),
                ("repro", 1500, 360),
                ("test_writer", 1640, 440),
                ("qa_judge", 1360, 300),
            ),
        )

    if (
        "desc10" in lowered
        or "cupom" in lowered
        or "/cart" in lowered
        or "carrinho" in lowered
        or "negativo" in lowered
    ):
        return _ScenarioProfile(
            kind="bug1",
            status="CONFIRMED",
            severity="critical",
            target_route="/cart",
            hypothesis=(
                "Aplicar o cupom DESC10 repetidas vezes em /cart acumula desconto e "
                "negativa o total."
            ),
            duplicate_of_id=None,
            repro_steps=(
                "browser_navigate -> /cart",
                "browser_type -> textbox 'Cupom de desconto' = 'DESC10'",
                "browser_click -> button 'Aplicar Cupom' (2x consecutivas)",
            ),
            console_errors=(),
            network_errors=(
                "POST /api/cart/coupon => 200 (sem trava de cupom repetido, total=-5.00)",
            ),
            observed_behavior=(
                "Cupom DESC10 aplicado duas vezes consecutivas deixou o total do carrinho "
                "em -R$ 5,00."
            ),
            qa_decision="CONFIRMED",
            qa_reason=(
                "O teste falhou determinísticamente ao afirmar total nao negativo apos aplicar "
                "DESC10 duas vezes em /cart (exit_code=1) com evidencias retidas."
            ),
            summary=(
                "Bug confirmado em /cart apos 1 tentativa (exit_code=1): cupom DESC10 cumulativo "
                "permite total negativo (-R$ 5,00)."
            ),
            spec_code=_BUG1_SPEC_CODE,
            png_asset_name="bug1_coupon_desc10.png",
            test_exit_code=1,
            input_tokens=1840,
            output_tokens=490,
            llm_calls=(
                ("triage", 320, 80),
                ("repro", 510, 110),
                ("test_writer", 560, 210),
                ("qa_judge", 450, 90),
            ),
        )

    if (
        "endere" in lowered
        or "/profile" in lowered
        or "perfil" in lowered
        or "confirmar" in lowered
    ):
        return _ScenarioProfile(
            kind="bug3",
            status="CONFIRMED",
            severity="high",
            target_route="/profile",
            hypothesis=(
                "Botao 'Confirmar Endereco' em /profile nao possui handler ativo e nao "
                "persiste dados."
            ),
            duplicate_of_id=None,
            repro_steps=(
                "browser_navigate -> /profile",
                "browser_type -> textbox 'Rua' = 'Av. Paulista'",
                "browser_type -> textbox 'Número' = '1000'",
                "browser_click -> button 'Confirmar Endereço'",
            ),
            console_errors=(
                "Nenhuma requisicao PUT /api/profile disparada ao clicar em Confirmar Endereco",
            ),
            network_errors=(),
            observed_behavior=(
                "Clique em 'Confirmar Endereco' nao disparou requisicao HTTP nem exibiu "
                "confirmacao; dados permaneceram sem persistencia."
            ),
            qa_decision="CONFIRMED",
            qa_reason=(
                "O teste falhou na assercao de confirmacao de salvamento apos clicar em "
                "'Confirmar Endereco' em /profile (exit_code=1)."
            ),
            summary=(
                "Bug confirmado em /profile apos 1 tentativa (exit_code=1): botao 'Confirmar "
                "Endereco' sem handler funcional."
            ),
            spec_code=_BUG3_SPEC_CODE,
            png_asset_name="bug3_confirm_address.png",
            test_exit_code=1,
            input_tokens=1690,
            output_tokens=430,
            llm_calls=(
                ("triage", 300, 75),
                ("repro", 450, 95),
                ("test_writer", 510, 180),
                ("qa_judge", 430, 80),
            ),
        )

    # Default confirmed profile: Bug 2 ('%' -> HTTP 500 in /products)
    return _ScenarioProfile(
        kind="bug2",
        status="CONFIRMED",
        severity="high",
        target_route="/products",
        hypothesis=(
            "Pesquisar o caractere '%' no catalogo (/products) dispara erro interno HTTP 500."
        ),
        duplicate_of_id=None,
        repro_steps=(
            "browser_navigate -> /products",
            "browser_type -> textbox 'Buscar produtos' = '%'",
            "browser_click -> button 'Buscar'",
        ),
        console_errors=("Erro HTTP 500 ao buscar produtos",),
        network_errors=("GET /api/products?q=%25 => 500 Internal Server Error",),
        observed_behavior=(
            "Alerta HTTP 500 renderizado no catalogo apos pesquisar '%' (GET /api/products?q=%25)."
        ),
        qa_decision="CONFIRMED",
        qa_reason=(
            "O teste falhou determinísticamente na assercao de HTTP 200 ao buscar '%' em "
            "/products (API retornou HTTP 500), com trace.zip e screenshot retidos."
        ),
        summary=(
            "Bug confirmado em /products apos 1 tentativa (exit_code=1): busca por '%' retornou "
            "HTTP 500 Internal Server Error."
        ),
        spec_code=_load_bug2_spec_code(),
        png_asset_name="bug2_percent_500.png",
        test_exit_code=1,
        input_tokens=1730,
        output_tokens=445,
        llm_calls=(
            ("triage", 310, 75),
            ("repro", 460, 95),
            ("test_writer", 520, 190),
            ("qa_judge", 440, 85),
        ),
    )


async def seed_cloud_demo_reports(
    store: ReportStore,
    *,
    reports_dir: Path | None = None,
    scratch_dir: Path | None = None,
    target_url: str = "http://target-app-frontend:3000",
) -> int:
    """Idempotently populate 4 demo executions across all 3 workspaces when DB is empty."""
    if await store.count_reports() > 0:
        return 0

    now = datetime.now(UTC)
    clean_target = target_url.rstrip("/")

    seed_specs: list[dict[str, Any]] = [
        {
            "report_id": "REP-DEMO-2026-BUG2",
            "tenant_id": "default",
            "raw_report": (
                "Ao abrir o catálogo de produtos (/products), digitar o caractere '%' no campo "
                "'Buscar produtos' e clicar em 'Buscar', a vitrine quebra e exibe um alerta de "
                "erro HTTP 500 retornado pela API."
            ),
            "profile": _classify_demo_scenario("busca % em /products gera HTTP 500"),
            "minutes_ago": 8,
            "attempt_count": 1,
        },
        {
            "report_id": "REP-DEMO-2026-DUP1",
            "tenant_id": "default",
            "raw_report": (
                "Encontrei um problema no checkout: ao aplicar o cupom de desconto DESC10 mais de "
                "uma vez, o valor total do pedido fica negativo sem nenhuma validação."
            ),
            "profile": _classify_demo_scenario("cupom DESC10 duplicado no checkout"),
            "minutes_ago": 18,
            "attempt_count": 0,
        },
        {
            "report_id": "REP-DEMO-2026-BUG1",
            "tenant_id": "fintech-sandbox",
            "raw_report": (
                "Na página do carrinho (/cart), o item inicial custa R$ 15,00. Quando digito o "
                "cupom DESC10 e clico em 'Aplicar Cupom' duas vezes seguidas, o sistema aceita "
                "o mesmo cupom repetidamente e o total cai para -R$ 5,00."
            ),
            "profile": _classify_demo_scenario("cupom DESC10 em /cart total negativo"),
            "minutes_ago": 29,
            "attempt_count": 1,
        },
        {
            "report_id": "REP-DEMO-2026-PIX5",
            "tenant_id": "demo-qa",
            "raw_report": (
                "Fui finalizar minha compra em /checkout e o botão de pagar com Pix simplesmente "
                "sumiu da tela! Não consigo gerar o código Pix Copia e Cola."
            ),
            "profile": _classify_demo_scenario("botão de pagar com Pix sumiu em /checkout"),
            "minutes_ago": 42,
            "attempt_count": 4,
        },
    ]

    inserted_count = 0
    for item in seed_specs:
        report_id: str = item["report_id"]
        tenant_id: str = item["tenant_id"]
        raw_report: str = item["raw_report"]
        profile: _ScenarioProfile = item["profile"]
        attempt_count: int = item["attempt_count"]
        base_dt = now - timedelta(minutes=int(item["minutes_ago"]))
        created_iso = base_dt.isoformat()

        triage = TriageResult(
            is_duplicate=(profile.status == "DUPLICATE"),
            duplicate_of_id=profile.duplicate_of_id,
            severity=profile.severity,  # type: ignore[arg-type]
            target_route=profile.target_route,
            hypothesis=profile.hypothesis,
        )

        attempts: list[ReproAttempt] = []
        if profile.status == "CONFIRMED":
            attempts = [
                ReproAttempt(
                    attempt_number=1,
                    reproduced=True,
                    steps_executed=list(profile.repro_steps),
                    console_errors=list(profile.console_errors),
                    network_errors=list(profile.network_errors),
                    observed_behavior=profile.observed_behavior,
                    final_url=f"{clean_target}{profile.target_route}",
                )
            ]
        elif profile.status == "NEEDS_HUMAN_TRIAGE":
            attempts = [
                ReproAttempt(
                    attempt_number=idx,
                    reproduced=False,
                    steps_executed=list(profile.repro_steps),
                    observed_behavior=profile.observed_behavior,
                    final_url=f"{clean_target}{profile.target_route}",
                )
                for idx in range(1, attempt_count + 1)
            ]

        qa_verdict = (
            QAVerdict(
                decision=profile.qa_decision,  # type: ignore[arg-type]
                reason=profile.qa_reason or profile.summary,
            )
            if profile.qa_decision
            else None
        )

        artifact_paths = _materialize_report_artifacts(
            report_id=report_id,
            status=profile.status,
            severity=profile.severity,
            target_route=profile.target_route,
            attempt_count=attempt_count,
            max_attempts=4,
            summary=profile.summary,
            qa_reason=profile.qa_reason,
            test_exit_code=profile.test_exit_code,
            spec_code=profile.spec_code,
            png_asset_name=profile.png_asset_name,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )
        artifacts, artifact_map = collect_state_artifacts(
            report_id,
            artifact_paths,
            reports_dir=reports_dir,
            scratch_dir=scratch_dir,
        )

        if profile.status == "DUPLICATE":
            stage_history = [
                StageEvent(
                    status="QUEUED",
                    stage="queued",
                    message="Relato recebido e aguardando slot no executor da fábrica.",
                    attempt=0,
                    timestamp=created_iso,
                ),
                StageEvent(
                    status="TRIAGING",
                    stage="triage",
                    message=(
                        "Triage Agent consultando backlog via FastMCP (search_existing_issues)."
                    ),
                    attempt=0,
                    timestamp=(base_dt + timedelta(seconds=1)).isoformat(),
                ),
                StageEvent(
                    status="DUPLICATE",
                    stage="verdict",
                    message=(
                        f"Early Exit concluído: relato duplicado ({profile.duplicate_of_id}) "
                        "sem abrir navegador."
                    ),
                    attempt=0,
                    timestamp=(base_dt + timedelta(seconds=2)).isoformat(),
                ),
            ]
            updated_iso = (base_dt + timedelta(seconds=2)).isoformat()
        else:
            stage_history = [
                StageEvent(
                    status="QUEUED",
                    stage="queued",
                    message="Relato recebido e aguardando slot no executor da fábrica.",
                    attempt=0,
                    timestamp=created_iso,
                ),
                StageEvent(
                    status="TRIAGING",
                    stage="triage",
                    message="Triage Agent classificando severidade e consultando backlog FastMCP.",
                    attempt=0,
                    timestamp=(base_dt + timedelta(seconds=1)).isoformat(),
                ),
                StageEvent(
                    status="REPRODUCING",
                    stage="repro",
                    message=(
                        f"Repro Agent explorando {profile.target_route} "
                        "via Accessibility Snapshots."
                    ),
                    attempt=1,
                    timestamp=(base_dt + timedelta(seconds=2)).isoformat(),
                ),
                StageEvent(
                    status="WRITING_TEST",
                    stage="test_writer",
                    message=(
                        "Test Writer Agent gravou e executou spec descartável em e2e/.scratch/."
                    ),
                    attempt=attempt_count,
                    timestamp=(base_dt + timedelta(seconds=3)).isoformat(),
                ),
                StageEvent(
                    status="JUDGING",
                    stage="qa_judge",
                    message="Independent QA Judge auditando evidências em contexto isolado.",
                    attempt=attempt_count,
                    timestamp=(base_dt + timedelta(seconds=4)).isoformat(),
                ),
                StageEvent(
                    status=profile.status,
                    stage="verdict",
                    message=profile.summary,
                    attempt=attempt_count,
                    timestamp=(base_dt + timedelta(seconds=5)).isoformat(),
                ),
            ]
            updated_iso = (base_dt + timedelta(seconds=5)).isoformat()

        was_inserted = await store.insert_seeded_report(
            report_id=report_id,
            tenant_id=tenant_id,
            raw_report=raw_report,
            target_url=clean_target,
            status=profile.status,
            current_stage="verdict",
            attempt_count=attempt_count,
            max_attempts=4,
            triage=triage,
            attempts=attempts,
            qa_verdict=qa_verdict,
            stage_history=stage_history,
            input_tokens=profile.input_tokens,
            output_tokens=profile.output_tokens,
            total_tokens=profile.input_tokens + profile.output_tokens,
            llm_calls_count=len(profile.llm_calls),
            test_exit_code=profile.test_exit_code,
            artifacts=artifacts,
            artifact_map=artifact_map,
            created_at=created_iso,
            updated_at=updated_iso,
        )
        if was_inserted:
            inserted_count += 1

    return inserted_count


class CloudDemoFactoryRunner:
    """Deterministic async runner for PUBLIC_DEMO_MODE without Chromium or external LLM calls."""

    def __init__(
        self,
        *,
        reports_dir: Path | None = None,
        scratch_dir: Path | None = None,
        step_delay_seconds: float | None = None,
    ) -> None:
        self._reports_dir = reports_dir
        self._scratch_dir = scratch_dir
        self._step_delay_seconds = step_delay_seconds

    async def __call__(
        self,
        job: QueuedJob,
        reporter: ProgressReporter,
    ) -> FactoryState:
        delay = resolve_cloud_demo_step_delay(self._step_delay_seconds)
        profile = _classify_demo_scenario(job.raw_report)
        state = create_initial_state(
            report_id=job.report_id,
            raw_report=job.raw_report,
            target_url=job.target_url,
            max_attempts=job.max_attempts,
        )

        # Stage 1: Triage
        await reporter.report_stage(
            status="TRIAGING",
            stage="triage",
            message="Triage Agent consultando backlog via FastMCP (execução determinística).",
            state=state,
        )
        if delay > 0:
            await asyncio.sleep(delay)

        state["triage"] = TriageResult(
            is_duplicate=(profile.status == "DUPLICATE"),
            duplicate_of_id=profile.duplicate_of_id,
            severity=profile.severity,  # type: ignore[arg-type]
            target_route=profile.target_route,
            hypothesis=profile.hypothesis,
        )

        # Early Exit on duplicates (zero browser sessions)
        if profile.status == "DUPLICATE":
            paths = _materialize_report_artifacts(
                report_id=job.report_id,
                status="DUPLICATE",
                severity=profile.severity,
                target_route=profile.target_route,
                attempt_count=0,
                max_attempts=job.max_attempts,
                summary=profile.summary,
                qa_reason=None,
                test_exit_code=None,
                spec_code=None,
                png_asset_name=None,
                reports_dir=self._reports_dir,
                scratch_dir=self._scratch_dir,
            )
            state["published_report_md"] = paths.get("published_report_md")
            state["published_report_json"] = paths.get("published_report_json")
            state["attempt_count"] = 0
            state["input_tokens"] = profile.input_tokens
            state["output_tokens"] = profile.output_tokens
            state["total_tokens"] = profile.input_tokens + profile.output_tokens
            state["llm_calls"] = [
                LLMCallMetadata(
                    agent=agent_name,
                    provider="cloud-demo",
                    model="deterministic-simulator",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=in_tok + out_tok,
                )
                for agent_name, in_tok, out_tok in profile.llm_calls
            ]
            state["final_status"] = "DUPLICATE"
            return state

        # Stage 2: Reproduction
        await reporter.report_stage(
            status="REPRODUCING",
            stage="repro",
            message=(
                f"Repro Agent explorando {profile.target_route} via Accessibility Snapshots "
                "(Cloud Demo Sandbox)."
            ),
            state=state,
            attempt_count=1,
        )
        if delay > 0:
            await asyncio.sleep(delay)

        attempt_count = job.max_attempts if profile.status == "NEEDS_HUMAN_TRIAGE" else 1
        state["attempt_count"] = attempt_count
        if profile.status == "NEEDS_HUMAN_TRIAGE":
            state["attempts"] = [
                ReproAttempt(
                    attempt_number=idx,
                    reproduced=False,
                    steps_executed=list(profile.repro_steps),
                    observed_behavior=profile.observed_behavior,
                    final_url=f"{job.target_url.rstrip('/')}{profile.target_route}",
                )
                for idx in range(1, attempt_count + 1)
            ]
        else:
            state["attempts"] = [
                ReproAttempt(
                    attempt_number=1,
                    reproduced=True,
                    steps_executed=list(profile.repro_steps),
                    console_errors=list(profile.console_errors),
                    network_errors=list(profile.network_errors),
                    observed_behavior=profile.observed_behavior,
                    final_url=f"{job.target_url.rstrip('/')}{profile.target_route}",
                )
            ]

        # Stage 3: Test Writer
        paths = _materialize_report_artifacts(
            report_id=job.report_id,
            status=profile.status,
            severity=profile.severity,
            target_route=profile.target_route,
            attempt_count=attempt_count,
            max_attempts=job.max_attempts,
            summary=profile.summary,
            qa_reason=profile.qa_reason,
            test_exit_code=profile.test_exit_code,
            spec_code=profile.spec_code,
            png_asset_name=profile.png_asset_name,
            reports_dir=self._reports_dir,
            scratch_dir=self._scratch_dir,
        )
        state["generated_spec_path"] = paths.get("generated_spec_path")
        state["screenshot_path"] = paths.get("screenshot_path")
        state["trace_path"] = paths.get("trace_path")
        state["published_report_md"] = paths.get("published_report_md")
        state["published_report_json"] = paths.get("published_report_json")
        state["test_exit_code"] = profile.test_exit_code

        await reporter.report_stage(
            status="WRITING_TEST",
            stage="test_writer",
            message=(
                f"Test Writer Agent gravou e validou spec descartável em e2e/.scratch/ "
                f"(tentativa {attempt_count}/{job.max_attempts})."
            ),
            state=state,
            attempt_count=attempt_count,
        )
        if delay > 0:
            await asyncio.sleep(delay)

        # Stage 4: Independent QA Judge
        await reporter.report_stage(
            status="JUDGING",
            stage="qa_judge",
            message=(
                "Independent QA Judge auditando raw_report, código .py e logs em contexto isolado."
            ),
            state=state,
            attempt_count=attempt_count,
        )
        if delay > 0:
            await asyncio.sleep(delay)

        state["qa_verdict"] = QAVerdict(
            decision=profile.qa_decision or "CONFIRMED",  # type: ignore[arg-type]
            reason=profile.qa_reason or profile.summary,
        )
        state["input_tokens"] = profile.input_tokens
        state["output_tokens"] = profile.output_tokens
        state["total_tokens"] = profile.input_tokens + profile.output_tokens
        state["llm_calls"] = [
            LLMCallMetadata(
                agent=agent_name,
                provider="cloud-demo",
                model="deterministic-simulator",
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
            )
            for agent_name, in_tok, out_tok in profile.llm_calls
        ]
        state["final_status"] = profile.status
        return state
