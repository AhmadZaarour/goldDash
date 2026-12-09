import asyncio
import errno
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.inventoryItem import InventoryItem
from app.models.photoUpload import PhotoUpload
from app.services import item_photos_service, photo_storage
from tests.api.test_backend_access import headers_for
from tests.api.test_gold_workflows import invoice, setup_shop
from tests.api.test_item_photos import jpeg

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def photo_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "item_image_dir", str(tmp_path))
    return tmp_path


async def purchase_items(client, test_session_factory, photo_token=None):
    body = invoice(await setup_shop(client, test_session_factory))
    if photo_token is not None:
        body["items"][0]["photo_token"] = photo_token
    purchase = await client.post("/api/v1/purchases/item", json=body)
    assert purchase.status_code == 201, purchase.text
    items = await client.get(
        "/api/v1/inventory/items", params={"purchase_id": purchase.json()["id"]}
    )
    assert items.status_code == 200, items.text
    return items.json()


async def test_staged_photo_preserves_normalization_and_workspace_authorization(
    client, test_session_factory, photo_directory
):
    uploaded = await client.post("/api/v1/purchases/photos", content=jpeg())
    assert uploaded.status_code == 201, uploaded.text
    url = uploaded.json()["image_url"]
    assert url.startswith("/api/v1/media/items/")
    fetched = await client.get(url)
    assert fetched.status_code == 200
    assert fetched.headers["cache-control"] == "private, no-store"
    assert fetched.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(fetched.content)) as normalized:
        assert normalized.size == (1400, 1400)
        assert len(fetched.content) <= 150_000
        assert not normalized.getexif()
    assert len(list(photo_directory.glob("*.jpg"))) == 1
    assert (await client.get(url, headers={"Authorization": ""})).status_code == 401
    other_user = await headers_for(test_session_factory, "cashier")
    assert (await client.get(url, headers=other_user)).status_code == 404
    assert (await client.get(url, headers={"X-Business-Unit": "factory"})).status_code == 404


async def test_expired_staged_photo_is_removed_on_next_upload(
    client, test_session_factory, photo_directory
):
    first = await client.post("/api/v1/purchases/photos", content=jpeg())
    first_file = photo_directory / first.json()["image_url"].rsplit("/", 1)[-1]
    async with test_session_factory() as db:
        upload = await db.scalar(
            select(PhotoUpload).where(PhotoUpload.token == first.json()["token"])
        )
        upload.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    assert (await client.get(first.json()["image_url"])).status_code == 404
    second = await client.post("/api/v1/purchases/photos", content=jpeg())
    assert second.status_code == 201, second.text
    assert not first_file.exists()
    assert len(list(photo_directory.glob("*.jpg"))) == 1
    assert (await client.get(second.json()["image_url"])).status_code == 200


async def test_partial_upload_failure_is_sanitized_and_removes_file(
    client, photo_directory, monkeypatch
):
    open_file = Path.open

    def unavailable(path, *args, **kwargs):
        file = open_file(path, *args, **kwargs)
        if path.parent != photo_directory or file.mode != "xb":
            return file
        write = file.write

        def write_partially(data):
            write(data[:64])
            raise OSError(errno.ENOSPC, "private filesystem details")

        file.write = write_partially
        return file

    monkeypatch.setattr(Path, "open", unavailable)
    response = await client.post("/api/v1/purchases/photos", content=jpeg())
    assert response.status_code == 503
    assert response.json() == {"detail": "Photo storage is temporarily unavailable"}
    assert not list(photo_directory.iterdir())


async def test_photo_write_does_not_overwrite_existing_file(photo_directory):
    path = photo_directory / ("a" * 32 + ".jpg")
    path.write_bytes(b"previous photo")

    with pytest.raises(HTTPException) as failed:
        await photo_storage.write_photo(path.name, b"new upload")

    assert failed.value.status_code == 503
    assert path.read_bytes() == b"previous photo"
    assert list(photo_directory.iterdir()) == [path]


async def test_database_failure_discards_uploaded_photo(client, photo_directory, monkeypatch):
    async def fail_commit(self):
        raise RuntimeError("Simulated database failure")

    monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="Simulated database failure"):
        await client.post("/api/v1/purchases/photos", content=jpeg())
    assert not list(photo_directory.iterdir())


async def test_concurrent_replacements_keep_only_current_photo(
    client, test_session_factory, photo_directory
):
    item, _ = await purchase_items(client, test_session_factory)
    item_path = f"/api/v1/inventory/items/{item['id']}"
    image = jpeg()
    first = await client.post(f"{item_path}/photo", content=image)
    assert first.status_code == 200, first.text

    replacements = await asyncio.gather(
        client.post(f"{item_path}/photo", content=image),
        client.post(f"{item_path}/photo", content=image),
    )
    assert all(response.status_code == 200 for response in replacements)
    current = await client.get(item_path)
    current_url = current.json()["image_url"]
    assert current_url in {response.json()["image_url"] for response in replacements}
    assert (await client.get(current_url)).status_code == 200
    assert (await client.get(first.json()["image_url"])).status_code == 404
    assert {path.name for path in photo_directory.glob("*.jpg")} == {current_url.rsplit("/", 1)[-1]}


