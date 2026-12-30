"""Deterministic SQLite database reset and seed script for target-app."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import get_connection, get_db_path, init_schema  # noqa: E402

SEED_PRODUCTS: list[tuple[str, str, str, float, int]] = [
    (
        "Cabo USB-C Trançado 2m",
        "Cabo reforçado de carregamento rápido 60W com revestimento em nylon.",
        "Acessórios",
        15.00,
        40,
    ),
    (
        "Mousepad Gamer Compacto",
        "Base emborrachada antiderrapante com superfície speed de alta precisão.",
        "Periféricos",
        25.00,
        28,
    ),
    (
        "Suporte Dobrável para Notebook",
        "Estrutura leve em alumínio com 6 níveis de ajuste ergonômico.",
        "Ergonomia",
        45.00,
        18,
    ),
    (
        "Hub USB 3.0 4 Portas",
        "Expansor plug-and-play com transferência de até 5 Gbps.",
        "Acessórios",
        59.90,
        22,
    ),
    (
        "Fone Bluetooth Studio",
        "Cancelamento passivo de ruído e bateria de até 24 horas.",
        "Áudio",
        129.90,
        14,
    ),
    (
        "Teclado Mecânico Compacto",
        "Layout ABNT2 75% com switches táteis e iluminação branca.",
        "Periféricos",
        189.90,
        10,
    ),
]

SEED_PROFILE: tuple[int, str, str, str, str, str, str, str] = (
    1,
    "Ana Silva",
    "ana.silva@exemplo.com",
    "Rua das Flores",
    "120",
    "São Paulo",
    "SP",
    "01310-100",
)


def reset_database(db_path: Path | None = None) -> Path:
    """Drop and recreate all tables with clean deterministic fixture data."""
    resolved = db_path or get_db_path()
    conn = get_connection(resolved)
    try:
        conn.executescript(
            """
            DROP TABLE IF EXISTS orders;
            DROP TABLE IF EXISTS applied_coupons;
            DROP TABLE IF EXISTS cart_items;
            DROP TABLE IF EXISTS user_profile;
            DROP TABLE IF EXISTS products;
            """
        )
        init_schema(conn)

        conn.executemany(
            """
            INSERT INTO products (name, description, category, price, stock)
            VALUES (?, ?, ?, ?, ?)
            """,
            SEED_PRODUCTS,
        )

        # Seed 1 initial item (R$ 15,00) in the cart so coupon DESC10 and Pix
        # checkout flows can be exercised immediately after a reset.
        conn.execute(
            "INSERT INTO cart_items (product_id, quantity) VALUES (?, ?)",
            (1, 1),
        )

        conn.execute(
            """
            INSERT INTO user_profile (
                id, full_name, email, street, number, city, state, zip_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            SEED_PROFILE,
        )
        conn.commit()
    finally:
        conn.close()

    return resolved


def main() -> None:
    db_file = reset_database()
    print(f"[reset_seed] Banco restaurado com sucesso: {db_file}")
    print(f"[reset_seed] Produtos: {len(SEED_PRODUCTS)} | Itens no carrinho: 1 | Perfil: Ana Silva")


if __name__ == "__main__":
    main()
