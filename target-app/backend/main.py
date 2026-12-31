"""FastAPI backend for the Mini E-Commerce target application (Phase 1)."""

from __future__ import annotations

import os
import sqlite3
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import get_connection, get_db_path  # noqa: E402
from models import (  # noqa: E402
    AddressUpdateRequest,
    AppliedCoupon,
    CartItemCreate,
    CartItemResponse,
    CartSummary,
    CheckoutRequest,
    CouponApplyRequest,
    OrderResponse,
    Product,
    UserProfileResponse,
)
from reset_seed import reset_database  # noqa: E402

VALID_COUPON_CODE = "DESC10"
COUPON_DISCOUNT_AMOUNT = 10.00


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Ensure the SQLite database exists and is seeded on first startup."""
    if not get_db_path().exists():
        reset_database()
    yield


app = FastAPI(
    title="AutoTriage Target Mini E-Commerce API",
    version="0.1.0",
    lifespan=lifespan,
)


def _get_cors_origins() -> list[str]:
    origins = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    extra = os.environ.get("TARGET_APP_CORS_ORIGINS", "")
    for raw_origin in extra.split(","):
        origin = raw_origin.strip()
        if origin and origin not in origins:
            origins.append(origin)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _build_cart_summary(conn: sqlite3.Connection) -> CartSummary:
    item_rows = conn.execute(
        """
        SELECT
            ci.id,
            ci.product_id,
            p.name,
            p.price AS unit_price,
            ci.quantity
        FROM cart_items ci
        JOIN products p ON p.id = ci.product_id
        ORDER BY ci.id ASC
        """
    ).fetchall()

    items: list[CartItemResponse] = []
    subtotal = 0.0
    for row in item_rows:
        line_total = round(float(row["unit_price"]) * int(row["quantity"]), 2)
        subtotal = round(subtotal + line_total, 2)
        items.append(
            CartItemResponse(
                id=int(row["id"]),
                product_id=int(row["product_id"]),
                name=str(row["name"]),
                unit_price=float(row["unit_price"]),
                quantity=int(row["quantity"]),
                line_total=line_total,
            )
        )

    coupon_rows = conn.execute(
        """
        SELECT id, code, discount_amount, applied_at
        FROM applied_coupons
        ORDER BY id ASC
        """
    ).fetchall()

    applied_coupons = [
        AppliedCoupon(
            id=int(row["id"]),
            code=str(row["code"]),
            discount_amount=float(row["discount_amount"]),
            applied_at=str(row["applied_at"]),
        )
        for row in coupon_rows
    ]
    discount_total = round(sum(c.discount_amount for c in applied_coupons), 2)

    # SEEDED BUG 1 (Lógico): não bloqueia total negativo ao subtrair cupons cumulativos.
    total = round(subtotal - discount_total, 2)

    return CartSummary(
        items=items,
        applied_coupons=applied_coupons,
        subtotal=subtotal,
        discount_total=discount_total,
        total=total,
    )


def _generate_pix_code(order_id: int, total: float) -> str:
    amount_str = f"{max(total, 0.0):.2f}"
    return (
        "00020126580014BR.GOV.BCB.PIX"
        f"0136autotriage-store-order-{order_id:04d}"
        f"520400005303986540{len(amount_str)}{amount_str}"
        "5802BR5916AutoTriage Store6009SAO PAULO62070503***6304A1B2"
    )


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/reset")
def reset_target_state() -> dict[str, str]:
    """Reset and re-seed the target-app SQLite state deterministically (sandbox internal use)."""
    reset_database()
    return {"status": "reset"}


@app.get("/api/products", response_model=list[Product])
def list_products(
    q: str | None = Query(default=None, description="Termo de busca por nome ou categoria"),
    sort: Literal["default", "price_asc", "price_desc"] = Query(default="default"),
) -> list[Product]:
    # SEEDED BUG 2 (Back-end HTTP 500): caracteres especiais '%' ou "'" quebram a busca.
    if q is not None and ("%" in q or "'" in q):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Internal Server Error: falha ao processar filtro de busca "
                "com caracteres especiais no banco de dados."
            ),
        )

    order_clause = {
        "default": "id ASC",
        "price_asc": "price ASC, id ASC",
        "price_desc": "price DESC, id ASC",
    }[sort]

    conn = get_connection()
    try:
        if q and q.strip():
            like_term = f"%{q.strip()}%"
            rows = conn.execute(
                f"""
                SELECT id, name, description, category, price, stock
                FROM products
                WHERE name LIKE ? OR description LIKE ? OR category LIKE ?
                ORDER BY {order_clause}
                """,
                (like_term, like_term, like_term),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT id, name, description, category, price, stock
                FROM products
                ORDER BY {order_clause}
                """
            ).fetchall()
    finally:
        conn.close()

    return [Product(**dict(row)) for row in rows]


