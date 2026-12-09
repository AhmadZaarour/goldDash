import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app.api.v1 import workspace_deletion
from app.core.config import settings
from app.core.database import Base
from app.models import InventoryItem, PhotoUpload, Product, User, WorkspaceDeletion
from tests.api.test_backend_access import headers_for
from tests.api.test_purchase import test_create_purchase as make_purchase

pytestmark = pytest.mark.asyncio(loop_scope="session")
URL = "/api/v1/administration/workspace-data"


@pytest_asyncio.fixture(loop_scope="session")
async def admin_id(client, test_redis, monkeypatch):
    account = (await client.get("/api/v1/auth/me")).json()
    monkeypatch.setattr(settings, "app_environment", "production")
    monkeypatch.setattr(settings, "enable_workspace_deletion", True)
    monkeypatch.setattr(workspace_deletion, "redis", test_redis)
    return account["id"]


@pytest.fixture
def confirmation():
    return {
        "request_id": str(uuid4()),
        "confirmation": "DELETE WORKSPACE DATA",
        "backup_reference": "verified-database-and-photos-2026",
        "password": "FixtureAdminPassword123!",  # noqa: S105
    }


async def test_active_admins_only_when_enabled(
    client, test_session_factory, admin_id, confirmation, monkeypatch
):
    assert (await client.get(URL)).json() == {"enabled": True, "deletion": None}
    other_admin = await headers_for(test_session_factory, "admin")
    assert (await client.get(URL, headers=other_admin)).json()["enabled"]
    for role in ("cashier", "employee"):
        headers = await headers_for(test_session_factory, role)
        if role == "employee":
            headers["X-Business-Unit"] = "factory"
        assert (await client.get(URL, headers=headers)).status_code == 403
        assert (
            await client.post(URL + "/delete", headers=headers, json=confirmation)
        ).status_code == 403
        assert (await client.post(f"{URL}/{uuid4()}/photos", headers=headers)).status_code == 403

    other_password = {**confirmation, "password": "RoleTestPassword123!"}
    deletion = await client.post(URL + "/delete", headers=other_admin, json=other_password)
    assert deletion.status_code == 200, deletion.text
    cleanup = f"{URL}/{deletion.json()['id']}/photos"
    assert (await client.post(cleanup, headers=other_admin)).status_code == 200
    async with test_session_factory() as db:
        actor = await db.scalar(select(WorkspaceDeletion.owner_id))
        assert actor != admin_id
        user = await db.get(User, actor)
        assert user.role == "admin"
        user.is_active = False
        await db.commit()
    assert (await client.get(URL, headers=other_admin)).status_code == 403
    assert (await client.post(cleanup, headers=other_admin)).status_code == 403

    monkeypatch.setattr(settings, "enable_workspace_deletion", False)
    assert not (await client.get(URL)).json()["enabled"]
    assert (await client.post(URL + "/delete", json=confirmation)).status_code == 403
    assert (await client.post(cleanup)).status_code == 403
    assert (
        await client.post(URL + "/delete", headers={"Authorization": ""}, json=confirmation)
    ).status_code == 401


async def test_reset_validates_confirmation_backup_and_password(
    client, test_session_factory, admin_id, confirmation
):
    await make_purchase(client, test_session_factory)
    for invalid in [
        {**confirmation, "confirmation": "delete workspace data"},
        {**confirmation, "backup_reference": "   "},
        {key: value for key, value in confirmation.items() if key != "request_id"},
    ]:
        response = await client.post(URL + "/delete", json=invalid)
        assert response.status_code == 422
        assert confirmation["password"] not in response.text

    for _ in range(5):
        response = await client.post(URL + "/delete", json={**confirmation, "password": "wrong"})
        assert response.status_code == 400
    assert (await client.post(URL + "/delete", json=confirmation)).status_code == 429

    async with test_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Product)) == 1
        assert await db.scalar(select(func.count()).select_from(WorkspaceDeletion)) == 0


