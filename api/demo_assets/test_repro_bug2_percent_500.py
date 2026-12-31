from __future__ import annotations

import os

from playwright.sync_api import Page, expect


def test_repro_bug2_percent_search_returns_500(page: Page) -> None:
    base_url = os.environ["TARGET_APP_URL"].rstrip("/")
    page.goto(f"{base_url}/products")

    page.get_by_label("Buscar produtos").fill("%")
    with page.expect_response(lambda r: "/api/products" in r.url) as resp_info:
        page.get_by_role("button", name="Buscar").click()

    assert resp_info.value.status == 200, (
        f"Esperado HTTP 200 na busca por '%', mas a API retornou HTTP {resp_info.value.status}"
    )
    expect(page.locator("[role='alert'].alert-error")).to_have_count(0)
