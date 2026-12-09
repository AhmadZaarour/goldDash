from decimal import Decimal

import pytest

from tests.api.test_backend_access import headers_for
from tests.api.test_purchase import test_create_purchase as make_purchase

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.mark.parametrize(
    "grams,rate,making,expected",
    [
        ("7.777", "1.0000", "8.25", "71.94"),
        ("7.777", "100", "0", "777.70"),
    ],
)
async def test_purchase_base_cost_is_automatic_and_fixed_through_resale(
    client, test_session_factory, monkeypatch, grams, rate, making, expected
):
    purchase, lines, _ = await make_purchase(client, test_session_factory)
    data = purchase.json()
    data["supplier_id"] = lines.json()[0]["supplier_id"]
    from datetime import UTC, datetime

    from app.services import purchase_service

    async def quote():
        return {"gram_24k_usd": rate, "fetched_at": datetime.now(UTC).isoformat(), "stale": False}

    monkeypatch.setattr(purchase_service, "get_quote", quote)
    response = await client.post(
        "/api/v1/purchases/item",
        json={
            "supplier_id": data["supplier_id"],
            "location_id": data["location_id"],
            "total_gold_charge_grams": "7.777",
            "items": [
                {
                    "supplier_id": data["supplier_id"],
                    "product_id": lines.json()[0]["product_id"],
                    "weight": "7.777",
                    "gold_charge_in_grams": grams,
                    "gold_price_per_gram": rate,
                    "making_charge": making,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    inventory = (
        await client.get("/api/v1/inventory/items", params={"purchase_id": response.json()["id"]})
    ).json()[0]
    assert inventory["weight"] == "7.777"
    assert inventory["base_cost_usd"] == expected
    item_url = f"/api/v1/inventory/items/{inventory['id']}"
    cashier = await headers_for(test_session_factory, "cashier")
    item_detail = (await client.get(f"{item_url}/sale-cost", headers=cashier)).json()
    assert item_detail["base_cost_usd"] == expected
    assert item_detail["base_gold_24k"] is None
    assert Decimal(item_detail["base_making_usd"]) == Decimal("7.777") * Decimal(making)
    label = await client.get(
        "/api/v1/inventory/label-details", params={"item_id": inventory["id"]}, headers=cashier
    )
    assert label.status_code == 200, label.text
    details = label.json()[0]
    assert details["id"] == inventory["id"]
    assert Decimal(details["weight"]) == Decimal(grams)
    assert Decimal(details["making_per_gram"]) == Decimal(making)
    purity = await client.get(f"/api/v1/goldpurities/{inventory['purity_id']}")
    assert details["karat"] == purity.json()["karat"]
    sale = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": data["location_id"],
            "total_gold_charge_grams": "7.777",
            "items": [
                {
                    "inventory_item_id": inventory["id"],
                    "gold_price_per_gram": "80",
                    "discount": "0",
                    "sell_price": "200",
                }
            ],
        },
    )
    assert sale.status_code == 201
    assert (await client.get(item_url)).json()["base_cost_usd"] == expected
    sale_lines = (await client.get(f"/api/v1/sales/item/{sale.json()['id']}")).json()
    returned = await client.post(
        "/api/v1/inventory/returns",
        json={
            "sale_item_id": sale_lines[0]["id"],
            "location_id": data["location_id"],
            "refund_usd": "150",
        },
    )
    assert returned.status_code == 201
    resale = await client.post(
        "/api/v1/sales/item",
        json={
            "location_id": data["location_id"],
            "total_gold_charge_grams": "7.777",
            "items": [
                {
                    "inventory_item_id": inventory["id"],
                    "gold_price_per_gram": "90",
                    "discount": "10",
                    "sell_price": "230",
                }
            ],
        },
    )
    assert resale.status_code == 201
    assert (await client.get(item_url)).json()["base_cost_usd"] == expected