async def test_workspace_deletion_preserves_staff_and_sequences_and_can_resume_photos(
    client, test_session_factory, admin_id, confirmation, monkeypatch, tmp_path
):
    _, _, item = await make_purchase(client, test_session_factory)
    original_id = item.json()["id"]
    await headers_for(test_session_factory, "cashier")
    managed = "a" * 32 + ".jpg"
    staged = "b" * 32 + ".jpg"
    unrelated = "c" * 32 + ".jpg"
    for filename in (managed, staged, unrelated):
        (tmp_path / filename).write_bytes(b"photo")
    monkeypatch.setattr(settings, "item_image_dir", str(tmp_path))
    monkeypatch.setattr(settings, "item_image_storage", "local")
    async with test_session_factory() as db:
        await db.execute(
            InventoryItem.__table__.update()
            .where(InventoryItem.__table__.c.id == original_id)
            .values(image_url=f"http://test/api/v1/media/items/{managed}")
        )
        await db.execute(
            PhotoUpload.__table__.insert().values(
                token=uuid4().hex,
                filename=staged,
                created_by=admin_id,
                expires_at=func.now(),
                unit="factory",
            )
        )
        await db.commit()
        staff = set(await db.scalars(select(User.id)))
        revision = await db.scalar(text("SELECT version_num FROM alembic_version"))

    response = await client.post(URL + "/delete", json=confirmation)
    assert response.status_code == 200, response.text
    deletion = response.json()
    assert deletion["id"] == confirmation["request_id"]
    assert deletion["photos_pending"] == 2
    assert (tmp_path / managed).is_file() and (tmp_path / staged).is_file()

    async with test_session_factory() as db:
        for table in Base.metadata.sorted_tables:
            count = await db.scalar(select(func.count()).select_from(table))
            expected = {User.__table__: len(staff), WorkspaceDeletion.__table__: 1}
            assert count == expected.get(table, 0), table.name
        assert set(await db.scalars(select(User.id))) == staff
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == revision
        audit = await db.scalar(select(WorkspaceDeletion))
        assert audit.owner_id == admin_id
        assert audit.backup_reference == confirmation["backup_reference"]

    _, _, new_item = await make_purchase(client, test_session_factory)
    assert new_item.json()["id"] > original_id
    replay = await client.post(URL + "/delete", json=confirmation)
    assert replay.json() == deletion
    async with test_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Product)) == 1

    cleanup = f"{URL}/{deletion['id']}/photos"
    # A storage failure leaves the photo recorded, with retries accessible after a reload.
    (tmp_path / staged).unlink()
    (tmp_path / staged).mkdir()
    assert (await client.post(cleanup)).json()["photos_pending"] == 1
    assert (await client.get(URL)).json()["deletion"]["photos_pending"] == 1
    assert not (tmp_path / managed).exists()
    (tmp_path / staged).rmdir()
    (tmp_path / staged).write_bytes(b"photo")
    assert (await client.post(cleanup)).json()["photos_pending"] == 0
    assert not (tmp_path / staged).exists()
    assert (tmp_path / unrelated).is_file()


async def test_delete_rolls_back_when_an_unmanaged_table_references_business_data(
    client, test_session_factory, admin_id, confirmation
):
    await make_purchase(client, test_session_factory)
    async with test_session_factory() as db:
        await db.execute(
            text("CREATE TABLE workspace_delete_blocker (product_id INTEGER REFERENCES products)")
        )
        await db.commit()
    try:
        assert (await client.post(URL + "/delete", json=confirmation)).status_code == 409
        async with test_session_factory() as db:
            assert await db.scalar(select(func.count()).select_from(Product)) == 1
            assert await db.scalar(select(func.count()).select_from(WorkspaceDeletion)) == 0
    finally:
        async with test_session_factory() as db:
            await db.execute(text("DROP TABLE workspace_delete_blocker"))
            await db.commit()


async def test_concurrent_retries_share_one_deletion_record(
    client, test_session_factory, admin_id, confirmation
):
    responses = await asyncio.gather(
        client.post(URL + "/delete", json=confirmation),
        client.post(URL + "/delete", json=confirmation),
    )
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    async with test_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(WorkspaceDeletion)) == 1