@app.get("/api/cart", response_model=CartSummary)
def get_cart() -> CartSummary:
    conn = get_connection()
    try:
        return _build_cart_summary(conn)
    finally:
        conn.close()


@app.post("/api/cart/items", response_model=CartSummary, status_code=status.HTTP_201_CREATED)
def add_cart_item(payload: CartItemCreate) -> CartSummary:
    conn = get_connection()
    try:
        product = conn.execute(
            "SELECT id FROM products WHERE id = ?",
            (payload.product_id,),
        ).fetchone()
        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Produto não encontrado.",
            )

        existing = conn.execute(
            "SELECT id, quantity FROM cart_items WHERE product_id = ?",
            (payload.product_id,),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE cart_items SET quantity = ? WHERE id = ?",
                (int(existing["quantity"]) + payload.quantity, int(existing["id"])),
            )
        else:
            conn.execute(
                "INSERT INTO cart_items (product_id, quantity) VALUES (?, ?)",
                (payload.product_id, payload.quantity),
            )
        conn.commit()
        return _build_cart_summary(conn)
    finally:
        conn.close()


@app.delete("/api/cart/items/{item_id}", response_model=CartSummary)
def remove_cart_item(item_id: int) -> CartSummary:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM cart_items WHERE id = ?", (item_id,))
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item não encontrado no carrinho.",
            )
        conn.commit()
        return _build_cart_summary(conn)
    finally:
        conn.close()


@app.post("/api/cart/coupon", response_model=CartSummary)
def apply_coupon(payload: CouponApplyRequest) -> CartSummary:
    normalized_code = payload.code.strip().upper()
    if normalized_code != VALID_COUPON_CODE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cupom inválido.",
        )

    conn = get_connection()
    try:
        # SEEDED BUG 1 (Lógico): permite aplicar DESC10 repetidas vezes sem bloqueio,
        # acumulando descontos e deixando o valor total negativo sem erro.
        now_iso = datetime.now(UTC).isoformat()
        conn.execute(
            """
            INSERT INTO applied_coupons (code, discount_amount, applied_at)
            VALUES (?, ?, ?)
            """,
            (normalized_code, COUPON_DISCOUNT_AMOUNT, now_iso),
        )
        conn.commit()
        return _build_cart_summary(conn)
    finally:
        conn.close()


@app.get("/api/profile", response_model=UserProfileResponse)
def get_profile() -> UserProfileResponse:
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT full_name, email, street, number, city, state, zip_code
            FROM user_profile
            WHERE id = 1
            """
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Perfil de usuário não encontrado.",
        )
    return UserProfileResponse(**dict(row))


@app.put("/api/profile/address", response_model=UserProfileResponse)
def update_profile_address(payload: AddressUpdateRequest) -> UserProfileResponse:
    conn = get_connection()
    try:
        conn.execute(
            """
            UPDATE user_profile
            SET street = ?, number = ?, city = ?, state = ?, zip_code = ?
            WHERE id = 1
            """,
            (
                payload.street.strip(),
                payload.number.strip(),
                payload.city.strip(),
                payload.state.strip().upper(),
                payload.zip_code.strip(),
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT full_name, email, street, number, city, state, zip_code
            FROM user_profile
            WHERE id = 1
            """
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Perfil de usuário não encontrado.",
        )
    return UserProfileResponse(**dict(row))


@app.post("/api/checkout", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def complete_checkout(payload: CheckoutRequest) -> OrderResponse:
    """Scenario 5 (Healthy Flow): Pix and standard checkout work cleanly without bugs."""
    conn = get_connection()
    try:
        summary = _build_cart_summary(conn)
        if not summary.items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Adicione pelo menos um item ao carrinho antes de finalizar o pedido.",
            )

        now_iso = datetime.now(UTC).isoformat()
        cursor = conn.execute(
            """
            INSERT INTO orders (
                payment_method, subtotal, discount_total, total, status, pix_code, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.payment_method,
                summary.subtotal,
                summary.discount_total,
                summary.total,
                "confirmed",
                None,
                now_iso,
            ),
        )
        order_id = int(cursor.lastrowid)
        pix_code: str | None = None
        if payload.payment_method == "pix":
            pix_code = _generate_pix_code(order_id, summary.total)
            conn.execute(
                "UPDATE orders SET pix_code = ? WHERE id = ?",
                (pix_code, order_id),
            )

        conn.execute("DELETE FROM cart_items")
        conn.execute("DELETE FROM applied_coupons")
        conn.commit()

        return OrderResponse(
            id=order_id,
            payment_method=payload.payment_method,
            subtotal=summary.subtotal,
            discount_total=summary.discount_total,
            total=summary.total,
            status="confirmed",
            pix_code=pix_code,
            created_at=now_iso,
        )
    finally:
        conn.close()
