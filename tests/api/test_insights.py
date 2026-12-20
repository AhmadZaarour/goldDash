from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.api.v1 import insights as insights_api
from app.core.config import settings
from app.models import (
    GoldPurity,
    InventoryItem,
    Product,
    Purchase,
    PurchaseItem,
    Sale,
    SaleItem,
    SupplierLedgerEntry,
)
from app.models.cashLedger import CashEntry
from app.models.itemReturn import ItemReturn
from tests.api.test_backend_access import headers_for
from tests.api.test_locations import test_create_location as make_location
from tests.api.test_making_charge_per_gram import buy
from tests.api.test_purchase import test_create_purchase as make_purchase
from tests.api.test_sale import test_create_sale_stock as make_bulk_sale
from tests.api.test_workspaces import header, shop

pytestmark = pytest.mark.asyncio(loop_scope="session")
URL = "/api/v1/insights/monthly-profit"


async def customer_sale(client, factory, quote):
    quote["gram_24k_usd"] = "80"
    purchase, _, inventory = await make_purchase(client, factory)
    async with factory() as db:
        line = await db.scalar(
            select(PurchaseItem).where(PurchaseItem.purchase_id == purchase.json()["id"])
        )
        line.gold_charge_in_grams = Decimal("2")
        line.gold_price_per_gram = Decimal("10")  # Must not use historical gold price.
        line.making_charge = Decimal("5")  # 2.1 physical grams at $5/g = $10.50.
        await db.commit()
    payload = {
        "location_id": purchase.json()["location_id"],
        "items": [
            {
                "inventory_item_id": inventory.json()["id"],
                "gold_price_per_gram": "80",
                "discount": "50",
                "sell_price": "200",
            }
        ],
    }
    result = await client.post("/api/v1/sales/item", json=payload)
    assert result.status_code == 201
    async with factory() as db:
        sale = await db.get(Sale, result.json()["id"])
        sale.created_at = datetime(2026, 4, 15, tzinfo=UTC)
        await db.commit()
    return sale, inventory.json()["id"]


async def outflow(client, factory, location, kind, amount, at):
    result = await client.post(
        "/api/v1/cash/outflows",
        json={
            "location_id": location,
            "kind": kind,
            "amount_usd": amount,
            "description": "Report test",
        },
        headers={"Idempotency-Key": f"{kind}-{location}-{amount}"},
    )
    assert result.status_code == 201
    async with factory() as db:
        entry = await db.get(CashEntry, result.json()["id"])
        entry.created_at = at
        await db.commit()


async def post_customer_item_sale(client, factory, location_id, item_id, price, *, has_ounce=True):
    response = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": location_id,
            "items": [{"inventory_item_id": item_id, "sell_price": price, "discount": "0"}],
        },
        headers=header("showroom"),
    )
    assert response.status_code == 201, response.text
    async with factory() as db:
        sale = await db.get(Sale, response.json()["id"])
        sale.created_at = datetime(2026, 4, 11, tzinfo=UTC)
        if not has_ounce:
            sale.applied_ounce_usd = None
        line = await db.scalar(select(SaleItem).where(SaleItem.sale_id == sale.id))
        await db.commit()
        return line.id


async def test_monthly_sale_price_margin_and_expenses(
    client, test_session_factory, purchase_market_quote
):
    sale, _ = await customer_sale(client, test_session_factory, purchase_market_quote)
    await outflow(
        client,
        test_session_factory,
        sale.location_id,
        "expense",
        "12.50",
        datetime(2026, 4, 20, tzinfo=UTC),
    )
    await outflow(
        client,
        test_session_factory,
        sale.location_id,
        "withdrawal",
        "40",
        datetime(2026, 4, 20, tzinfo=UTC),
    )
    response = await client.get(URL, params={"month": "2026-04"})
    assert response.status_code == 200, response.text
    report = response.json()
    for key, expected in {
        "sales_usd": 200,
        "gold_value_usd": 160,
        "making_cost_usd": "10.50",
        "gross_profit_usd": "29.50",
        "expenses_usd": "12.50",
        "net_profit_usd": "17.00",
    }.items():
        assert Decimal(report[key]) == Decimal(str(expected)), (key, report)
    assert report["customer_sales_count"] == 1
    assert report["returned_items_count"] == 0
    # One location and all locations agree; another location has no business.
    filtered = (
        await client.get(URL, params={"month": "2026-04", "location_id": sale.location_id})
    ).json()
    assert filtered["net_profit_usd"] == report["net_profit_usd"]
    other = (await make_location(client)).json()["id"]
    assert (
        Decimal(
            (await client.get(URL, params={"month": "2026-04", "location_id": other})).json()[
                "net_profit_usd"
            ]
        )
        == 0
    )