@pytest.mark.parametrize(
    ("new_origin", "keep_old"), [("https://test", False), ("https://other.test", True)]
)
async def test_replacement_only_recognizes_absolute_urls_on_same_authority(
    client, test_session_factory, photo_directory, new_origin, keep_old
):
    item, _ = await purchase_items(client, test_session_factory)
    item_path = f"/api/v1/inventory/items/{item['id']}/photo"
    image = jpeg()
    first = await client.post(item_path, content=image)
    assert first.status_code == 200, first.text
    old_url = first.json()["image_url"]
    assert old_url.startswith("http://test/")
    old_file = photo_directory / old_url.rsplit("/", 1)[-1]
    assert old_file.is_file()

    replacement = await client.post(new_origin + item_path, content=image)
    assert replacement.status_code == 200, replacement.text
    assert (await client.get(replacement.json()["image_url"])).status_code == 200
    assert (await client.get(old_url)).status_code == 404
    assert old_file.is_file() == keep_old


@pytest.mark.parametrize("new_url", [None, "https://example.com/new.jpg"])
async def test_patching_staged_photo_removes_file(
    client, test_session_factory, photo_directory, new_url
):
    staged = await client.post("/api/v1/purchases/photos", content=jpeg())
    assert staged.status_code == 201, staged.text
    old_url = staged.json()["image_url"]
    items = await purchase_items(client, test_session_factory, staged.json()["token"])
    item = next(item for item in items if item["image_url"] == old_url)
    assert (await client.get(old_url)).status_code == 200

    updated = await client.patch(
        f"/api/v1/inventory/items/{item['id']}/image", json={"image_url": new_url}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["image_url"] == new_url
    assert (await client.get(old_url)).status_code == 404
    assert not list(photo_directory.iterdir())


async def test_replacement_preserves_photo_referenced_by_another_workspace(
    client, test_session_factory, photo_directory
):
    item, shared = await purchase_items(client, test_session_factory)
    item_path = f"/api/v1/inventory/items/{item['id']}"
    first = await client.post(f"{item_path}/photo", content=jpeg())
    assert first.status_code == 200, first.text
    shared_url = first.json()["image_url"]
    async with test_session_factory() as db:
        reference = await db.get(InventoryItem, shared["id"])
        reference.unit = "factory"
        reference.image_url = shared_url
        await db.commit()

    updated = await client.patch(f"{item_path}/image", json={"image_url": None})
    assert updated.status_code == 200, updated.text
    assert (photo_directory / shared_url.rsplit("/", 1)[-1]).is_file()
    assert (await client.get(shared_url, headers={"X-Business-Unit": "factory"})).status_code == 200


async def test_failed_replacement_preserves_previous_photo(
    client, test_session_factory, photo_directory, monkeypatch
):
    item, _ = await purchase_items(client, test_session_factory)
    item_path = f"/api/v1/inventory/items/{item['id']}"
    image = jpeg()
    first = await client.post(f"{item_path}/photo", content=image)
    assert first.status_code == 200, first.text
    old_url = first.json()["image_url"]

    async def fail_commit(self):
        raise RuntimeError("Simulated database failure")

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="Simulated database failure"):
            await client.post(f"{item_path}/photo", content=image)

    current = await client.get(item_path)
    assert current.json()["image_url"] == old_url
    assert (await client.get(old_url)).status_code == 200
    assert {path.name for path in photo_directory.glob("*.jpg")} == {old_url.rsplit("/", 1)[-1]}


async def test_cleanup_outage_is_reported_without_raising(monkeypatch, caplog):
    monkeypatch.setattr(
        item_photos_service,
        "delete_photo",
        AsyncMock(side_effect=HTTPException(503, "storage unavailable")),
    )
    await item_photos_service.discard_photo("a" * 32 + ".jpg")
    assert "Could not clean up unattached item photo" in caplog.text


async def test_storage_reads_distinguish_missing_files_from_outages(
    photo_directory, monkeypatch
):
    filename = "a" * 32 + ".jpg"
    with pytest.raises(HTTPException) as missing:
        await photo_storage.read_photo(filename)
    assert missing.value.status_code == 404

    def unavailable(self):
        raise PermissionError("private filesystem details")

    monkeypatch.setattr(Path, "read_bytes", unavailable)
    with pytest.raises(HTTPException) as failed:
        await photo_storage.read_photo(filename)
    assert failed.value.status_code == 503
    assert failed.value.detail == "Photo storage is temporarily unavailable"


async def test_staged_upload_accepts_a_photo_between_five_and_ten_mib(client, photo_directory):
    data = jpeg() + b"\0" * (5 * 1024 * 1024)
    response = await client.post("/api/v1/purchases/photos", content=data)
    assert response.status_code == 201, response.text
    assert (await client.get(response.json()["image_url"])).status_code == 200


async def test_storage_rejects_paths_outside_the_image_directory(photo_directory):
    for operation in (
        lambda: photo_storage.write_photo("../outside.jpg", b"invalid"),
        lambda: photo_storage.read_photo("../outside.jpg"),
        lambda: photo_storage.delete_photo("../outside.jpg"),
    ):
        with pytest.raises(HTTPException) as invalid:
            await operation()
        assert invalid.value.status_code == 404
    assert not list(photo_directory.iterdir())
