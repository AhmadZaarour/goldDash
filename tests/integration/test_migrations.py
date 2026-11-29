"A blank database must be deployable without importing the API or create_all."

import asyncio
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from app.core.config import settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_blank_database_upgrade_downgrade_and_replay():
    name = f"goldshop_migration_test_{uuid4().hex[:12]}"
    url = make_url(settings.test_database_url).difference_update_query(("database",))
    admin_url = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    migration_url = url.set(database=name).render_as_string(hide_password=False)
    project = PROJECT_ROOT
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:

            async def migrate(*args, expected=0):
                result = await asyncio.to_thread(
                    subprocess.run,
                    [str(project / ".venv/bin/alembic"), *args],
                    cwd=project,
                    env=dict(os.environ, DATABASE_URL=migration_url),
                    capture_output=True,
                    text=True,
                )
                assert result.returncode == expected, result.stderr
                return result

            await migrate("upgrade", "head")
            with psycopg.connect(
                url.set(drivername="postgresql", database=name).render_as_string(
                    hide_password=False
                )
            ) as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT tablename FROM pg_tables WHERE schemaname='public'"
                    )
                }
                assert {
                    "inventoryItems",
                    "purchases",
                    "sales",
                    "supplier_ledger_entries",
                    "item_returns",
                    "stock_transfers",
                } <= tables
            await migrate("check")
            await migrate("downgrade", "base")
            await migrate("upgrade", "171b0970514c")
            with psycopg.connect(
                url.set(drivername="postgresql", database=name).render_as_string(
                    hide_password=False
                )
            ) as conn:

                def row(query, values=None):
                    return conn.execute(query, values).fetchone()[0]

                user_id = row(
                    "INSERT INTO users (email, username, password_hash, role, is_active) "
                    "VALUES ('migration@example.com', 'migration', 'unused', 'employee', "
                    "true) RETURNING id"
                )
                location_id = row(
                    "INSERT INTO locations (name, code, is_active) VALUES ('Shop', 'SHOP', "
                    "true) RETURNING id"
                )
                category_id = row("INSERT INTO categories (name) VALUES ('Rings') RETURNING id")
                purity_id = row(
                    (
                        'INSERT INTO "goldPurities" (name, karat, purity) VALUES (%s, 24, 99.9) '
                        "RETURNING id"
                    ),
                    ("24K",),
                )
                supplier_id = row(
                    "INSERT INTO suppliers (name, phone, is_active) VALUES ('Supplier', "
                    "'123', true) RETURNING id"
                )
                product_id = row(
                    (
                        "INSERT INTO products (sku, name, category_id, purity_id, "
                        "inventory_type) VALUES ('RING', 'Ring', %s, %s, 'item') RETURNING id"
                    ),
                    (category_id, purity_id),
                )
                purchase_id = row(
                    (
                        "INSERT INTO purchases (created_by, location_id, supplier_id) VALUES "
                        "(%s, %s, %s) RETURNING id"
                    ),
                    (user_id, location_id, supplier_id),
                )
                purchase_line = row(
                    (
                        'INSERT INTO "purchaseItems" (supplier_id, purchase_id, product_id, '
                        "weight, gold_price_per_gram, gold_charge_in_grams, making_charge) "
                        "VALUES (%s, %s, %s, 1, 70, 1, 5) RETURNING id"
                    ),
                    (supplier_id, purchase_id, product_id),
                )
                item_id = row(
                    (
                        'INSERT INTO "inventoryItems" (purchase_item_id, location_id, barcode, '
                        "status) VALUES (%s, %s, %s, %s) RETURNING id"
                    ),
                    (purchase_line, location_id, "MIGRATION", "in_stock"),
                )
                sale_id = row(
                    "INSERT INTO sales (created_by, location_id) VALUES (%s, %s) RETURNING id",
                    (user_id, location_id),
                )
                sale_line = row(
                    (
                        'INSERT INTO "saleItems" (sale_id, inventory_item_id, '
                        "gold_price_per_gram, discount, sell_price) VALUES (%s, %s, 70, 5, 75) "
                        "RETURNING id"
                    ),
                    (sale_id, item_id),
                )
                conn.execute(
                    (
                        "INSERT INTO item_returns (sale_item_id, location_id, refund_usd, "
                        "created_by) VALUES (%s, %s, 25, %s)"
                    ),
                    (sale_line, location_id, user_id),
                )
            legacy_url = url.set(drivername="postgresql", database=name).render_as_string(
                hide_password=False
            )
            with psycopg.connect(legacy_url) as conn:
                conn.execute("UPDATE products SET inventory_type = 'legacy-unknown'")
            failure = await migrate("upgrade", "head", expected=1)
            assert "Map legacy products.inventory_type" in failure.stderr
            with psycopg.connect(legacy_url) as conn:
                legacy_type = conn.execute("SELECT inventory_type FROM products").fetchone()[0]
                assert legacy_type == "legacy-unknown"
                conn.execute("UPDATE products SET inventory_type = 'bulk'")
            failure = await migrate("upgrade", "head", expected=1)
            assert "incompatible item/bulk purchase history" in failure.stderr
            with psycopg.connect(legacy_url) as conn:
                conn.execute("UPDATE products SET inventory_type = 'item'")
            await migrate("upgrade", "head")
            with psycopg.connect(
                url.set(drivername="postgresql", database=name).render_as_string(
                    hide_password=False
                )
            ) as conn:
                assert dict(conn.execute("SELECT kind, amount_usd FROM cash_entries")) == {
                    "sale": Decimal("75.00"),
                    "refund": Decimal("-25.00"),
                }

            await migrate("check")
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def test_service_migration_preserves_estimates_and_original_statuses():
    name = f"goldshop_migration_test_{uuid4().hex[:12]}"
    url = make_url(settings.test_database_url).difference_update_query(("database",))
    admin_url = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    migration_url = url.set(database=name).render_as_string(hide_password=False)
    connection_url = url.set(drivername="postgresql", database=name).render_as_string(
        hide_password=False
    )

    async def migrate(*args, expected=0):
        result = await asyncio.to_thread(
            subprocess.run,
            [str(PROJECT_ROOT / ".venv/bin/alembic"), *args],
            cwd=PROJECT_ROOT,
            env=dict(os.environ, DATABASE_URL=migration_url),
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, result.stderr
        return result

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            await migrate("upgrade", "e91357f0c122")
            with psycopg.connect(connection_url) as conn:
                customer = conn.execute(
                    "INSERT INTO customers (name) VALUES ('Legacy service customer') RETURNING id"
                ).fetchone()[0]
                conn.execute(
                    'INSERT INTO "inventoryServices" '
                    "(customer_id, barcode, status, cost, notes, unit) "
                    "VALUES (%s, 'OLD-READY', ' Completed ', 42.50, 'Original notes', 'showroom'), "
                    "(%s, 'OLD-WORKING', 'received', 10, NULL, NULL)",
                    (customer, customer),
                )
            await migrate("upgrade", "head")
            with psycopg.connect(connection_url) as conn:
                records = conn.execute(
                    "SELECT barcode, status, legacy_status, cost, notes, customer_id, unit "
                    'FROM "inventoryServices" ORDER BY barcode'
                ).fetchall()
                assert records == [
                    (
                        "OLD-READY",
                        "finished",
                        " Completed ",
                        Decimal("42.50"),
                        "Original notes",
                        customer,
                        "showroom",
                    ),
                    (
                        "OLD-WORKING",
                        "in_progress",
                        "received",
                        Decimal("10.00"),
                        None,
                        customer,
                        None,
                    ),
                ]
                assert conn.execute("SELECT count(*) FROM service_sales").fetchone()[0] == 0
                assert conn.execute("SELECT count(*) FROM cash_entries").fetchone()[0] == 0
            await migrate("downgrade", "e91357f0c122")
            with psycopg.connect(connection_url) as conn:
                assert dict(conn.execute('SELECT barcode, status FROM "inventoryServices"')) == {
                    "OLD-READY": " Completed ",
                    "OLD-WORKING": "received",
                }
            await migrate("upgrade", "head")
            with psycopg.connect(connection_url) as conn:
                conn.execute(
                    'INSERT INTO "inventoryServices" (barcode, status, cost, unit) '
                    "VALUES ('NEW-SERVICE', 'in_progress', 0, 'factory')"
                )
            failure = await migrate("downgrade", "e91357f0c122", expected=1)
            assert "Cannot downgrade with new servicing activity" in failure.stderr
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def test_factory_weight_cutover_preserves_existing_piece_gold_and_cost():
    name = f"goldshop_migration_test_{uuid4().hex[:12]}"
    url = make_url(settings.test_database_url).difference_update_query(("database",))
    admin_url = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    migration_url = url.set(database=name).render_as_string(hide_password=False)
    connection_url = url.set(drivername="postgresql", database=name).render_as_string(
        hide_password=False
    )

    async def migrate(*args, expected=0):
        result = await asyncio.to_thread(
            subprocess.run,
            [str(PROJECT_ROOT / ".venv/bin/alembic"), *args],
            cwd=PROJECT_ROOT,
            env=dict(os.environ, DATABASE_URL=migration_url),
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, result.stderr
        return result

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            await migrate("upgrade", "f12026service")
            with psycopg.connect(connection_url) as conn:

                def insert(query, values=None):
                    return conn.execute(query, values).fetchone()[0]

                user = insert("""INSERT INTO users
                    (email, username, password_hash, role, is_active)
                    VALUES ('factory@migration.test', 'factory', 'unused', 'admin', true)
                    RETURNING id""")
                location = insert("""INSERT INTO locations (name, code, is_active)
                    VALUES ('Factory', 'FAC', true) RETURNING id""")
                purity = insert("""INSERT INTO "goldPurities"
                    (name, karat, purity, repayment_factor)
                    VALUES ('18K', 18, 75, 0.74) RETURNING id""")
                category = insert("INSERT INTO categories (name) VALUES ('Rings') RETURNING id")
                product = insert(
                    """INSERT INTO products
                    (name, sku, category_id, purity_id, inventory_type)
                    VALUES ('Ring', 'F1', %s, %s, 'item') RETURNING id""",
                    (category, purity),
                )
                operation = insert(
                    """INSERT INTO business_operations
                    (unit, kind, location_id, amount_usd, details, note, created_by)
                    VALUES ('factory', 'production', %s, 0, '{}', 'Old batch', %s)
                    RETURNING id""",
                    (location, user),
                )
                batch = insert(
                    """INSERT INTO production_batches
                    (unit, location_id, material_cost_usd, direct_cost_usd, total_cost_usd,
                    input_gold_24k, output_gold_24k, scrap_gold_24k, loss_gold_24k, details,
                    operation_id, gold_quote_at, created_by)
                    VALUES ('factory', %s, 400, 0, 400, 7.538, 7.538, 0, 0, '{}', %s, now(), %s)
                    RETURNING id""",
                    (location, operation, user),
                )
                piece = insert(
                    """INSERT INTO production_pieces
                    (batch_id, product_id, weight, valuation_factor, gold_charge_24k,
                    gold_price_per_gram, making_charge, total_cost_usd)
                    VALUES (%s, %s, 10, 0.7537688442, 7.538, 50, 0, 400)
                    RETURNING id""",
                    (batch, product),
                )
                item = insert(
                    """INSERT INTO "inventoryItems"
                    (unit, production_piece_id, location_id, barcode, status,
                    owner_cost_usd, company_cost_usd)
                    VALUES ('factory', %s, %s, 'HISTORICAL-BARCODE', 'in_stock', 500, 400)
                    RETURNING id""",
                    (piece, location),
                )
            await migrate("upgrade", "head")
            with psycopg.connect(connection_url) as conn:
                lot = conn.execute(
                    "SELECT legacy_item_id, weight, remaining_weight, cost_usd, company_cost_usd "
                    "FROM finished_gold_lots"
                ).fetchone()
                assert lot == (item, Decimal("10"), Decimal("10"), Decimal("500"), Decimal("400"))
                assert conn.execute(
                    'SELECT barcode, status FROM "inventoryItems" WHERE id = %s', (item,)
                ).fetchone() == ("HISTORICAL-BARCODE", "weight_stock")
                assert conn.execute("SELECT count(*) FROM production_pieces").fetchone()[0] == 1
            await migrate("check")
            await migrate("downgrade", "f12026service")
            with psycopg.connect(connection_url) as conn:
                assert (
                    conn.execute(
                        'SELECT status FROM "inventoryItems" WHERE id = %s', (item,)
                    ).fetchone()[0]
                    == "in_stock"
                )
            await migrate("upgrade", "head")
            with psycopg.connect(connection_url) as conn:
                conn.execute(
                    "UPDATE finished_gold_lots SET remaining_weight = remaining_weight - 1"
                )
            failure = await migrate("downgrade", "f12026service", expected=1)
            assert "Cannot downgrade after factory weight activity" in failure.stderr
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