async def test_full_refund_in_same_month_cancels_sale_cost_before_rounding(
    client, test_session_factory
):
    s = await shop(test_session_factory)
    purchase = await buy(client, s, [("2.010", "2.51")])
    items = await client.get("/api/v1/inventory/items", params={"purchase_id": purchase["id"]})
    assert items.status_code == 200, items.text
    line_id = await post_customer_item_sale(
        client, test_session_factory, s["location"], items.json()[0]["id"], "200"
    )
    returned = await client.post(
        "/api/v1/inventory/returns",
        json={"sale_item_id": line_id, "location_id": s["location"], "refund_usd": "200"},
    )
    assert returned.status_code == 201, returned.text
    async with test_session_factory() as db:
        record = await db.get(ItemReturn, returned.json()["id"])
        record.created_at = datetime(2026, 4, 12, tzinfo=UTC)
        await db.commit()

    response = await client.get(URL, params={"month": "2026-04", "location_id": s["location"]})
    assert response.status_code == 200, response.text
    report = response.json()
    assert Decimal(report["gold_value_usd"]) == Decimal("152.27")
    assert Decimal(report["making_cost_usd"]) == Decimal("5.05")
    assert Decimal(report["restored_cost_usd"]) == Decimal("157.31")
    assert Decimal(report["net_sales_usd"]) == 0
    assert Decimal(report["net_cost_usd"]) == 0
    assert Decimal(report["net_profit_usd"]) == 0


@pytest.mark.parametrize(
    "price_source",
    ["sale_ounce", "saved_factor", "catalog_purity", "zero_saved_factor", "catalog_24k"],
)
async def test_monthly_margin_uses_internal_invoice_for_legacy_purchased_piece(
    client, test_session_factory, price_source
):
    s = await shop(test_session_factory)
    if price_source == "catalog_24k":
        async with test_session_factory() as db:
            purity = GoldPurity(name="24K fine", karat=24, purity=Decimal("99.9"))
            db.add(purity)
            await db.flush()
            product = await db.get(Product, s["item"])
            product.purity_id = purity.id
            await db.commit()
    purchase = await buy(client, s, [("5", "2")])
    purchase_id = purchase["id"]
    items = await client.get("/api/v1/inventory/items", params={"purchase_id": purchase_id})
    assert items.status_code == 200, items.text
    item_id = items.json()[0]["id"]
    async with test_session_factory() as db:
        # Represent a supplier purchase from before workspace ownership was assigned.
        for model, predicate in (
            (Purchase, Purchase.id == purchase_id),
            (InventoryItem, InventoryItem.id == item_id),
            (SupplierLedgerEntry, SupplierLedgerEntry.purchase_id == purchase_id),
        ):
            await db.execute(update(model).where(predicate).values(unit=None))
        if price_source in {"catalog_purity", "zero_saved_factor", "catalog_24k"}:
            await db.execute(
                update(PurchaseItem)
                .where(PurchaseItem.purchase_id == purchase_id)
                .values(
                    valuation_factor=0 if price_source == "zero_saved_factor" else None,
                    gold_charge_24k=None,
                )
            )
        await db.commit()
    assigned = await client.post(
        "/api/v1/operations/legacy/assign",
        json={"kind": "purchase", "id": purchase_id, "unit": "factory", "note": "Factory history"},
        headers=header("legacy"),
    )
    assert assigned.status_code == 201, assigned.text
    supplied = await client.post(
        "/api/v1/operations/internal-invoices",
        json={
            "location_id": s["location"],
            "showroom_location_id": s["location"],
            "gold_price_usd": "100",
            "pieces": [{"inventory_item_id": item_id, "making_usd": "75"}],
        },
        headers=header("factory"),
    )
    assert supplied.status_code == 201, supplied.text
    await post_customer_item_sale(
        client,
        test_session_factory,
        s["location"],
        item_id,
        "600",
        has_ounce=price_source == "sale_ounce",
    )

    report = await client.get(URL, params={"month": "2026-04", "location_id": s["location"]})
    assert report.status_code == 200, report.text
    result = report.json()
    assert result["customer_sales_count"] == 1
    gold_value = Decimal("502.50") if price_source == "catalog_24k" else Decimal("378.78")
    assert Decimal(result["gold_value_usd"]) == gold_value
    assert Decimal(result["making_cost_usd"]) == 75
    assert Decimal(result["net_profit_usd"]) == 600 - gold_value - 75


