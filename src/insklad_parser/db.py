from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema.sql"


def require_database_url(database_url: str | None) -> str:
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill in the Postgres URL.")
    return database_url


def connect(database_url: str | None):
    return psycopg.connect(require_database_url(database_url))


def init_db(database_url: str | None) -> None:
    with connect(database_url) as conn:
        conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))


def create_run(conn, source_url: str, total_urls: int) -> uuid.UUID:
    run_id = uuid.uuid4()
    conn.execute(
        """
        INSERT INTO parse_runs (id, source_url, total_urls)
        VALUES (%s, %s, %s)
        """,
        (run_id, source_url, total_urls),
    )
    return run_id


def finish_run(conn, run_id: uuid.UUID, status: str, success_count: int, error_count: int) -> None:
    conn.execute(
        """
        UPDATE parse_runs
        SET finished_at = now(), status = %s, success_count = %s, error_count = %s
        WHERE id = %s
        """,
        (status, success_count, error_count, run_id),
    )


def update_run_progress(conn, run_id: uuid.UUID, success_count: int, error_count: int) -> None:
    conn.execute(
        """
        UPDATE parse_runs
        SET success_count = %s, error_count = %s
        WHERE id = %s
        """,
        (success_count, error_count, run_id),
    )


def save_error(conn, run_id: uuid.UUID, url: str, error: str) -> None:
    conn.execute(
        "INSERT INTO scrape_errors (run_id, url, error) VALUES (%s, %s, %s)",
        (run_id, url, error),
    )


def _json(value: Any) -> Jsonb:
    return Jsonb(value if value is not None else {})


def _money(value: Decimal | None) -> Decimal | None:
    return value


def upsert_product(conn, run_id: uuid.UUID, product: dict[str, Any]) -> dict[str, Any] | None:
    previous = conn.execute(
        "SELECT quantity FROM products WHERE uid = %s",
        (product["uid"],),
    ).fetchone()
    previous_quantity = previous[0] if previous else None
    new_quantity = product.get("quantity")

    params = (
        product["uid"],
        product["url"],
        product["title"],
        product.get("category_slug"),
        product.get("category_url"),
        _money(product.get("price")),
        product.get("currency", "RUB"),
        product.get("quantity"),
        product.get("sku"),
        product.get("external_id"),
        product.get("short_description"),
        product.get("full_description"),
        product.get("main_image_url"),
        _json(product.get("gallery", [])),
        _json(product.get("characteristics", [])),
        _json(product.get("editions", [])),
        _json(product.get("properties", [])),
        _json(product["raw"]),
        product.get("sitemap_lastmod"),
    )
    conn.execute(
        """
        INSERT INTO products (
            uid, url, title, category_slug, category_url, price, currency, quantity,
            sku, external_id, short_description, full_description, main_image_url,
            gallery, characteristics, editions, properties, raw, sitemap_lastmod
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s
        )
        ON CONFLICT (uid) DO UPDATE SET
            url = EXCLUDED.url,
            title = EXCLUDED.title,
            category_slug = EXCLUDED.category_slug,
            category_url = EXCLUDED.category_url,
            price = EXCLUDED.price,
            currency = EXCLUDED.currency,
            quantity = EXCLUDED.quantity,
            sku = EXCLUDED.sku,
            external_id = EXCLUDED.external_id,
            short_description = EXCLUDED.short_description,
            full_description = EXCLUDED.full_description,
            main_image_url = EXCLUDED.main_image_url,
            gallery = EXCLUDED.gallery,
            characteristics = EXCLUDED.characteristics,
            editions = EXCLUDED.editions,
            properties = EXCLUDED.properties,
            raw = EXCLUDED.raw,
            sitemap_lastmod = EXCLUDED.sitemap_lastmod,
            last_seen_at = now(),
            updated_at = now()
        """,
        params,
    )
    conn.execute(
        """
        INSERT INTO product_snapshots (run_id, product_uid, price, quantity, raw)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (run_id, product_uid) DO NOTHING
        """,
        (run_id, product["uid"], _money(product.get("price")), product.get("quantity"), _json(product["raw"])),
    )

    if previous_quantity is None or new_quantity is None or new_quantity >= previous_quantity:
        return None

    quantity_delta = previous_quantity - new_quantity
    event = {
        "product_uid": product["uid"],
        "title": product["title"],
        "url": product["url"],
        "category_slug": product.get("category_slug"),
        "price": _money(product.get("price")),
        "previous_quantity": previous_quantity,
        "new_quantity": new_quantity,
        "quantity_delta": quantity_delta,
    }
    conn.execute(
        """
        INSERT INTO stock_decrease_events (
            run_id, product_uid, title, url, category_slug, price,
            previous_quantity, new_quantity, quantity_delta
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (run_id, product_uid) DO NOTHING
        """,
        (
            run_id,
            event["product_uid"],
            event["title"],
            event["url"],
            event["category_slug"],
            event["price"],
            event["previous_quantity"],
            event["new_quantity"],
            event["quantity_delta"],
        ),
    )
    return event


def fetch_products_for_export(database_url: str | None, only_in_stock: bool = False) -> list[dict[str, Any]]:
    where_clause = "WHERE quantity IS NULL OR quantity > 0" if only_in_stock else ""
    query = f"""
        SELECT
            uid, title, category_slug, price, currency, quantity, sku, external_id,
            short_description, full_description, main_image_url, gallery,
            characteristics, url, sitemap_lastmod, updated_at
        FROM products
        {where_clause}
        ORDER BY category_slug NULLS LAST, title
    """
    with connect(database_url) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query)
            return list(cur.fetchall())


def fetch_existing_product_urls(database_url: str | None) -> set[str]:
    with connect(database_url) as conn:
        rows = conn.execute("SELECT url FROM products").fetchall()
        return {row[0] for row in rows}


def latest_run_summary(database_url: str | None) -> dict[str, Any] | None:
    with connect(database_url) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, started_at, finished_at, status, total_urls, success_count, error_count
                FROM parse_runs
                ORDER BY started_at DESC
                LIMIT 1
                """
            )
            return cur.fetchone()


def fetch_stock_decrease_events(database_url: str | None, limit: int = 100) -> list[dict[str, Any]]:
    with connect(database_url) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT
                    purchase_date, detected_at, product_uid, title, category_slug, price,
                    previous_quantity, new_quantity, quantity_delta, url, run_id
                FROM stock_decrease_events
                ORDER BY purchase_date DESC, id DESC
                LIMIT %s
                """,
                (limit,),
            )
            return list(cur.fetchall())


def count_events_for_run(conn, run_id: uuid.UUID) -> int:
    row = conn.execute(
        "SELECT count(*) FROM stock_decrease_events WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    return int(row[0]) if row else 0
