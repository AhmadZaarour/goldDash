from decimal import Decimal

import pytest

from app.models import InventoryItem
from tests.api.test_making_charge_per_gram import buy
from tests.api.test_workspaces import header, produce, seed, shop, supply

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_trade_search_finds_historical_pieces_once_per_invoice(client, test_session_factory):
    s = await shop(test_session_factory)
    purchase = await buy(client, s, [("2.125", "3"), ("12.125", "4")])
    items = (
        await client.get("/api/v1/inventory/items", params={"purchase_id": purchase["id"]})
    ).json()
    sale = await client.post(
        "/api/v1/sales/item",
        json={
            "invoice_number": "SOLD-PIECES",
            "location_id": s["location"],
            "items": [
                {"inventory_item_id": item["id"], "discount": "0", "sell_price": "1200"}
                for item in items
            ],
        },
    )
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["id"]
    # Historical item identity remains readable after a piece changes workspace.
    async with test_session_factory() as db:
        moved = await db.get(InventoryItem, items[0]["id"])
        moved.unit = "factory"
        await db.commit()

    for path, record_id in (("sales", sale_id), ("purchases", purchase["id"])):
        for query in (items[0]["barcode"].lower(), "ring", "2.125 g", "18k"):
            result = await client.get(f"/api/v1/{path}", params={"q": query, "limit": 1})
            assert result.status_code == 200, result.text
            assert result.headers["X-Total-Count"] == "1"
            assert [row["id"] for row in result.json()] == [record_id]
        for params, unit in (
            ({"q": items[0]["barcode"]}, "factory"),
            ({"q": "ring", "location_id": s["location"] + 1}, "showroom"),
            ({"q": "_"}, "showroom"),
        ):
            response = await client.get(f"/api/v1/{path}", params=params, headers=header(unit))
            assert response.status_code == 200, response.text
            assert response.json() == []

    assert (await client.get("/api/v1/sales", params={"q": "SOLD-PIECES"})).json()[0][
        "id"
    ] == sale_id
    for path in (f"sales/item/{sale_id}", f"purchases/items/{purchase['id']}"):
        response = await client.get(f"/api/v1/{path}")
        assert response.status_code == 200, response.text
        piece = next(row for row in response.json() if row["barcode"] == items[0]["barcode"])
        assert (piece["product_name"], piece["sku"], piece["karat"]) == ("Ring", "RING", 18)
        assert Decimal(piece["weight"]) == Decimal(items[0]["weight"])


async def test_item_details_and_search_include_factory_supplied_sale(client, test_session_factory):
    s = await shop(test_session_factory)
    assert (await seed(client, s, "factory", "1000", "100", "5000")).status_code == 201
    made = await produce(client, s)
    item_id = made.json()["inventory_item_ids"][0]
    await supply(client, s, item_id)
    item = (await client.get(f"/api/v1/inventory/items/{item_id}")).json()
    sale = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": s["location"],
            "items": [{"inventory_item_id": item_id, "discount": "0", "sell_price": "500"}],
        },
    )
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["id"]
    match = await client.get("/api/v1/sales", params={"q": item["barcode"]})
    assert match.status_code == 200, match.text
    assert [row["id"] for row in match.json()] == [sale_id]
    line = (await client.get(f"/api/v1/sales/item/{sale_id}")).json()[0]
    assert (line["barcode"], line["product_name"], Decimal(line["weight"])) == (
        item["barcode"],
        "Ring",
        Decimal("5"),
    )


async def test_bulk_purchase_can_be_found_by_product_and_weight(client, test_session_factory):
    s = await shop(test_session_factory)
    purchase = await client.post(
        "/api/v1/purchases/customer-stock",
        json={
            "location_id": s["location"],
            "product_id": s["bulk"],
            "weight": "7.125",
            "paid_usd": "0",
        },
        headers=header("factory"),
    )
    assert purchase.status_code == 201, purchase.text
    for query in ("bulk", "7,125 g", "18k"):
        response = await client.get(
            "/api/v1/purchases", params={"q": query}, headers=header("factory")
        )
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()] == [purchase.json()["id"]]
