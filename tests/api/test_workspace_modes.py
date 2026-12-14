"""Deployment limits apply even to admins and requests with no workspace header."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from tests.api.test_factory_weights import completed, setup
from tests.api.test_purchase import purchase_payload
from tests.api.test_workspaces import header, seed, shop

pytestmark = pytest.mark.asyncio(loop_scope="session")
API = "/api/v1"
OPS = API + "/operations"


async def test_combined_default_and_invalid_mode(client):
    assert Settings.model_fields["workspace_mode"].default == "both"
    with pytest.raises(ValidationError):
        Settings(workspace_mode="unknown")
    result = await client.get(f"{OPS}/workspaces")
    assert result.json() == {
        "active_unit": "showroom",
        "units": ["showroom", "factory"],
        "can_review_legacy": True,
    }
    assert (await client.get(f"{API}/auth/me")).json()["workspace_mode"] == "both"


@pytest.mark.parametrize(("mode", "other"), [("showroom", "factory"), ("factory", "showroom")])
async def test_single_workspace(client, test_session_factory, monkeypatch, mode, other):
    s = await shop(test_session_factory)
    monkeypatch.setattr(settings, "workspace_mode", mode)
    monkeypatch.setattr(settings, "enable_workspace_deletion", True)
    monkeypatch.setattr(settings, "enable_dev_reset", True)
    me = (await client.get(f"{API}/auth/me")).json()
    assert me["workspace_mode"] == me["workspace_access"] == mode
    result = await client.get(f"{OPS}/workspaces")
    assert result.json() == {"active_unit": mode, "units": [mode], "can_review_legacy": False}
    for disabled in (other, "legacy"):
        assert (await client.get(f"{OPS}/overview", headers=header(disabled))).status_code == 403

    for path in [
        "internal-balance",
        "internal-invoices",
        "internal-payments",
        f"internal-resources?unit={other}&location_id=1",
        "pending-receipts",
        "legacy",
        "profit?month=2026-01&company=true",
    ]:
        assert (await client.get(f"{OPS}/{path}")).status_code == 403, path
    for path in [
        "gold-transfers",
        "cash-transfers",
        "internal-payments",
        "internal-invoices",
        "weight-internal-invoices",
        "weight-internal-invoices/1/receive",
        "internal-invoices/1/reverse",
        "legacy/assign",
    ]:
        assert (await client.post(f"{OPS}/{path}", json={})).status_code == 403, path
    for path in ["administration/workspace-data", "development/reset-status"]:
        assert not (await client.get(f"{API}/{path}")).json()["enabled"]

    for path, owner in [
        ("operations/production", "factory"),
        ("operations/finished-stock", "factory"),
        ("inventory/items", "showroom"),
        ("inventory/returns", "showroom"),
        ("insights/monthly-profit", "showroom"),
    ]:
        response = await client.get(f"{API}/{path}")
        assert response.status_code == (200 if mode == owner else 403), (path, response.text)
    blocked = (
        ["sales/item", "purchases/item"]
        if mode == "factory"
        else ["sales/stock", "operations/weight-production", "operations/supplier-weight-sales"]
    )
    for path in blocked:
        assert (await client.post(f"{API}/{path}", json={})).status_code == 403, path

    assert (await client.get(f"{OPS}/profit?month=2026-01")).json()["unit"] == mode
    payload = {
        "product_id": s["bulk"],
        "location_id": s["location"],
        "weight": "1",
        "paid_usd": "0",
    }
    for extra, expected in [({"placement": other}, 422), ({}, 201)]:
        result = await client.post(
            f"{API}/purchases/customer-stock",
            headers={"Idempotency-Key": uuid4().hex},
            json={**payload, **extra},
        )
        assert result.status_code == expected, result.text
    assert (await client.get(f"{OPS}/overview")).json()["bulk"][0]["placement"] == mode
    assert (await client.get(f"{API}/balance?placement={other}")).status_code == 422
    available = f"{API}/suppliers/{s['supplier']}/availability?location_id={s['location']}"
    assert (await client.get(available)).status_code == 200
    assert (await client.get(f"{available}&placement={other}")).status_code == 422


@pytest.mark.parametrize(
    ("mode", "role", "blocked"),
    [("showroom", "cashier", "employee"), ("factory", "employee", "cashier")],
)
async def test_staff_cannot_bypass_deployment(client, monkeypatch, mode, role, blocked):
    def account(name):
        return {
            "email": f"{name}@example.com",
            "username": name,
            "password": "Password123!",
            "role": name,
        }

    register = f"{API}/auth/register"
    login = f"{API}/auth/login"
    credentials = {"identifier": blocked, "password": account(blocked)["password"]}
    existing = (await client.post(register, json=account(blocked))).json()
    tokens = (await client.post(login, json=credentials)).json()
    monkeypatch.setattr(settings, "workspace_mode", mode)
    assert (await client.post(login, json=credentials)).status_code == 401
    refresh = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refresh.status_code == 401
    old = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await client.get(f"{API}/auth/me", headers=old)).status_code == 403
    assert (await client.post(register, json=account(blocked))).status_code == 403
    created = await client.post(register, json=account(role))
    assert created.json()["workspace_access"] == mode
    staff = f"{OPS}/staff"
    assert existing["id"] not in [row["id"] for row in (await client.get(staff)).json()]
    assert (await client.delete(f"{staff}/{existing['id']}")).status_code == 404
    patch = await client.patch(f"{staff}/{created.json()['id']}", json={"role": blocked})
    assert patch.status_code == 403
    signed_in = await client.post(
        login, json={"identifier": role, "password": account(role)["password"]}
    )
    auth = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    assert (await client.get(f"{OPS}/workspaces", headers=auth)).json()["units"] == [mode]


async def test_single_workspace_cannot_reverse_old_paired_transfer(
    client, test_session_factory, monkeypatch
):
    s = await shop(test_session_factory)
    await seed(client, s, "factory")
    cash = await client.post(
        f"{OPS}/cash-transfers",
        headers=header("factory"),
        json={
            "location_id": s["location"],
            "to_unit": "showroom",
            "to_location_id": s["location"],
            "amount_usd": "25",
            "note": "Transfer",
        },
    )
    assert cash.status_code == 201
    monkeypatch.setattr(settings, "workspace_mode", "showroom")
    assert (await client.get(f"{OPS}/history")).json() == []
    reverse = await client.post(
        f"{OPS}/history/{cash.json()['id']}/reverse",
        headers=header("showroom"),
        json={"note": "Correction"},
    )
    assert reverse.status_code == 403


async def test_factory_only_produces_and_sells_without_showroom(
    client, test_session_factory, monkeypatch
):
    monkeypatch.setattr(settings, "workspace_mode", "factory")
    s = await setup(client, test_session_factory)
    await completed(client, s)
    sold = await client.post(
        f"{OPS}/supplier-weight-sales",
        headers={"Idempotency-Key": uuid4().hex},
        json={
            "supplier_id": s["supplier"],
            "location_id": s["location"],
            "lines": [{"purity_id": s["purity"], "weight": "10", "making_per_gram": "2"}],
        },
    )
    assert sold.status_code == 201, sold.text
    assert (await client.get(f"{OPS}/supplier-weight-sales/{sold.json()['id']}")).json()


async def test_showroom_only_buys_and_sells_without_factory(
    client, test_session_factory, monkeypatch
):
    monkeypatch.setattr(settings, "workspace_mode", "showroom")
    s = await shop(test_session_factory)
    admin = (await client.get(f"{API}/auth/me")).json()
    bought = await client.post(
        f"{API}/purchases/item",
        json=purchase_payload(admin["id"], s["location"], s["supplier"], s["item"]),
    )
    assert bought.status_code == 201, bought.text
    item = (await client.get(f"{API}/inventory/items")).json()[0]
    sold = await client.post(
        f"{API}/sales/item",
        json={
            "location_id": s["location"],
            "items": [{"inventory_item_id": item["id"], "discount": "0", "sell_price": "500"}],
        },
    )
    assert sold.status_code == 201, sold.text
    assert (await client.get(f"{OPS}/overview")).json()["available_pieces"] == 0
