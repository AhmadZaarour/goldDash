import pytest

from app.models import InventoryItem, Location, PurchaseItem
from tests.api.test_making_charge_per_gram import buy
from tests.api.test_workspaces import header, seed, shop

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def sell(client, location_id, items):
    sale = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": location_id,
            "items": [
                {"inventory_item_id": item["id"], "discount": "0", "sell_price": "200"}
                for item in items
            ],
        },
    )
    assert sale.status_code == 201, sale.text
    return sale.json()["id"]


async def test_paid_bulk_purchases_replace_customer_sales_in_24k(client, test_session_factory):
    s = await shop(test_session_factory)
    purchase = await buy(client, s, [("1", "3")] * 3)
    items = (
        await client.get("/api/v1/inventory/items", params={"purchase_id": purchase["id"]})
    ).json()
    async with test_session_factory() as db:
        # A historical supplier debt can differ from the piece's physical gold content.
        line = await db.get(PurchaseItem, items[0]["purchase_item_id"])
        line.gold_charge_24k = 2
        await db.commit()

    async def replacement():
        response = await client.get("/api/v1/operations/overview")
        assert response.status_code == 200, response.text
        return response.json()["gold_replacement"]

    async def bulk_purchase(key, paid, unit="showroom"):
        response = await client.post(
            "/api/v1/purchases/customer-stock",
            json={
                "location_id": s["location"],
                "product_id": s["bulk"],
                "placement": unit,
                "weight": "3",
                "paid_usd": paid,
            },
            headers=header(unit, key),
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    sale_id = await sell(client, s["location"], items)
    assert await replacement() == {
        "sold_24k": "-2.261",
        "purchased_24k": "0.000",
        "balance_24k": "-2.261",
    }
    await bulk_purchase("opening", "0")
    assert (await seed(client, s, "factory")).status_code == 201
    await bulk_purchase("factory-purchase", "100", "factory")
    assert (await replacement())["purchased_24k"] == "0.000"

    bulk_id = await bulk_purchase("replacement", "100")
    assert await bulk_purchase("replacement", "100") == bulk_id
    assert await replacement() == {
        "sold_24k": "-2.261",
        "purchased_24k": "2.261",
        "balance_24k": "0.000",
    }

    lines = (await client.get(f"/api/v1/sales/item/{sale_id}")).json()
    returned = await client.post(
        "/api/v1/inventory/returns",
        json={"sale_item_id": lines[0]["id"], "location_id": s["location"], "refund_usd": "200"},
    )
    assert returned.status_code == 201, returned.text
    assert (await replacement())["balance_24k"] == "0.753"
    voided = await client.post(f"/api/v1/purchases/{bulk_id}/void", json={"reason": "Mistake"})
    assert voided.status_code == 200, voided.text
    assert (await replacement())["balance_24k"] == "-1.508"


async def test_stock_check_reads_in_stock_items_at_the_selected_location(
    client, test_session_factory
):
    s = await shop(test_session_factory)
    purchase = await buy(client, s, [("1", "3"), ("2", "3"), ("3", "3")])
    items = (
        await client.get("/api/v1/inventory/items", params={"purchase_id": purchase["id"]})
    ).json()
    await sell(client, s["location"], [items[0]])
    async with test_session_factory() as db:
        other = Location(name="Second showroom", code="SECOND")
        db.add(other)
        await db.flush()
        sold = await db.get(InventoryItem, items[0]["id"])
        sold.barcode = "000017"
        moved = await db.get(InventoryItem, items[1]["id"])
        moved.location_id = other.id
        await db.commit()

    path = "/api/v1/inventory/stock-check"
    selected = await client.get(path, params={"location_id": s["location"]})
    assert selected.status_code == 200, selected.text
    assert selected.json() == {
        "items": [
            {
                "id": items[2]["id"],
                "barcode": items[2]["barcode"],
                "location_id": s["location"],
                "product_name": "Ring",
                "weight": "3.000",
            }
        ],
        "other_numeric_barcodes": ["000017"],
    }
    all_locations = await client.get(path)
    assert [row["id"] for row in all_locations.json()["items"]] == [items[1]["id"], items[2]["id"]]
    assert (await client.get(path, headers=header("factory"))).status_code == 403
