"""Canonical PDD demo scenarios exposed by GET /api/v1/presets (Phase 5)."""

from __future__ import annotations

from api.schemas import PresetScenario

PRESET_SCENARIOS: tuple[PresetScenario, ...] = (
    PresetScenario(
        id="bug1-coupon-desc10",
        title="Bug 1 — Cupom DESC10 cumulativo",
        short_description=(
            "Aplicar o cupom DESC10 repetidas vezes no carrinho acumula descontos e "
            "deixa o total negativo (-R$ 5,00)."
        ),
        target_route="/cart",
        raw_report=(
            "Na página do carrinho (/cart), o item inicial custa R$ 15,00. Quando digito o "
            "cupom DESC10 e clico em 'Aplicar Cupom' duas vezes seguidas, o sistema aceita "
            "o mesmo cupom repetidamente sem bloquear e o total cai para -R$ 5,00."
        ),
        expected_status="CONFIRMED",
        expected_behavior=(
            "Reproduz desconto cumulativo indevido em /cart com teste E2E falhando ao exigir "
            "total não-negativo (nota: no backlog padrão, ISSUE-001 já mapeia DESC10 em /checkout)."
        ),
    ),
    PresetScenario(
        id="bug2-search-percent-500",
        title="Bug 2 — Busca com '%' gera HTTP 500",
        short_description=(
            "Pesquisar caracteres especiais como '%' no catálogo de produtos dispara "
            "erro interno HTTP 500 no back-end."
        ),
        target_route="/products",
        raw_report=(
            "Ao abrir o catálogo de produtos (/products), digitar o caractere '%' no campo "
            "'Buscar produtos' e clicar em 'Buscar', a vitrine quebra e exibe um alerta de "
            "erro HTTP 500 retornado pela API."
        ),
        expected_status="CONFIRMED",
        expected_behavior=(
            "Reproduz o erro HTTP 500 na rota /products via snapshot de acessibilidade, gera "
            "teste Playwright falhando no sandbox e recebe veredito CONFIRMED do QA Judge."
        ),
    ),
    PresetScenario(
        id="bug3-confirm-address-noop",
        title="Bug 3 — Botão 'Confirmar Endereço' sem handler",
        short_description=(
            "No perfil do usuário, clicar em 'Confirmar Endereço' após editar rua/número "
            "não dispara requisição nem salva alterações."
        ),
        target_route="/profile",
        raw_report=(
            "Na tela de Perfil do Usuário (/profile), altero os campos 'Rua' para 'Av. Paulista' "
            "e 'Número' para '1000' e clico no botão 'Confirmar Endereço', mas absolutamente "
            "nada acontece: nenhuma mensagem de confirmação aparece e o endereço não é salvo."
        ),
        expected_status="CONFIRMED",
        expected_behavior=(
            "Comprova ausência de evento/persistência ao clicar em 'Confirmar Endereço' em "
            "/profile, gerando spec E2E reproduzível auditado como CONFIRMED."
        ),
    ),
    PresetScenario(
        id="scenario4-duplicate-coupon",
        title="Cenário 4 — Ticket Duplicado (Early Exit)",
        short_description=(
            "Novo relato sobre total negativo com cupom no checkout já cadastrado como "
            "ISSUE-001 no backlog."
        ),
        target_route="/checkout",
        raw_report=(
            "Encontrei um problema no checkout: ao aplicar o cupom de desconto DESC10 mais de "
            "uma vez, o valor total do pedido fica negativo sem nenhuma validação."
        ),
        expected_status="DUPLICATE",
        expected_behavior=(
            "Triage Agent identifica duplicata de ISSUE-001 via FastMCP e encerra imediatamente "
            "como DUPLICATE (Early Exit com zero abertura de navegador)."
        ),
    ),
    PresetScenario(
        id="scenario5-false-pix-report",
        title="Cenário 5 — Relato Falso do Pix",
        short_description=(
            "Usuário alega que o botão de pagamento via Pix sumiu no checkout, mas o fluxo "
            "de Pix está 100% funcional."
        ),
        target_route="/checkout",
        raw_report=(
            "Fui finalizar minha compra em /checkout e o botão de pagar com Pix simplesmente "
            "sumiu da tela! Não consigo gerar o código Pix Copia e Cola de jeito nenhum."
        ),
        expected_status="NEEDS_HUMAN_TRIAGE",
        expected_behavior=(
            "Fábrica verifica que o pagamento Pix funciona normalmente, recusa alucinar falha "
            "falsa e escala com segurança para NEEDS_HUMAN_TRIAGE (ESCALATE ou Hard Limit 4/4)."
        ),
    ),
)


def list_presets() -> list[PresetScenario]:
    """Return a copy of the 5 canonical PDD preset scenarios."""
    return [preset.model_copy(deep=True) for preset in PRESET_SCENARIOS]
