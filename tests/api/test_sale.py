import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient, ReadError, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.main import app
from app.models.cashLedger import CashEntry
from app.models.inventoryItem import InventoryItem
from app.models.saleItem import SaleItem
from app.models.sales import Sale
from tests.api.test_auth import (
    login_user,
)
from tests.api.test_locations import test_create_location
from tests.api.test_products import test_create_product
from tests.api.test_purchase import test_create_purchase, test_create_purchase_stock
from tests.api.test_suppliers import test_create_supplier

pytestmark = pytest.mark.asyncio(loop_scope="session")


def sale_item_payload(inv_id) -> dict[str, str]:
    return {
        "inventory_item_id": inv_id,
        "gold_price_per_gram": 100.5,
        "discount": 2.5,
        "sell_price": 200.9,
    }


def sale_payload(created_by: int, l_id: int, inv_id: int) -> dict[str, str]:
    suffix = uuid4().hex
    return {
        "invoice_number": f"invoice_number-{suffix}",
        "notes": f"notes-{suffix}",
        "created_by": created_by,
        "location_id": l_id,
        "items": [sale_item_payload(inv_id)],
    }


def sale_stock_item_payload(s_id, gp_id) -> dict[str, str]:
    return {
        "supplier_id": s_id,
        "gold_purity_id": gp_id,
        "weight": 1.6,
        "gold_charge_in_grams": 1.6,
        "making_charge": 3.5,
    }


def sale_stock_payload(created_by, l_id, s_id, gp_id):
    suffix = uuid4().hex
    return {
        "invoice_number": f"invoice_number-{suffix}",
        "notes": f"notes-{suffix}",
        "created_by": created_by,
        "location_id": l_id,
        "item": sale_stock_item_payload(s_id, gp_id),
    }


async def test_create_sale(
    client: AsyncClient, test_session_factory: async_sessionmaker[AsyncSession]
):
    login_response = await login_user(client)
    access_token = login_response["access_token"]
    user_response = await client.get(
        "api/v1/users/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    purchase_response, items_response, inv_response = await test_create_purchase(
        client, test_session_factory
    )
    payload = sale_payload(
        user_response.json()["id"],
        purchase_response.json()["location_id"],
        inv_response.json()["id"],
    )

    response = await client.post(
        "api/v1/sales/item",
        json=payload,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["invoice_number"] == payload["invoice_number"]
    assert data["notes"] == payload["notes"]


async def test_customer_sale_replays_after_lost_response(
    client, test_session_factory, purchase_market_quote
):
    purchase, _, inventory = await test_create_purchase(client, test_session_factory)
    item_id = inventory.json()["id"]
    payload = sale_payload(purchase.json()["created_by"], purchase.json()["location_id"], item_id)
    headers = {"Idempotency-Key": "customer-sale-retry"}
    original_response = None

    class DropResponse(ASGITransport):
        async def handle_async_request(self, request: Request):
            nonlocal original_response
            response = await super().handle_async_request(request)
            await response.aread()
            assert response.status_code == 201, response.text
            original_response = response.json()
            await response.aclose()
            raise ReadError("Response lost", request=request)

    async with AsyncClient(
        transport=DropResponse(app=app), base_url="http://test", headers=client.headers
    ) as interrupted:
        with pytest.raises(ReadError, match="Response lost"):
            await interrupted.post("/api/v1/sales/item", json=payload, headers=headers)

    purchase_market_quote["stale"] = True
    replay = await client.post("/api/v1/sales/item", json=payload, headers=headers)
    assert replay.status_code == 201, replay.text
    assert replay.json() == original_response
    sale_id = replay.json()["id"]

    payload["items"][0]["sell_price"] = 201
    changed = await client.post("/api/v1/sales/item", json=payload, headers=headers)
    assert changed.status_code == 409, changed.text
    assert (
        changed.json()["detail"] == "Idempotency-Key was already used with different request data"
    )

    async with test_session_factory() as db:
        assert (await db.scalars(select(Sale.id))).all() == [sale_id]
        assert (await db.scalars(select(SaleItem.inventory_item_id))).all() == [item_id]
        assert (await db.get(InventoryItem, item_id)).status == "sold"
        cash_entries = (await db.scalars(select(CashEntry))).all()
        assert [(entry.sale_id, entry.amount_usd) for entry in cash_entries] == [
            (sale_id, Decimal("200.90"))
        ]


async def test_customer_sale_reuses_key_after_rolled_back_checkout(client, test_session_factory):
    purchase, _, inventory = await test_create_purchase(client, test_session_factory)
    item_id = inventory.json()["id"]
    payload = sale_payload(purchase.json()["created_by"], purchase.json()["location_id"], item_id)
    headers = {"Idempotency-Key": "correct-sale"}

    payload["items"][0]["inventory_item_id"] = 2_147_483_647
    rejected = await client.post("/api/v1/sales/item", json=payload, headers=headers)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"] == "Inventory item 2147483647 does not exist"

    payload["items"][0]["inventory_item_id"] = item_id
    first, second = await asyncio.gather(
        client.post("/api/v1/sales/item", json=payload, headers=headers),
        client.post("/api/v1/sales/item", json=payload, headers=headers),
    )
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    assert first.json() == second.json()


async def test_create_sale_stock(
    client: AsyncClient, test_session_factory: async_sessionmaker[AsyncSession]
):
    login_response = await login_user(client)
    access_token = login_response["access_token"]
    user_response = await client.get(
        "api/v1/users/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    location_response = await test_create_location(client)
    supplire_response = await test_create_supplier(client)
    product_response = await test_create_product(
        client, test_session_factory, inventory_type="bulk"
    )
    await test_create_purchase_stock(
        client,
        test_session_factory,
        product_id=product_response.json()["id"],
        location_id=location_response.json()["id"],
    )
    b_response = await client.get(
        "api/v1/balance",
    )
    assert b_response.status_code == 200
    balances = b_response.json()
    assert any(
        balance["purity_id"] == product_response.json()["purity_id"]
        and balance["location_id"] == location_response.json()["id"]
        and balance["placement"] == "factory"
        for balance in balances
    )
    payload = sale_stock_payload(
        user_response.json()["id"],
        location_response.json()["id"],
        supplire_response.json()["id"],
        product_response.json()["purity_id"],
    )

    response = await client.post(
        "api/v1/sales/stock",
        json=payload,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["invoice_number"] == payload["invoice_number"]
    assert data["notes"] == payload["notes"]