async def test_returns_and_resale_are_accounted_in_their_own_month(
    client, test_session_factory, purchase_market_quote
):
    sale, inventory_id = await customer_sale(client, test_session_factory, purchase_market_quote)
    other = (await make_location(client)).json()["id"]
    async with test_session_factory() as db:
        line = await db.scalar(select(SaleItem).where(SaleItem.sale_id == sale.id))
        line_id = line.id
    result = await client.post(
        "/api/v1/inventory/returns",
        json={"sale_item_id": line_id, "location_id": other, "refund_usd": "180"},
    )
    assert result.status_code == 201
    async with test_session_factory() as db:
        returned = await db.get(ItemReturn, result.json()["id"])
        returned.created_at = datetime(2026, 5, 5, tzinfo=UTC)
        await db.commit()
    # A return belongs to the original sale location, even if received elsewhere.
    may = (
        await client.get(URL, params={"month": "2026-05", "location_id": sale.location_id})
    ).json()
    assert Decimal(may["refunds_usd"]) == 180
    assert Decimal(may["restored_cost_usd"]) == Decimal("170.50")
    assert Decimal(may["net_profit_usd"]) == Decimal("-9.50")
    returned_day = (
        await client.get(
            "/api/v1/insights/daily-profit",
            params={"day": "2026-05-05", "location_id": sale.location_id},
        )
    ).json()
    assert returned_day["customer_sales_count"] == 0
    assert returned_day["returned_items_count"] == 1
    assert returned_day["net_profit_usd"] == may["net_profit_usd"]
    april = (await client.get(URL, params={"month": "2026-04"})).json()
    assert Decimal(april["net_profit_usd"]) == Decimal("29.50")
    purchase_market_quote["gram_24k_usd"] = "90"
    result = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": other,
            "items": [
                {
                    "inventory_item_id": inventory_id,
                    "gold_price_per_gram": "90",
                    "discount": "0",
                    "sell_price": "220",
                }
            ],
        },
    )
    assert result.status_code == 201
    async with test_session_factory() as db:
        resale = await db.get(Sale, result.json()["id"])
        resale.created_at = datetime(2026, 5, 10, tzinfo=UTC)
        await db.commit()
    may = (await client.get(URL, params={"month": "2026-05"})).json()
    assert may["customer_sales_count"] == may["returned_items_count"] == 1
    assert Decimal(may["net_cost_usd"]) == 20  # 190.50 cost less 170.50 restored.
    assert Decimal(may["net_profit_usd"]) == 20  # 220 - 180 - 20.


