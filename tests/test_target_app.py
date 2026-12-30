"""Deterministic verification tests for Phase 1 target-app (Mini E-Commerce)."""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path
from types import ModuleType
from urllib.request import urlopen

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "target-app" / "backend"
FRONTEND_DIR = REPO_ROOT / "target-app" / "frontend"


def _load_module(name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, file_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def target_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, ModuleType]:
    db_file = tmp_path / "test_ecommerce.db"
    monkeypatch.setenv("TARGET_APP_DB_PATH", str(db_file))

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    reset_seed = _load_module("target_app_reset_seed", BACKEND_DIR / "reset_seed.py")
    reset_seed.reset_database(db_file)

    backend_main = _load_module("target_app_backend_main", BACKEND_DIR / "main.py")
    client = TestClient(backend_main.app)
    return client, reset_seed


def test_health_and_clean_seed_state(target_env: tuple[TestClient, ModuleType]) -> None:
    client, reset_seed = target_env

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    products = client.get("/api/products")
    assert products.status_code == 200
    assert len(products.json()) == 6

    cart = client.get("/api/cart").json()
    assert len(cart["items"]) == 1
    assert cart["subtotal"] == 15.0
    assert cart["discount_total"] == 0.0
    assert cart["total"] == 15.0

    # Mutate cart then verify reset_seed restores clean state idempotently
    client.post("/api/cart/coupon", json={"code": "DESC10"})
    reset_seed.reset_database()
    restored = client.get("/api/cart").json()
    assert restored["applied_coupons"] == []
    assert restored["total"] == 15.0


def test_seeded_bug_1_coupon_desc10_allows_negative_total(
    target_env: tuple[TestClient, ModuleType],
) -> None:
    client, _ = target_env

    invalid = client.post("/api/cart/coupon", json={"code": "INVALIDO"})
    assert invalid.status_code == 400

    first = client.post("/api/cart/coupon", json={"code": "DESC10"})
    assert first.status_code == 200
    assert first.json()["total"] == 5.0

    second = client.post("/api/cart/coupon", json={"code": "desc10"})
    assert second.status_code == 200
    body = second.json()
    assert len(body["applied_coupons"]) == 2
    assert body["discount_total"] == 20.0
    assert body["total"] == -5.0


def test_seeded_bug_2_catalog_search_returns_500_on_special_chars(
    target_env: tuple[TestClient, ModuleType],
) -> None:
    client, _ = target_env

    ok_resp = client.get("/api/products", params={"q": "Cabo"})
    assert ok_resp.status_code == 200
    assert len(ok_resp.json()) == 1
    assert "Cabo USB-C" in ok_resp.json()[0]["name"]

    percent_resp = client.get("/api/products", params={"q": "%"})
    assert percent_resp.status_code == 500

    quote_resp = client.get("/api/products", params={"q": "'"})
    assert quote_resp.status_code == 500

    mixed_resp = client.get("/api/products", params={"q": "Cabo' OR 1=1"})
    assert mixed_resp.status_code == 500


def test_seeded_bug_3_profile_confirm_button_has_no_ui_handler(
    target_env: tuple[TestClient, ModuleType],
) -> None:
    client, _ = target_env

    # Backend endpoint works when called directly, confirming Bug 3 is in the UI event layer.
    profile = client.get("/api/profile")
    assert profile.status_code == 200
    assert profile.json()["full_name"] == "Ana Silva"

    updated = client.put(
        "/api/profile/address",
        json={
            "street": "Av. Paulista",
            "number": "1000",
            "city": "São Paulo",
            "state": "SP",
            "zip_code": "01310-100",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["street"] == "Av. Paulista"

    # Frontend renders "Confirmar Endereço" as type="button" without any click/submit binding.
    app_js = (FRONTEND_DIR / "app.js").read_text(encoding="utf-8")
    assert 'id="confirm-address-btn"' in app_js
    assert "Confirmar Endereço" in app_js
    assert 'type="button" id="confirm-address-btn"' in app_js
    assert 'confirm-address-btn").addEventListener' not in app_js
    assert 'address-form").addEventListener' not in app_js
    assert "/api/profile/address" not in app_js


def test_scenario_5_pix_checkout_healthy_flow(
    target_env: tuple[TestClient, ModuleType],
) -> None:
    client, _ = target_env

    response = client.post("/api/checkout", json={"payment_method": "pix"})
    assert response.status_code == 201
    order = response.json()
    assert order["payment_method"] == "pix"
    assert order["status"] == "confirmed"
    assert order["total"] == 15.0
    assert order["pix_code"] is not None
    assert "BR.GOV.BCB.PIX" in order["pix_code"]

    # Cart should be cleared after checkout
    cart_after = client.get("/api/cart").json()
    assert cart_after["items"] == []
    assert cart_after["applied_coupons"] == []


def test_frontend_spa_server_serves_routes_and_config() -> None:
    os.environ["TARGET_APP_FRONTEND_QUIET"] = "1"
    serve_mod = _load_module("target_app_frontend_serve", FRONTEND_DIR / "serve.py")
    server = serve_mod.create_server(host="127.0.0.1", port=0, api_url="http://localhost:8001")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        for route in ["/", "/products", "/cart", "/profile", "/checkout"]:
            with urlopen(f"http://127.0.0.1:{port}{route}", timeout=5) as resp:
                assert resp.status == 200
                html = resp.read().decode("utf-8")
                assert "AutoTriage Store" in html

        with urlopen(f"http://127.0.0.1:{port}/config.js", timeout=5) as resp:
            assert resp.status == 200
            js = resp.read().decode("utf-8")
            assert 'window.__TARGET_APP_API_URL__ = "http://localhost:8001";' in js

        with urlopen(f"http://127.0.0.1:{port}/favicon.ico", timeout=5) as resp:
            assert resp.status == 204
            assert resp.read() == b""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