async def test_calendar_timezone_boundaries_and_invalid_month(
    client, test_session_factory, monkeypatch, purchase_market_quote
):
    monkeypatch.setattr(settings, "report_timezone", "Asia/Beirut")
    sale, _ = await customer_sale(client, test_session_factory, purchase_market_quote)
    async with test_session_factory() as db:
        row = await db.get(Sale, sale.id)
        row.created_at = datetime(2026, 3, 31, 21, tzinfo=UTC)  # April 1 in Beirut.
        await db.commit()
    await outflow(
        client,
        test_session_factory,
        sale.location_id,
        "expense",
        "10",
        datetime(2026, 4, 30, 21, tzinfo=UTC),
    )  # May 1, excluded from April.
    april = (await client.get(URL, params={"month": "2026-04"})).json()
    assert april["timezone"] == "Asia/Beirut"
    assert Decimal(april["net_profit_usd"]) == Decimal("29.50")
    may = (await client.get(URL, params={"month": "2026-05"})).json()
    assert Decimal(may["net_profit_usd"]) == -10

    for daily_path, monthly_path, profit_key in (
        ("/insights/daily-profit", "/insights/monthly-profit", "net_profit_usd"),
        ("/operations/daily-profit", "/operations/profit", "profit_usd"),
    ):
        april_day = await client.get(f"/api/v1{daily_path}", params={"day": "2026-04-01"})
        april_month = await client.get(f"/api/v1{monthly_path}", params={"month": "2026-04"})
        assert april_day.status_code == april_month.status_code == 200
        assert april_day.json()["day"] == "2026-04-01"
        assert april_day.json()["timezone"] == "Asia/Beirut"
        assert april_day.json()[profit_key] == april_month.json()[profit_key]
        previous_day = await client.get(f"/api/v1{daily_path}", params={"day": "2026-03-31"})
        assert previous_day.status_code == 200
        assert Decimal(previous_day.json()[profit_key]) == 0
        next_month = await client.get(f"/api/v1{daily_path}", params={"day": "2026-05-01"})
        assert Decimal(next_month.json()[profit_key]) == -10
        for invalid in ("2026-02-30", "9999-12-31"):
            assert (
                await client.get(f"/api/v1{daily_path}", params={"day": invalid})
            ).status_code == 422

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 4, 30, 21, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(insights_api, "datetime", FixedDateTime)
    current = await client.get(URL)
    assert current.status_code == 200
    assert current.json() == may
    current_day = await client.get("/api/v1/insights/daily-profit")
    assert current_day.status_code == 200
    assert current_day.json()["day"] == "2026-05-01"
    assert Decimal(current_day.json()["net_profit_usd"]) == -10
    assert (
        Decimal((await client.get(URL, params={"month": "2026-12"})).json()["net_profit_usd"]) == 0
    )
    for month in ["2026-13", "2026-00", "0000-01", "9999-12", "nonsense"]:
        assert (await client.get(URL, params={"month": month})).status_code == 422
    assert (
        await client.get(URL, params={"month": "2026-04", "location_id": 2147483647})
    ).status_code == 404


async def test_supplier_trades_stay_separate_from_customer_profit(client, test_session_factory):
    await make_bulk_sale(client, test_session_factory)
    async with test_session_factory() as db:
        for sale in (await db.scalars(select(Sale))).all():
            sale.created_at = datetime(2026, 4, 10, tzinfo=UTC)
        for purchase in (await db.scalars(select(Purchase))).all():
            purchase.created_at = datetime(2026, 4, 5, tzinfo=UTC)
        await db.commit()
    report = (await client.get(URL, params={"month": "2026-04"})).json()
    assert Decimal(report["net_profit_usd"]) == 0
    assert report["customer_sales_count"] == 0
    assert Decimal(report["supplier_sales"][0]["weight_grams"]) == Decimal("1.600")
    assert Decimal(report["supplier_sales"][0]["making_usd"]) == Decimal("3.50")
    assert Decimal(report["supplier_purchases"][0]["gold_grams"]) == Decimal("2.600")


@pytest.mark.parametrize("role", ["cashier", "employee"])
async def test_profit_insights_are_admin_only(client, test_session_factory, role):
    headers = await headers_for(test_session_factory, role)
    assert (await client.get(URL, params={"month": "2026-04"}, headers=headers)).status_code == 403
    assert (
        await client.get(URL, params={"month": "2026-04"}, headers={"Authorization": ""})
    ).status_code == 401
